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


def _fetch_vix_last() -> float | None:
    history = yf.Ticker(VIX_TICKER).history(period="5d", auto_adjust=True)
    if history is None or history.empty:
        return None
    return float(history["Close"].dropna().iloc[-1])


def fetch_indicators() -> dict[str, float | None]:
    indicators: dict[str, float | None] = {
        "real_yield_10y": None,
        "hy_spread": None,
        "vix": None,
    }
    for key, fetcher in (
        ("real_yield_10y", lambda: _fetch_fred_last(REAL_YIELD_TICKER)),
        ("hy_spread", lambda: _fetch_fred_last(HY_SPREAD_TICKER)),
        ("vix", _fetch_vix_last),
    ):
        try:
            indicators[key] = fetcher()
        except Exception as exc:  # noqa: BLE001 - best-effort external data
            logger.debug("Timing indicator {} fetch failed: {}", key, exc)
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
    now: float | None = None,
) -> dict[str, Any]:
    state = dict(previous)
    state.setdefault("ath_value", None)
    state.setdefault("ath_date", None)
    state.setdefault("stage", "idle")
    state.setdefault("peak_value", None)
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
        if state.get("stage") in {"buy", "half_sold"}:
            state["peak_value"] = max(
                float(state.get("peak_value") or portfolio_value), portfolio_value
            )

    stage = state.get("stage", "idle")
    ath_value = state.get("ath_value")
    signals: list[str] = []

    if portfolio_value is not None and ath_value and vix is not None:
        gain_since_ath = portfolio_value / float(ath_value) - 1.0
        if stage == "idle" and gain_since_ath > 0.07 and (vix < 20.0 or vix < 12.0):
            state["stage"] = "buy"
            state["peak_value"] = portfolio_value
            signals.append("buy_long_vol")
        elif stage in {"buy", "half_sold"}:
            peak = float(state.get("peak_value") or portfolio_value)
            drawdown = portfolio_value / peak - 1.0
            if drawdown <= -0.07 and (vix > 45.0 or vix > 60.0):
                state["stage"] = "fully_sold"
                signals.append("sell_all_long_vol")
            elif drawdown <= -0.04 and (vix > 30.0 or vix > 40.0):
                if stage == "buy":
                    state["stage"] = "half_sold"
                    signals.append("sell_half_long_vol")
                elif drawdown <= -0.07:
                    state["stage"] = "fully_sold"
                    signals.append("sell_all_long_vol")

    state["vix"] = vix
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
        now=now,
    )
    state["timing"] = timing
    save_state(state)
    return timing
