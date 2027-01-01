"""View helpers for assets excluded from rebalancing.

The guide/Transactions pattern excludes a long-volatility instrument from
rebalancing while keeping its value in total capital and leverage.  The
rebalanced remainder is normalised to 100% for band checks and trade planning.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any


def excluded_tickers_from_config(config) -> set[str]:
    return {
        asset.ticker
        for asset in getattr(config, "assets", [])
        if getattr(asset, "exclude_from_rebalancing", False)
    }


def build_rebalance_view(
    portfolio,
    target_allocation: Mapping[str, float],
    excluded_tickers: Iterable[str],
) -> tuple[Any, dict[str, float]]:
    excluded = set(excluded_tickers)
    if not excluded:
        return portfolio, dict(target_allocation)

    view = copy.deepcopy(portfolio)
    for ticker in excluded:
        view._assets.pop(ticker, None)

    included = {
        ticker: float(weight)
        for ticker, weight in target_allocation.items()
        if ticker not in excluded
    }
    total = sum(included.values())
    if total <= 0:
        return view, included
    normalized = {ticker: weight / total * 100.0 for ticker, weight in included.items()}
    return view, normalized


def merge_rebalance_view(original_portfolio, view_portfolio):
    """Copy traded quantities/cash from *view_portfolio* back onto the original.

    Excluded assets keep their original quantities.  This produces a portfolio
    suitable for leverage/capital reporting after rebalancing only the view.
    """
    merged = copy.deepcopy(original_portfolio)
    for ticker, asset in view_portfolio.assets.items():
        if ticker in merged.assets:
            merged.assets[ticker].quantity = asset.quantity
    merged.cash = copy.deepcopy(view_portfolio.cash)
    return merged
