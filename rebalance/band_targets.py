"""Helpers for rebalance target planning.

Normal rebalancing and band-aware rebalancing share the same plan shape.  Band
mode follows the Patreon Advanced-portfolio rules:

* a triggered asset is moved to its tolerance band;
* freed cash is allocated to the best-momentum fund plus the most-underweight
  fund (excluding the triggering fund), proportionally to current weights;
* a lower-band trigger is funded by selling the worst-momentum fund plus the
  most-overweight fund, proportionally to current weights;
* recipient caps prevent pushing the momentum fund above its upper band or the
  underweight fund above its target.

When momentum scores are unavailable the planner falls back to the most
underweight / most overweight assets, which the guide explicitly allows.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

_EPS = 1e-9


@dataclass(frozen=True)
class RebalancePlan:
    """Inputs derived for the optimizer and optional renderers."""

    effective_targets: dict[str, float]
    sellable_tickers: set[str] | None
    locked_tickers: set[str]
    forced_trades: dict[str, float]
    band_limits: dict[str, tuple[float, float]] = field(default_factory=dict)
    cash_inclusive_allocation: dict[str, float] = field(default_factory=dict)
    assets_only_allocation: dict[str, float] = field(default_factory=dict)
    status_by_ticker: dict[str, Any] = field(default_factory=dict)
    financing_adjustment: dict[str, Any] | None = None
    withdrawal_plan: dict[str, Any] | None = None
    momentum_scores: dict[str, float] = field(default_factory=dict)
    selected_recipients: dict[str, str] = field(default_factory=dict)


BandRebalancePlan = RebalancePlan


def reorder_target_allocation(
    portfolio, target_allocation: dict[str, float]
) -> dict[str, float]:
    """Return targets in portfolio asset order and validate ticker coverage."""
    ordered: dict[str, float] = {}
    try:
        for ticker in portfolio.assets:
            ordered[ticker] = target_allocation[ticker]
    except KeyError as err:
        raise ValueError(
            "target_allocation not compatible with the assets of the portfolio."
        ) from err
    return ordered


def build_rebalance_plan(
    portfolio,
    target_allocation: dict[str, float],
) -> RebalancePlan:
    """Build an unconstrained plan for a normal full rebalance."""
    ordered_targets = reorder_target_allocation(portfolio, target_allocation)
    return RebalancePlan(
        effective_targets=ordered_targets,
        sellable_tickers=None,
        locked_tickers=set(),
        forced_trades={},
    )


def status_lookup(statuses) -> dict[str, Any]:
    """Return band statuses keyed by ticker."""
    return {status.ticker: status for status in statuses}


def allocation_snapshots(portfolio) -> tuple[dict[str, float], dict[str, float]]:
    """Return cash-inclusive and assets-only allocation snapshots before trading."""
    common = portfolio._common_currency
    total_value = portfolio.value(common)
    if total_value <= 0:
        raise ValueError(
            "Portfolio total value after cash must be positive to rebalance."
        )

    cash_inclusive = {
        ticker: asset.market_value_in(common) / total_value * 100.0
        for ticker, asset in portfolio.assets.items()
    }

    assets_total = max(1.0, portfolio.market_value(common))
    assets_only = {
        ticker: asset.market_value_in(common) / assets_total * 100.0
        for ticker, asset in portfolio.assets.items()
    }

    return cash_inclusive, assets_only


def cash_inclusive_allocation(portfolio) -> dict[str, float]:
    """Return asset weights using total portfolio value, including cash."""
    cash_inclusive, _ = allocation_snapshots(portfolio)
    return cash_inclusive


def forced_liquidation_trades(assets, target_allocation: dict[str, float]):
    """Return exact trades required to wind target-zero positions down."""
    return {
        ticker: -asset.quantity
        for ticker, asset in assets.items()
        if target_allocation[ticker] == 0.0 and asset.quantity > 0
    }


def _allocate_with_caps(
    amount: float,
    candidates: list[tuple[str, float, float]],
) -> tuple[dict[str, float], float]:
    """Allocate *amount* across ``(ticker, cap, weight)`` candidates.

    Returns ``(allocations, leftover)``.  Allocation is proportional to weight
    and respects each candidate's cap.
    """
    allocations: dict[str, float] = {}
    remaining = max(0.0, amount)
    remaining_caps = {
        ticker: max(0.0, cap) for ticker, cap, _weight in candidates if cap > _EPS
    }
    weights = {ticker: max(0.0, weight) for ticker, _cap, weight in candidates}

    while remaining > _EPS and remaining_caps:
        total_weight = sum(weights.get(ticker, 0.0) for ticker in remaining_caps)
        if total_weight <= _EPS:
            weights = {ticker: 1.0 for ticker in remaining_caps}
            total_weight = float(len(remaining_caps))

        moved = 0.0
        for ticker in list(remaining_caps):
            share = remaining * weights[ticker] / total_weight
            take = min(share, remaining_caps[ticker])
            if take <= _EPS:
                continue
            allocations[ticker] = allocations.get(ticker, 0.0) + take
            remaining_caps[ticker] -= take
            moved += take
            if remaining_caps[ticker] <= _EPS:
                del remaining_caps[ticker]
        if moved <= _EPS:
            break
        remaining -= moved

    return allocations, remaining


def _recipient_cap(
    ticker: str,
    *,
    role: str,
    target: float,
    current: float,
    status: Any,
) -> float:
    if role == "momentum":
        return max(current, status.upper_band) if status is not None else 100.0
    if role == "underweight":
        return target
    if role == "worst_momentum":
        return min(current, status.lower_band) if status is not None else 0.0
    if role == "overweight":
        return target
    return target


def _buy_candidates(
    tickers: list[str],
    *,
    target_allocation: dict[str, float],
    current: dict[str, float],
    statuses: dict[str, Any],
    excluded: set[str],
    momentum_scores: dict[str, float],
) -> list[tuple[str, float, float]]:
    eligible = [
        ticker
        for ticker in tickers
        if target_allocation[ticker] > 0.0 and ticker not in excluded
    ]
    if not eligible:
        return []

    momentum_order = sorted(
        [ticker for ticker in eligible if ticker in momentum_scores],
        key=lambda ticker: momentum_scores[ticker],
        reverse=True,
    )
    underweight_order = sorted(
        eligible,
        key=lambda ticker: target_allocation[ticker] - current.get(ticker, 0.0),
        reverse=True,
    )

    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    if momentum_order:
        ordered.append((momentum_order[0], "momentum"))
        seen.add(momentum_order[0])
    if underweight_order and underweight_order[0] not in seen:
        ordered.append((underweight_order[0], "underweight"))
        seen.add(underweight_order[0])
    for ticker in underweight_order:
        if ticker not in seen:
            ordered.append((ticker, "underweight"))
            seen.add(ticker)
    for ticker in momentum_order:
        if ticker not in seen:
            ordered.append((ticker, "momentum"))
            seen.add(ticker)

    candidates: list[tuple[str, float, float]] = []
    for ticker, role in ordered:
        status = statuses.get(ticker)
        cap = _recipient_cap(
            ticker,
            role=role,
            target=target_allocation[ticker],
            current=current.get(ticker, 0.0),
            status=status,
        )
        room = cap - current.get(ticker, 0.0)
        if room <= _EPS:
            continue
        weight = current.get(ticker, 0.0) or target_allocation[ticker]
        candidates.append((ticker, room, weight))
    return candidates


def _sell_candidates(
    tickers: list[str],
    *,
    target_allocation: dict[str, float],
    current: dict[str, float],
    statuses: dict[str, Any],
    excluded: set[str],
    momentum_scores: dict[str, float],
    assets,
) -> list[tuple[str, float, float]]:
    eligible = [
        ticker
        for ticker in tickers
        if target_allocation[ticker] > 0.0
        and ticker not in excluded
        and assets[ticker].quantity > 0
    ]
    if not eligible:
        return []

    momentum_order = sorted(
        [ticker for ticker in eligible if ticker in momentum_scores],
        key=lambda ticker: momentum_scores[ticker],
    )
    overweight_order = sorted(
        eligible,
        key=lambda ticker: current.get(ticker, 0.0) - target_allocation[ticker],
        reverse=True,
    )

    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    if momentum_order:
        ordered.append((momentum_order[0], "worst_momentum"))
        seen.add(momentum_order[0])
    if overweight_order and overweight_order[0] not in seen:
        ordered.append((overweight_order[0], "overweight"))
        seen.add(overweight_order[0])
    for ticker in overweight_order:
        if ticker not in seen:
            ordered.append((ticker, "overweight"))
            seen.add(ticker)
    for ticker in momentum_order:
        if ticker not in seen:
            ordered.append((ticker, "worst_momentum"))
            seen.add(ticker)

    candidates: list[tuple[str, float, float]] = []
    for ticker, role in ordered:
        status = statuses.get(ticker)
        floor = _recipient_cap(
            ticker,
            role=role,
            target=target_allocation[ticker],
            current=current.get(ticker, 0.0),
            status=status,
        )
        room = current.get(ticker, 0.0) - floor
        if room <= _EPS:
            continue
        weight = current.get(ticker, 0.0) or target_allocation[ticker]
        candidates.append((ticker, room, weight))
    return candidates


def _effective_targets(
    assets,
    target_allocation: dict[str, float],
    statuses: dict[str, Any],
    current: dict[str, float],
    *,
    momentum_scores: dict[str, float],
) -> tuple[dict[str, float], dict[str, str]]:
    targets: dict[str, float] = {}
    for ticker, asset in assets.items():
        target = target_allocation[ticker]
        status = statuses.get(ticker)
        if target == 0.0:
            targets[ticker] = 0.0
        elif asset.quantity == 0:
            targets[ticker] = target
        elif status is not None and status.direction == "above":
            targets[ticker] = status.upper_tolerance
        elif status is not None and status.direction == "below":
            targets[ticker] = status.lower_tolerance
        else:
            targets[ticker] = current.get(ticker, 0.0)

    residual = 100.0 - sum(targets.values())
    excluded = {
        ticker for ticker, status in statuses.items() if status.direction is not None
    }
    roles: dict[str, str] = {}
    if abs(residual) <= _EPS:
        return targets, roles

    if residual > 0.0:
        candidates = _buy_candidates(
            list(assets),
            target_allocation=target_allocation,
            current=current,
            statuses=statuses,
            excluded=excluded,
            momentum_scores=momentum_scores,
        )
        allocations, leftover = _allocate_with_caps(residual, candidates)
        for ticker, amount in allocations.items():
            targets[ticker] += amount
            roles[ticker] = "buy"
        if leftover > _EPS:
            # Large deposits / multi-trigger cases: deploy remaining cash into
            # below-triggered assets up to their configured target.
            fallback_candidates: list[tuple[str, float, float]] = []
            for ticker in assets:
                status = statuses.get(ticker)
                target = target_allocation[ticker]
                if (
                    target > 0.0
                    and status is not None
                    and status.direction == "below"
                    and current.get(ticker, 0.0) < target
                ):
                    fallback_candidates.append(
                        (
                            ticker,
                            target - current.get(ticker, 0.0),
                            current.get(ticker, 0.0) or target,
                        )
                    )
            fallback_allocations, _leftover = _allocate_with_caps(
                leftover, fallback_candidates
            )
            for ticker, amount in fallback_allocations.items():
                targets[ticker] += amount
                roles[ticker] = "buy"
        return targets, roles

    candidates = _sell_candidates(
        list(assets),
        target_allocation=target_allocation,
        current=current,
        statuses=statuses,
        excluded=excluded,
        momentum_scores=momentum_scores,
        assets=assets,
    )
    allocations, leftover = _allocate_with_caps(-residual, candidates)
    for ticker, amount in allocations.items():
        targets[ticker] -= amount
        roles[ticker] = "sell"
    if leftover > _EPS:
        # All assets are triggered or frozen with no non-triggered sell
        # counterparty: reduce triggered assets toward their lower band/target.
        fallback_candidates: list[tuple[str, float, float]] = []
        for ticker, status in statuses.items():
            target = target_allocation[ticker]
            if target <= 0.0:
                continue
            if status.direction == "below":
                floor = max(0.0, status.lower_band)
            elif status.direction == "above":
                floor = target
            else:
                continue
            room = targets.get(ticker, 0.0) - floor
            if room > _EPS:
                fallback_candidates.append((ticker, room, targets.get(ticker, 0.0)))
        fallback_allocations, _leftover = _allocate_with_caps(
            leftover, fallback_candidates
        )
        for ticker, amount in fallback_allocations.items():
            targets[ticker] -= amount
            roles[ticker] = "sell"
    return targets, roles


def build_locked_tickers(
    assets,
    target_allocation: dict[str, float],
    statuses: dict[str, Any],
    lock_non_triggered: bool,
    effective_targets: dict[str, float] | None = None,
    current_allocation: dict[str, float] | None = None,
) -> set[str]:
    """Return tickers that must not be traded.

    Non-triggered assets are frozen unless the guide's best/worst selection
    explicitly made them a buy/sell recipient.
    """
    if not lock_non_triggered:
        return set()
    locked: set[str] = set()
    for ticker, target in target_allocation.items():
        if target <= 0.0 or assets[ticker].quantity <= 0:
            continue
        status = statuses.get(ticker)
        if status is not None and status.direction is not None:
            continue
        if (
            effective_targets is not None
            and current_allocation is not None
            and abs(
                effective_targets.get(ticker, current_allocation.get(ticker, 0.0))
                - current_allocation.get(ticker, 0.0)
            )
            > _EPS
        ):
            continue
        locked.add(ticker)
    return locked


def build_sellable_tickers(
    assets,
    target_allocation: dict[str, float],
    statuses: dict[str, Any],
    cash_inclusive_allocation: dict[str, float],
    effective_targets: dict[str, float],
    locked_tickers: set[str] | None = None,
) -> set[str]:
    """Return tickers that may be sold during band-aware optimization."""
    locked_tickers = locked_tickers or set()
    sellable = {
        ticker for ticker, status in statuses.items() if status.direction == "above"
    }
    sellable.update(
        ticker
        for ticker, asset in assets.items()
        if target_allocation[ticker] == 0.0 and asset.quantity > 0
    )
    sellable.update(
        ticker
        for ticker in assets
        if cash_inclusive_allocation.get(ticker, 0.0)
        > effective_targets.get(ticker, 0.0) + _EPS
    )
    return sellable - locked_tickers


def build_band_limits(
    target_allocation: dict[str, float], statuses: dict[str, Any]
) -> dict[str, tuple[float, float]]:
    """Return hard optimizer band constraints for positive-target assets."""
    return {
        ticker: (status.lower_band, status.upper_band)
        for ticker, status in statuses.items()
        if target_allocation.get(ticker, 0.0) > 0.0
    }


def build_band_rebalance_plan(
    portfolio,
    target_allocation: dict[str, float],
    statuses,
    lock_non_triggered: bool = True,
    financing_adjustment: dict[str, Any] | None = None,
    withdrawal_plan: dict[str, Any] | None = None,
    momentum_scores: Mapping[str, float] | None = None,
) -> RebalancePlan:
    """Build all derived inputs for a band-aware rebalance."""
    target_allocation = reorder_target_allocation(portfolio, target_allocation)
    statuses_by_ticker = status_lookup(statuses)
    cash_inclusive_allocation, assets_only_allocation = allocation_snapshots(portfolio)
    momentum_scores = dict(momentum_scores or {})
    effective_targets, roles = _effective_targets(
        portfolio.assets,
        target_allocation,
        statuses_by_ticker,
        cash_inclusive_allocation,
        momentum_scores=momentum_scores,
    )
    locked_tickers = build_locked_tickers(
        portfolio.assets,
        target_allocation,
        statuses_by_ticker,
        lock_non_triggered,
        effective_targets=effective_targets,
        current_allocation=cash_inclusive_allocation,
    )
    forced_trades = forced_liquidation_trades(portfolio.assets, target_allocation)
    sellable_tickers = build_sellable_tickers(
        portfolio.assets,
        target_allocation,
        statuses_by_ticker,
        cash_inclusive_allocation,
        effective_targets,
        locked_tickers,
    )
    band_limits = build_band_limits(target_allocation, statuses_by_ticker)

    return RebalancePlan(
        effective_targets=effective_targets,
        sellable_tickers=sellable_tickers,
        locked_tickers=locked_tickers,
        forced_trades=forced_trades,
        band_limits=band_limits,
        cash_inclusive_allocation=cash_inclusive_allocation,
        assets_only_allocation=assets_only_allocation,
        status_by_ticker=statuses_by_ticker,
        financing_adjustment=financing_adjustment,
        withdrawal_plan=withdrawal_plan,
        momentum_scores=momentum_scores,
        selected_recipients=roles,
    )
