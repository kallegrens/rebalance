"""Human- and machine-readable diagnostics for a monitored portfolio.

`rebalance-doctor` is intentionally separate from the notification path: it
prints the full reasoning (bands, momentum, leverage, config audit, timing
rules) so a human or an agent can quickly see why the monitor would or would
not act.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

from loguru import logger

from rebalance.band_checker import band_settings_by_ticker, check_bands
from rebalance.leverage import build_leverage_report
from rebalance.loader import load_portfolio, load_portfolio_config
from rebalance.logging_setup import setup_logging
from rebalance.momentum import compute_momentum_scores
from rebalance.rebalance_view import build_rebalance_view
from rebalance.timing import evaluate_timing_rules


def _parse_nordnet_csv(path: str) -> list[dict[str, str]]:
    raw = Path(path).read_bytes()
    text = None
    for encoding in ("utf-16", "utf-16-le", "utf-8-sig"):
        try:
            candidate = raw.decode(encoding)
            if "Namn" in candidate:
                text = candidate
                break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    reader = csv.DictReader(text.splitlines(), delimiter="\t")
    return [dict(row) for row in reader]


def _normalize_name(value: str) -> str:
    return " ".join(
        value.lower().replace("å", "a").replace("ä", "a").replace("ö", "o").split()
    )


def _audit_csv(portfolio_config, csv_paths: list[str]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for csv_path in csv_paths:
        for row in _parse_nordnet_csv(csv_path):
            name = row.get("Namn") or ""
            isin = row.get("ISIN") or ""
            quantity_raw = (row.get("Antal") or "").replace(" ", "").replace(",", ".")
            try:
                quantity = float(quantity_raw)
            except ValueError:
                quantity = None
            match = None
            if isin:
                match = next(
                    (a for a in portfolio_config.assets if a.isin == isin), None
                )
            if match is None:
                norm = _normalize_name(name)
                match = next(
                    (
                        a
                        for a in portfolio_config.assets
                        if a.name
                        and (
                            _normalize_name(a.name) == norm
                            or _normalize_name(a.name) in norm
                            or norm in _normalize_name(a.name)
                        )
                    ),
                    None,
                )
            rows.append(
                {
                    "csv": str(csv_path),
                    "csv_name": name,
                    "csv_quantity": quantity,
                    "matched_ticker": match.ticker if match else None,
                    "config_quantity": match.quantity if match else None,
                    "quantity_diff": (
                        (match.quantity - quantity)
                        if match is not None and quantity is not None
                        else None
                    ),
                }
            )
    return rows


def build_doctor_report(
    portfolio_path: str,
    *,
    holdings_csvs: list[str] | None = None,
    include_momentum: bool = True,
    include_timing: bool = False,
) -> dict[str, Any]:
    portfolio, target_allocation = load_portfolio(portfolio_path)
    config = load_portfolio_config(portfolio_path)
    band_settings = band_settings_by_ticker(config.assets)
    excluded_tickers = {
        asset.ticker
        for asset in config.assets
        if getattr(asset, "exclude_from_rebalancing", False)
    }
    rebalance_portfolio, rebalance_targets = build_rebalance_view(
        portfolio, target_allocation, excluded_tickers
    )
    statuses = check_bands(rebalance_portfolio, rebalance_targets, band_settings)
    leverage = build_leverage_report(portfolio, config, basis="current")
    total_value = float(portfolio.value(portfolio.common_currency))
    excluded_assets = [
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
        }
        for ticker, asset in portfolio.assets.items()
        if ticker in excluded_tickers
    ]

    momentum_scores: dict[str, float] = {}
    if include_momentum:
        tickers = [
            a.ticker
            for a in config.assets
            if a.target_allocation > 0 and a.ticker in portfolio.assets
        ]
        try:
            momentum_scores = compute_momentum_scores(tickers)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Momentum scoring unavailable: {}", exc)

    timing = None
    if include_timing:
        try:
            timing_reference_value = sum(
                float(asset.market_value_in(portfolio.common_currency))
                for ticker, asset in portfolio.assets.items()
                if ticker not in excluded_tickers
            )
            timing = evaluate_timing_rules(
                portfolio_value=timing_reference_value,
                fetch=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Timing rule evaluation unavailable: {}", exc)

    audit = _audit_csv(config, holdings_csvs or [])
    total_target = sum(a.target_allocation for a in config.assets)
    asset_status = []
    for status in statuses:
        asset = portfolio.assets.get(status.ticker)
        distance_sigma = None
        if status.target_pct > 0 and status.volatility_pct > 0:
            distance_sigma = (
                (status.current_pct - status.target_pct)
                / status.target_pct
                / (status.volatility_pct / 100.0)
            )
        asset_status.append(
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
                "distance_sigma": distance_sigma,
                "triggered": status.triggered,
                "direction": status.direction,
                "momentum": momentum_scores.get(status.ticker),
                "price": getattr(asset, "price", None),
                "price_currency": getattr(asset, "currency", None),
            }
        )

    return {
        "portfolio": {
            "name": config.name,
            "path": portfolio_path,
            "common_currency": portfolio.common_currency,
            "asset_count": len(config.assets),
            "target_sum_pct": total_target,
            "target_sum_ok": abs(total_target - 100.0) <= 0.01,
            "zero_target_assets": [
                a.ticker for a in config.assets if a.target_allocation == 0.0
            ],
            "excluded_from_rebalancing": sorted(excluded_tickers),
            "excluded_assets": excluded_assets,
            "missing_from_config": [
                t
                for t in portfolio.assets
                if t not in {a.ticker for a in config.assets}
            ],
        },
        "assets": asset_status,
        "momentum_scores": momentum_scores,
        "leverage": leverage,
        "timing": timing,
        "csv_audit": audit,
    }


def _render_text(report: dict[str, Any]) -> None:
    portfolio = report["portfolio"]
    print(f"Portfolio: {portfolio['name']} ({portfolio['path']})")
    print(
        f"Assets: {portfolio['asset_count']} | target sum: "
        f"{portfolio['target_sum_pct']:.2f}% | ok: {portfolio['target_sum_ok']}"
    )
    if portfolio["zero_target_assets"]:
        print(f"Zero-target assets: {', '.join(portfolio['zero_target_assets'])}")
    if portfolio.get("excluded_from_rebalancing"):
        print(
            "Excluded from rebalancing: "
            + ", ".join(portfolio["excluded_from_rebalancing"])
        )
    if portfolio["missing_from_config"]:
        print(
            f"Assets in portfolio not in config: {', '.join(portfolio['missing_from_config'])}"
        )

    leverage = report["leverage"]
    if leverage.get("configured"):
        print(
            f"Leverage: {leverage['current_leverage']:.2f}x vs target "
            f"{leverage['target_leverage']:.2f}x | action {leverage['action']} | "
            f"debt {leverage['margin_debt']:,.0f} {leverage['common_currency']} | "
            f"weighted lending {leverage['weighted_lending_value_pct']:.2f}% | "
            f"bracket limit {leverage['bracket_credit_limit']:,.0f} | "
            f"headroom {leverage['headroom_to_bracket']:,.0f}"
        )
        if leverage.get("warnings"):
            print(f"Leverage warnings: {', '.join(leverage['warnings'])}")

    print("\nAssets:")
    header = (
        f"{'Ticker':16s} {'Curr%':>7s} {'Tgt%':>6s} {'Vol%':>6s} {'σ':>4s} "
        f"{'Lower':>7s} {'Upper':>7s} {'TolL':>7s} {'TolU':>7s} {'Distσ':>7s} "
        f"{'Status':>8s} {'Momentum':>9s}"
    )
    print(header)
    print("-" * len(header))
    for asset in sorted(report["assets"], key=lambda a: a["ticker"]):
        status = (
            "ABOVE"
            if asset["direction"] == "above"
            else "BELOW"
            if asset["direction"] == "below"
            else "ok"
        )
        dist = (
            "" if asset["distance_sigma"] is None else f"{asset['distance_sigma']:7.2f}"
        )
        mom = "" if asset["momentum"] is None else f"{asset['momentum'] * 100:8.1f}%"
        print(
            f"{asset['ticker']:16s} {asset['current_pct']:7.2f} {asset['target_pct']:6.2f} "
            f"{asset['volatility_pct']:6.2f} {asset['band_sigma']:4.1f} "
            f"{asset['lower_band']:7.2f} {asset['upper_band']:7.2f} "
            f"{asset['lower_tolerance']:7.2f} {asset['upper_tolerance']:7.2f} "
            f"{dist:>7s} {status:>8s} {mom:>9s}"
        )

    audit = report.get("csv_audit") or []
    if audit:
        print("\nCSV audit:")
        for row in audit:
            if row["matched_ticker"] is None:
                print(f"  UNMATCHED: {row['csv_name']} qty={row['csv_quantity']}")
            elif row["quantity_diff"] not in (None, 0):
                print(
                    f"  MISMATCH {row['matched_ticker']}: csv={row['csv_quantity']} "
                    f"config={row['config_quantity']} diff={row['quantity_diff']:+.6f}"
                )
            else:
                print(f"  OK {row['matched_ticker']}")

    timing = report.get("timing")
    if timing:
        print("\nTiming rules:")
        print(f"  real-rate: {timing['real_rate']}")
        print(f"  credit-spread: {timing['credit_spread']}")
        print(f"  vix: {timing['vix']}")


def main() -> None:
    setup_logging()
    parser = argparse.ArgumentParser(description="Diagnose a monitored portfolio.")
    parser.add_argument("portfolio", help="Path to the portfolio JSON file")
    parser.add_argument(
        "--json",
        dest="json_path",
        metavar="PATH",
        help="Write the diagnostic report as JSON to PATH (use '-' for stdout)",
    )
    parser.add_argument(
        "--holdings-csv",
        action="append",
        default=[],
        help="Optional Nordnet CSV export(s) to diff against config quantities",
    )
    parser.add_argument(
        "--no-momentum", action="store_true", help="Skip momentum history fetches"
    )
    parser.add_argument(
        "--timing", action="store_true", help="Evaluate and print tactical timing rules"
    )
    args = parser.parse_args()

    try:
        report = build_doctor_report(
            args.portfolio,
            holdings_csvs=args.holdings_csv,
            include_momentum=not args.no_momentum,
            include_timing=args.timing,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Doctor failed: {}", exc)
        sys.exit(1)

    if args.json_path:
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json_path == "-":
            print(payload)
        else:
            Path(args.json_path).write_text(payload + "\n", encoding="utf-8")
        return
    _render_text(report)


if __name__ == "__main__":
    main()
