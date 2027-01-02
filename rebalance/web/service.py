"""Snapshot computation and persistence for the read-only web dashboard."""

from __future__ import annotations

import copy
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from rebalance import __version__
from rebalance.band_checker import band_settings_by_ticker, check_bands
from rebalance.band_rendering import build_band_rebalance_report
from rebalance.band_targets import (
    build_band_rebalance_plan,
    cash_inclusive_allocation,
)
from rebalance.leverage import (
    build_band_status_report,
    build_financing_adjustment,
    build_leverage_report,
)
from rebalance.loader import load_portfolio, load_portfolio_config
from rebalance.momentum import compute_momentum_scores
from rebalance.notifications import notify_leverage_action, notify_rebalance_trigger
from rebalance.rebalance_view import build_rebalance_view, excluded_tickers_from_config
from rebalance.state import should_notify_trigger, state_path
from rebalance.timing import evaluate_timing_rules, fetch_indicator_history
from rebalance.web.charts import build_chart


def snapshot_path() -> Path:
    configured = (os.environ.get("REBALANCE_SNAPSHOT_FILE") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return state_path().parent / "snapshot.json"


def load_snapshot(path: Path | None = None) -> dict[str, Any] | None:
    target = path or snapshot_path()
    try:
        with target.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def save_snapshot(snapshot: dict[str, Any], path: Path | None = None) -> None:
    target = path or snapshot_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        tmp.replace(target)
    except OSError as exc:
        logger.warning("Unable to write web snapshot to {}: {}", target, exc)


def _distance_sigma(
    current_pct: float, target_pct: float, vol_pct: float
) -> float | None:
    if target_pct <= 0 or vol_pct <= 0:
        return None
    return (current_pct - target_pct) / target_pct / (vol_pct / 100.0)


def categorize_plan_rows(
    rows: list[dict[str, Any]],
    statuses,
    target_allocation: dict[str, float],
    selected_recipients: dict[str, str],
) -> list[dict[str, Any]]:
    """Add category/reason metadata to plan rows for the UI.

    Categories:
    - trigger: the asset is outside its band (or target-zero)
    - funding: a non-triggered counterparty selected to fund the plan
    - no_action: everything else (shown collapsed/faded in the UI)
    """
    status_by_ticker = {status.ticker: status for status in statuses}
    enriched: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        ticker = item.get("ticker")
        status = status_by_ticker.get(ticker)
        role = selected_recipients.get(ticker)
        target = float(target_allocation.get(ticker, 0.0))
        if status is not None and status.triggered:
            if target == 0.0:
                category = "trigger"
                reason = "Target-zero exit"
            elif status.direction == "above":
                category = "trigger"
                reason = "Band breach: above upper band"
            else:
                category = "trigger"
                reason = "Band breach: below lower band"
        elif role in {"buy", "sell"}:
            category = "funding"
            reason = (
                "Funding buy (momentum / underweight counterparty)"
                if role == "buy"
                else "Funding sell (momentum / overweight counterparty)"
            )
        else:
            category = "no_action"
            reason = "No action"
        item["category"] = category
        item["reason"] = reason
        item["configured_target_pct"] = target
        enriched.append(item)
    return enriched


def build_snapshot(
    portfolio_path: str,
    *,
    send_notifications: bool = False,
    include_timing: bool = True,
) -> dict[str, Any]:
    portfolio, target_allocation = load_portfolio(portfolio_path)
    config = load_portfolio_config(portfolio_path)
    excluded_tickers = excluded_tickers_from_config(config)
    band_settings = band_settings_by_ticker(config.assets)
    rebalance_portfolio, rebalance_targets = build_rebalance_view(
        portfolio, target_allocation, excluded_tickers
    )
    statuses = check_bands(rebalance_portfolio, rebalance_targets, band_settings)
    leverage = build_leverage_report(portfolio, config, basis="current")

    momentum_scores: dict[str, float] = {}
    momentum_error = None
    try:
        tickers = [
            asset.ticker
            for asset in config.assets
            if asset.target_allocation > 0
            and asset.ticker in rebalance_portfolio.assets
        ]
        momentum_scores = compute_momentum_scores(tickers)
    except Exception as exc:  # noqa: BLE001
        momentum_error = str(exc)
        logger.warning("Momentum scoring unavailable: {}", exc)

    timing = None
    timing_error = None
    timing_history: dict[str, list[dict[str, Any]]] = {}
    timing_charts: dict[str, Any] = {}
    if include_timing:
        try:
            reference_value = sum(
                float(asset.market_value_in(portfolio.common_currency))
                for ticker, asset in portfolio.assets.items()
                if ticker not in excluded_tickers
            )
            timing = evaluate_timing_rules(
                portfolio_value=reference_value,
                fetch=True,
            )
            timing_history = fetch_indicator_history()
            timing_charts = {
                "real_yield_10y": build_chart(
                    timing_history.get("real_yield_10y", []),
                    [
                        {
                            "label": "Activate < -0.75%",
                            "value": -0.75,
                            "kind": "activate",
                        },
                        {"label": "Reset > +0.75%", "value": 0.75, "kind": "reset"},
                    ],
                ),
                "hy_spread": build_chart(
                    timing_history.get("hy_spread", []),
                    [
                        {"label": "Activate > 10%", "value": 10.0, "kind": "activate"},
                        {"label": "Reset < 3.7%", "value": 3.7, "kind": "reset"},
                    ],
                ),
                "vix": build_chart(
                    timing_history.get("vix", []),
                    [
                        {"label": "Buy < 20", "value": 20.0, "kind": "reset"},
                        {"label": "Half > 30", "value": 30.0, "kind": "activate"},
                        {"label": "Sell all > 45", "value": 45.0, "kind": "activate"},
                    ],
                ),
            }
        except Exception as exc:  # noqa: BLE001
            timing_error = str(exc)
            logger.warning("Timing rule evaluation failed: {}", exc)

    triggers = [status for status in statuses if status.triggered]
    plan_preview: dict[str, Any] | None = None
    if triggers:
        try:
            plan = build_band_rebalance_plan(
                rebalance_portfolio,
                rebalance_targets,
                statuses,
                lock_non_triggered=True,
                momentum_scores=momentum_scores,
            )
            simulation = copy.deepcopy(rebalance_portfolio)
            new_units, prices, exchange_history = simulation.band_rebalance(
                rebalance_targets,
                statuses,
                verbose=False,
                lock_non_triggered=True,
                plan=plan,
                momentum_scores=momentum_scores,
            )
            cost = {ticker: prices[ticker][0] * new_units[ticker] for ticker in prices}
            plan_report = build_band_rebalance_report(
                simulation,
                new_units,
                prices,
                cost,
                exchange_history,
                cash_inclusive_allocation(simulation),
                rebalance_targets,
                plan,
            )
            plan_preview = {
                "rows": categorize_plan_rows(
                    plan_report["rows"],
                    statuses,
                    rebalance_targets,
                    plan.selected_recipients,
                ),
                "summary": plan_report["summary"],
                "remaining_cash": plan_report["remaining_cash"],
                "momentum_scores": momentum_scores,
                "selected_recipients": plan.selected_recipients,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Rebalance preview failed: {}", exc)
            plan_preview = {"error": str(exc), "rows": [], "summary": {}}

    total_value = float(portfolio.value(portfolio.common_currency))
    holdings = []
    for status in statuses:
        asset = portfolio.assets.get(status.ticker)
        holdings.append(
            {
                "ticker": status.ticker,
                "name": status.name,
                "current_pct": status.current_pct,
                "target_pct": status.target_pct,
                "volatility_pct": status.volatility_pct,
                "band_sigma": status.band_sigma,
                "lower_band": status.lower_band,
                "upper_band": status.upper_band,
                "lower_tolerance": status.lower_tolerance,
                "upper_tolerance": status.upper_tolerance,
                "tolerance_fraction": status.tolerance_fraction,
                "distance_sigma": _distance_sigma(
                    status.current_pct, status.target_pct, status.volatility_pct
                ),
                "triggered": status.triggered,
                "direction": status.direction,
                "momentum": momentum_scores.get(status.ticker),
                "price": getattr(asset, "price", None),
                "price_currency": getattr(asset, "currency", None),
            }
        )
    excluded_assets = []
    for ticker in sorted(excluded_tickers):
        asset = portfolio.assets.get(ticker)
        if asset is None:
            continue
        excluded_assets.append(
            {
                "ticker": ticker,
                "name": getattr(asset, "name", None),
                "current_pct": (
                    float(asset.market_value_in(portfolio.common_currency))
                    / total_value
                    * 100.0
                    if total_value > 0
                    else 0.0
                ),
                "target_pct": target_allocation.get(ticker, 0.0),
                "price": getattr(asset, "price", None),
                "price_currency": getattr(asset, "currency", None),
            }
        )

    financing_adjustment = build_financing_adjustment(leverage)
    if send_notifications:
        if triggers:
            previews = []
            if plan_preview and plan_preview.get("rows"):
                for row in plan_preview["rows"][:3]:
                    previews.append(
                        {
                            "ticker": row.get("ticker"),
                            "name": row.get("name"),
                            "delta_units": row.get("delta_units"),
                            "amount_common_currency": row.get(
                                "amount_common_currency", 0.0
                            ),
                            "amount_currency": row.get(
                                "amount_common_currency_currency",
                                portfolio.common_currency,
                            ),
                            "pending": False,
                        }
                    )
            if should_notify_trigger(triggers):
                notify_rebalance_trigger(
                    triggers,
                    context=portfolio_path,
                    portfolio_name=getattr(config, "name", None),
                    trade_previews=previews,
                    leverage_report=leverage,
                )
        else:
            should_notify_trigger([])
            notify_leverage_action(
                leverage,
                context=portfolio_path,
                portfolio_name=getattr(config, "name", None),
                financing_adjustment=financing_adjustment,
            )

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "version": __version__,
        "portfolio": {
            "name": getattr(config, "name", None),
            "path": portfolio_path,
            "common_currency": portfolio.common_currency,
            "target_sum_pct": sum(a.target_allocation for a in config.assets),
            "zero_target_assets": [
                a.ticker for a in config.assets if a.target_allocation == 0.0
            ],
            "excluded_from_rebalancing": sorted(excluded_tickers),
        },
        "holdings": holdings,
        "excluded_assets": excluded_assets,
        "bands": build_band_status_report(statuses),
        "leverage": leverage,
        "financing_adjustment": financing_adjustment,
        "timing": timing,
        "timing_history": timing_history,
        "timing_charts": timing_charts,
        "timing_error": timing_error,
        "momentum_error": momentum_error,
        "plan_preview": plan_preview,
        "trigger_count": len(triggers),
    }


def refresh_snapshot(
    portfolio_path: str,
    *,
    send_notifications: bool = True,
    include_timing: bool = True,
) -> dict[str, Any]:
    snapshot = build_snapshot(
        portfolio_path,
        send_notifications=send_notifications,
        include_timing=include_timing,
    )
    save_snapshot(snapshot)
    return snapshot
