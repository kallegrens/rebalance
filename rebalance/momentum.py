"""Momentum scoring for rebalancing.

The Patreon guide defines momentum as either the average return over the latest
1, 3, 6, 9 and 12 months or the latest 6-month return.  This module fetches
price history with yfinance and returns a single score per ticker (the average
of the available lookback returns by default).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

import pandas as pd
import yfinance as yf
from loguru import logger

DEFAULT_LOOKBACKS_MONTHS: tuple[int, ...] = (1, 3, 6, 9, 12)
DEFAULT_HISTORY_PERIOD = "2y"


def _month_return(close: pd.Series, months: int) -> float | None:
    if close.empty:
        return None
    last_date = close.index[-1]
    target_date = last_date - pd.DateOffset(months=months)
    past = close[close.index <= target_date]
    if past.empty:
        return None
    start = float(past.iloc[-1])
    end = float(close.iloc[-1])
    if start <= 0.0:
        return None
    return end / start - 1.0


def momentum_from_history(
    history: pd.DataFrame,
    lookbacks_months: Sequence[int] = DEFAULT_LOOKBACKS_MONTHS,
) -> float | None:
    """Return the average lookback return for a price history DataFrame."""
    if history is None or history.empty or "Close" not in history:
        return None
    close = history["Close"].dropna()
    returns = [
        value
        for months in lookbacks_months
        if (value := _month_return(close, months)) is not None
    ]
    if not returns:
        return None
    return float(sum(returns) / len(returns))


def compute_momentum_scores(
    tickers: Iterable[str],
    *,
    lookbacks_months: Sequence[int] = DEFAULT_LOOKBACKS_MONTHS,
    history_period: str = DEFAULT_HISTORY_PERIOD,
    history_fetcher: Callable[[str], pd.DataFrame] | None = None,
) -> dict[str, float]:
    """Compute momentum scores for *tickers*.

    Failures for individual tickers are logged and skipped; callers should
    treat a missing ticker as having no momentum signal.
    """
    if history_fetcher is None:

        def history_fetcher(ticker: str) -> pd.DataFrame:
            return yf.Ticker(ticker).history(period=history_period, auto_adjust=True)

    scores: dict[str, float] = {}
    for ticker in tickers:
        try:
            history = history_fetcher(ticker)
            score = momentum_from_history(history, lookbacks_months)
        except Exception as exc:  # noqa: BLE001 - best-effort external data
            logger.warning("Momentum fetch failed for {}: {}", ticker, exc)
            continue
        if score is not None:
            scores[ticker] = score
    return scores
