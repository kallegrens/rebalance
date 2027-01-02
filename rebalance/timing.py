"""Tactical timing rules from the Advanced-portfolio guide.

Rules implemented:

1. Negative real-rate rule (10y real yield < -0.75%, reset > +0.75%).
2. High credit-spread rule (HY OAS > 10%, reset < 3.7%).
3. VIX / ATH rule (new ATH + >7% and VIX<20 or <12 -> buy long vol;
   -4% and VIX>30/40 -> sell half; -7% and VIX>45/60 -> sell all).

The module keeps state in the shared monitor state file and is deliberately
best-effort: external data failures leave the rule state unchanged.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import requests
import yfinance as yf
from loguru import logger

from rebalance.state import load_state, save_state

REAL_YIELD_TICKER = "DFII10"
HY_SPREAD_TICKER = "BAMLH0A0HYM2"
VIX_TICKER = "^VIX"

REAL_RATE_NEGATIVE_THRESHOLD = -0.75
REAL_RATE_RESET_THRESHOLD = 0.75
HY_SPREAD_HIGH_THRESHOLD = 10.0
HY_SPREAD_RESET_THRESHOLD = 3.7


def _fetch_fred_last(series_id: str) -> float | None:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    response = requests.get(url, timeout=15)
    response.raise_for_status()
    lines = [line.strip() for line in response.text.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    for line in reversed(lines[1:]):
        parts = line.split(",")
        if len(parts) < 2:
            continue
        value = parts[1].strip()
        if value in {"", ".", "NA"}:
            continue
        try:
            return float(value)
        except ValueError:
            continue
    return None


def _parse_fred_history(text: str, days: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in text.splitlines()[1:]:
        parts = line.strip().split(",")
        if len(parts) < 2:
            continue
        date, value = parts[0].strip(), parts[1].strip()
        if value in {"", ".", "NA"}:
            continue
        try:
            rows.append({"date": date, "value": float(value)})
        except ValueError:
            continue
    return rows[-days:] if days > 0 else rows


def _fetch_fred_history(series_id: str, days: int = 365) -> list[dict[str, Any]]:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    return _parse_fred_history(response.text, days)


def _fetch_vix_history(days: int = 365) -> list[dict[str, Any]]:
    history = yf.Ticker(VIX_TICKER).history(period="2y", auto_adjust=True)
    if history is None or history.empty:
        return []
    close = history["Close"].dropna()
    rows = [
        {"date": index.date().isoformat(), "value": float(value)}
        for index, value in close.items()
    ]
    return rows[-days:] if days > 0 else rows


def fetch_indicator_history(days: int = 365) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {
        "real_yield_10y": [],
        "hy_spread": [],
        "vix": [],
    }
    for key, fetcher in (
        ("real_yield_10y", lambda: _fetch_fred_history(REAL_YIELD_TICKER, days)),
        ("hy_spread", lambda: _fetch_fred_history(HY_SPREAD_TICKER, days)),
        ("vix", lambda: _fetch_vix_history(days)),
    ):
        try:
            result[key] = fetcher()
        except Exception as exc:  # noqa: BLE001 - best-effort external data
            logger.debug("Timing history {} fetch failed: {}", key, exc)
    return result


def _fetch_vix_indicators() -> dict[str, float | None]:
    history = yf.Ticker(VIX_TICKER).history(period="5d", auto_adjust=True)
    if history is None or history.empty:
        return {"vix": None, "vix_high": None, "vix_low": None}
    row = history.iloc[-1]
    close = row.get("Close")
    high = row.get("High", close)
    low = row.get("Low", close)
    return {
        "vix": float(close) if close is not None else None,
        "vix_high": float(high) if high is not None else None,
        "vix_low": float(low) if low is not None else None,
    }


def fetch_indicators() -> dict[str, float | None]:
    indicators: dict[str, float | None] = {
        "real_yield_10y": None,
        "hy_spread": None,
        "vix": None,
        "vix_high": None,
        "vix_low": None,
    }
    for key, fetcher in (
        ("real_yield_10y", lambda: _fetch_fred_last(REAL_YIELD_TICKER)),
        ("hy_spread", lambda: _fetch_fred_last(HY_SPREAD_TICKER)),
    ):
        try:
            indicators[key] = fetcher()
        except Exception as exc:  # noqa: BLE001 - best-effort external data
            logger.debug("Timing indicator {} fetch failed: {}", key, exc)
    try:
        indicators.update(_fetch_vix_indicators())
    except Exception as exc:  # noqa: BLE001 - best-effort external data
        logger.debug("VIX indicators fetch failed: {}", exc)
    return indicators


def _update_real_rate_rule(
    previous: dict[str, Any], real_yield: float | None
) -> dict[str, Any]:
    active = bool(previous.get("active", False))
    if real_yield is not None:
        if active and real_yield > REAL_RATE_RESET_THRESHOLD:
            active = False
        elif not active and real_yield < REAL_RATE_NEGATIVE_THRESHOLD:
            active = True
    return {
        "active": active,
        "real_yield_10y": real_yield,
        "swaps": [
            "Danske Invest Globala Realräntor -> Amundi US Inflation Expectations 10Y (UINF) + Amundi Euro Inflation Expectations 2-10Y (EUIN)",
            "Captor Iris Bond -> AMF Räntefond Kort",
            "Captor Aster Global Credit -> Captor Aster Global Credit Short-term",
            "IS04 -> iShares $ Treasury Bond 0-1yr (IBCC)",
            "CEB1 -> iShares € Govt Bond 0-1yr (EUN6)",
        ]
        if active
        else [],
    }


def _update_credit_spread_rule(
    previous: dict[str, Any], spread: float | None
) -> dict[str, Any]:
    active = bool(previous.get("active", False))
    if spread is not None:
        if active and spread < HY_SPREAD_RESET_THRESHOLD:
            active = False
        elif not active and spread > HY_SPREAD_HIGH_THRESHOLD:
            active = True
    return {
        "active": active,
        "hy_spread": spread,
        "swaps": [
            "Captor Iris Bond -> Captor Aster Global Credit",
            "Captor Aster Global Credit -> Captor Aster Global High Yield (or QDVQ)",
        ]
        if active
        else [],
    }


def _update_vix_rule(
    previous: dict[str, Any],
    *,
    portfolio_value: float | None,
    vix: float | None,
    vix_high: float | None = None,
    vix_low: float | None = None,
    max_steps: int = 4,
    step_size_pct: float = 1.0,
    now: float | None = None,
) -> dict[str, Any]:
    state = dict(previous)
    state.setdefault("ath_value", None)
    state.setdefault("ath_date", None)
    state.setdefault("stage", "idle")
    state.setdefault("peak_value", None)
    state.setdefault("steps_bought", 0)
    state.setdefault("max_steps", max_steps)
    state.setdefault("step_size_pct", step_size_pct)
    if vix_high is None:
        vix_high = vix
    if vix_low is None:
        vix_low = vix
    timestamp = time.time() if now is None else now

    if portfolio_value is not None and portfolio_value > 0:
        ath_value = state.get("ath_value")
        if ath_value is None:
            state["ath_value"] = portfolio_value
            state["ath_date"] = datetime.fromtimestamp(timestamp, tz=UTC).isoformat()
            state["peak_value"] = portfolio_value
        elif state.get("stage") in {
            "half_sold",
            "fully_sold",
        } and portfolio_value >= float(ath_value):
            # After a VIX-rule trigger, wait for a new ATH before resetting.
            state["ath_value"] = portfolio_value
            state["ath_date"] = datetime.fromtimestamp(timestamp, tz=UTC).isoformat()
            state["peak_value"] = portfolio_value
            state["stage"] = "idle"
            state["steps_bought"] = 0
        if state.get("stage") in {"buy", "half_sold"}:
            state["peak_value"] = max(
                float(state.get("peak_value") or portfolio_value), portfolio_value
            )

    stage = state.get("stage", "idle")
    ath_value = state.get("ath_value")
    signals: list[str] = []
    steps_bought = int(state.get("steps_bought") or 0)
    max_steps = int(state.get("max_steps") or max_steps)
    step_size_pct = float(state.get("step_size_pct") or step_size_pct)

    if portfolio_value is not None and ath_value and vix is not None:
        gain_since_ath = portfolio_value / float(ath_value) - 1.0
        if stage in {"idle", "buy"} and steps_bought < max_steps:
            next_threshold = 0.07 + 0.01 * steps_bought
            if gain_since_ath > next_threshold and (
                vix_low is not None and (vix_low < 20.0 or vix_low < 12.0)
            ):
                steps_bought += 1
                state["steps_bought"] = steps_bought
                state["stage"] = "buy"
                state["peak_value"] = portfolio_value
                signals.append("buy_long_vol")
                state["suggested_allocation_pct"] = round(
                    steps_bought * step_size_pct, 2
                )
        if stage in {"buy", "half_sold"}:
            peak = float(state.get("peak_value") or portfolio_value)
            drawdown = portfolio_value / peak - 1.0
            if drawdown <= -0.07 and (
                vix_high is not None and (vix_high > 45.0 or vix_high > 60.0)
            ):
                state["stage"] = "fully_sold"
                state["steps_bought"] = 0
                signals.append("sell_all_long_vol")
            elif drawdown <= -0.04 and (
                vix_high is not None and (vix_high > 30.0 or vix_high > 40.0)
            ):
                if stage == "buy":
                    state["stage"] = "half_sold"
                    signals.append("sell_half_long_vol")
                elif drawdown <= -0.07:
                    state["stage"] = "fully_sold"
                    state["steps_bought"] = 0
                    signals.append("sell_all_long_vol")

    state["vix"] = vix
    state["vix_high"] = vix_high
    state["vix_low"] = vix_low
    state["signals"] = signals
    state["portfolio_value"] = portfolio_value
    state["updated_at"] = datetime.fromtimestamp(timestamp, tz=UTC).isoformat()
    return state


def evaluate_timing_rules(
    *,
    portfolio_value: float | None = None,
    indicators: dict[str, float | None] | None = None,
    now: float | None = None,
    state: dict[str, Any] | None = None,
    fetch: bool = True,
) -> dict[str, Any]:
    """Evaluate all three rules and persist the resulting state."""
    if indicators is None:
        indicators = fetch_indicators() if fetch else {}
    if state is None:
        state = load_state()
    timing = dict(state.get("timing") or {})
    timing["real_rate"] = _update_real_rate_rule(
        timing.get("real_rate") or {}, indicators.get("real_yield_10y")
    )
    timing["credit_spread"] = _update_credit_spread_rule(
        timing.get("credit_spread") or {}, indicators.get("hy_spread")
    )
    timing["vix"] = _update_vix_rule(
        timing.get("vix") or {},
        portfolio_value=portfolio_value,
        vix=indicators.get("vix"),
        vix_high=indicators.get("vix_high"),
        vix_low=indicators.get("vix_low"),
        now=now,
    )
    state["timing"] = timing
    save_state(state)
    return timing
