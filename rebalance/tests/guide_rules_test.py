"""Regression tests for the current Patreon Advanced-portfolio rules."""

from unittest.mock import patch

import pandas as pd
import pytest

from rebalance import Asset, Portfolio
from rebalance.band_checker import (
    DEFAULT_BAND_SIGMA,
    BandSettings,
    check_bands,
)
from rebalance.band_targets import build_band_rebalance_plan
from rebalance.leverage import build_leverage_report
from rebalance.momentum import momentum_from_history
from rebalance.money import Price
from rebalance.rebalance_view import build_rebalance_view, merge_rebalance_view
from rebalance.schemas import PortfolioConfig
from rebalance.state import should_notify_trigger
from rebalance.timing import (
    _update_credit_spread_rule,
    _update_real_rate_rule,
    _update_vix_rule,
)


def _portfolio(holdings: dict[str, float], cash: float = 0.0) -> Portfolio:
    p = Portfolio()
    p.common_currency = "USD"
    p.selling_allowed = False
    with patch(
        "rebalance.asset.fetch_yfinance_price", return_value=Price(100.0, "USD")
    ):
        for ticker, qty in holdings.items():
            p.add_asset(Asset(ticker, quantity=qty, fractional=True))
    if cash:
        p.add_cash(cash, "USD")
    return p


def test_advanced_default_band_sigma_and_tolerance():
    assert DEFAULT_BAND_SIGMA == 2.0
    settings = BandSettings(volatility_pct=10.0)
    assert settings.band_sigma == 2.0
    assert settings.tolerance_fraction == 0.5


def test_tolerance_fraction_can_be_quarter_for_grund():
    p = _portfolio({"A": 55.0, "REST": 945.0})
    status = check_bands(
        p,
        {"A": 5.5, "REST": 94.5},
        {"A": BandSettings(volatility_pct=10.0, tolerance_fraction=0.25)},
    )[0]
    assert status.upper_tolerance == pytest.approx(5.5 + 0.25 * (6.6 - 5.5))
    assert status.lower_tolerance == pytest.approx(5.5 + 0.25 * (4.4 - 5.5))


def test_upper_trigger_sells_to_tolerance_and_buys_other_assets():
    p = _portfolio({"TRIG": 70.0, "BUY": 30.0})
    target = {"TRIG": 50.0, "BUY": 50.0}
    statuses = check_bands(p, target, {"TRIG": 10.0, "BUY": 100.0})
    plan = build_band_rebalance_plan(p, target, statuses)
    trig = plan.status_by_ticker["TRIG"]

    assert trig.direction == "above"
    assert plan.effective_targets["TRIG"] == pytest.approx(trig.upper_tolerance)
    assert plan.effective_targets["TRIG"] < trig.upper_band
    assert plan.effective_targets["BUY"] > 30.0
    assert plan.effective_targets["BUY"] <= 50.0
    assert "TRIG" not in plan.selected_recipients


def test_lower_trigger_is_feasible_and_uses_sell_counterparty():
    p = _portfolio({"TRIG": 30.0, "SELL": 70.0})
    target = {"TRIG": 50.0, "SELL": 50.0}
    statuses = check_bands(p, target, {"TRIG": 10.0, "SELL": 100.0})
    plan = build_band_rebalance_plan(p, target, statuses)
    trig = plan.status_by_ticker["TRIG"]

    assert trig.direction == "below"
    assert plan.effective_targets["TRIG"] == pytest.approx(trig.lower_tolerance)
    assert plan.effective_targets["TRIG"] > trig.lower_band
    assert plan.effective_targets["SELL"] < 70.0
    assert plan.effective_targets["SELL"] >= 50.0
    assert plan.selected_recipients.get("SELL") == "sell"


def test_best_and_worst_momentum_selection():
    p = _portfolio({"TRIG": 60.0, "BEST": 20.0, "UNDER": 20.0})
    target = {"TRIG": 40.0, "BEST": 30.0, "UNDER": 30.0}
    statuses = check_bands(
        p,
        target,
        {"TRIG": 10.0, "BEST": 100.0, "UNDER": 100.0},
    )
    plan = build_band_rebalance_plan(
        p,
        target,
        statuses,
        momentum_scores={"TRIG": 0.9, "BEST": 0.5, "UNDER": -0.1},
    )

    assert "BEST" in plan.selected_recipients
    assert "UNDER" in plan.selected_recipients
    assert "TRIG" not in plan.selected_recipients


def test_momentum_from_history_average_lookbacks():
    dates = pd.date_range("2025-01-01", periods=400, freq="D")
    close = pd.Series([100.0 * (1.01**i) for i in range(len(dates))], index=dates)
    history = pd.DataFrame({"Close": close})
    score = momentum_from_history(history, lookbacks_months=(1, 3, 6))
    assert score is not None
    assert score > 0


def test_trigger_notification_dedup(tmp_path):
    state_file = tmp_path / "state.json"
    trigger = type("T", (), {"ticker": "AAA", "direction": "above"})()

    assert should_notify_trigger([trigger], now=1000.0, path=state_file) is True
    assert should_notify_trigger([trigger], now=1010.0, path=state_file) is False
    assert should_notify_trigger([], now=1020.0, path=state_file) is False
    assert should_notify_trigger([trigger], now=1030.0, path=state_file) is True


def test_timing_rule_hysteresis():
    state = _update_real_rate_rule({}, -1.0)
    assert state["active"] is True
    assert _update_real_rate_rule(state, 0.0)["active"] is True
    assert _update_real_rate_rule(state, 1.0)["active"] is False

    credit = _update_credit_spread_rule({}, 11.0)
    assert credit["active"] is True
    assert _update_credit_spread_rule(credit, 5.0)["active"] is True
    assert _update_credit_spread_rule(credit, 3.0)["active"] is False


def test_vix_rule_buy_and_sell_stages():
    state = _update_vix_rule({}, portfolio_value=100.0, vix=15.0, now=1.0)
    state = _update_vix_rule(state, portfolio_value=108.0, vix=15.0, now=2.0)
    assert state["stage"] == "buy"

    state = _update_vix_rule(state, portfolio_value=103.0, vix=35.0, now=3.0)
    assert state["stage"] == "half_sold"

    state = _update_vix_rule(state, portfolio_value=99.0, vix=50.0, now=4.0)
    assert state["stage"] == "fully_sold"


def test_bh_macro_not_plus_approved_but_has_collateral_value():
    config = PortfolioConfig.model_validate(
        {
            "name": "test",
            "common_currency": "SEK",
            "leverage": {"margin_debt": {"amount": 0.0, "currency": "SEK"}},
            "assets": [
                {
                    "ticker": "BH",
                    "quantity": 1,
                    "target_allocation": 50.0,
                    "lending_value": 70.0,
                    "extended_lending_value": 70.0,
                    "interest_discount_eligible": False,
                    "instrument_type": "stock",
                },
                {
                    "ticker": "FUND1",
                    "quantity": 1,
                    "target_allocation": 25.0,
                    "lending_value": 80.0,
                    "extended_lending_value": 85.0,
                    "instrument_type": "fund",
                },
                {
                    "ticker": "FUND2",
                    "quantity": 1,
                    "target_allocation": 25.0,
                    "lending_value": 80.0,
                    "extended_lending_value": 85.0,
                    "instrument_type": "fund",
                },
            ],
        }
    )

    class FakeAsset:
        def __init__(self, ticker, value):
            self.ticker = ticker
            self.value = value
            self.name = ticker

        def market_value_in(self, _currency):
            return self.value

    class FakePortfolio:
        common_currency = "SEK"
        assets = {
            "BH": FakeAsset("BH", 500.0),
            "FUND1": FakeAsset("FUND1", 250.0),
            "FUND2": FakeAsset("FUND2", 250.0),
        }
        cash = {}

        def market_value(self, _currency):
            return 1000.0

        def cash_value(self, _currency):
            return 0.0

    report = build_leverage_report(FakePortfolio(), config)
    assert report["approved_holdings_value"] == pytest.approx(500.0)
    assert report["weighted_lending_value_pct"] == pytest.approx(77.5)
    assert report["portfolio_lending_value"] == pytest.approx(775.0)


def test_excluded_asset_is_removed_from_rebalance_view_and_merged_back():
    p = _portfolio({"CORE": 96.0, "VOL": 4.0})
    view, targets = build_rebalance_view(p, {"CORE": 96.0, "VOL": 4.0}, {"VOL"})

    assert "VOL" not in view.assets
    assert targets == pytest.approx({"CORE": 100.0})

    view.assets["CORE"].quantity = 100.0
    merged = merge_rebalance_view(p, view)
    assert merged.assets["VOL"].quantity == pytest.approx(4.0)
    assert merged.assets["CORE"].quantity == pytest.approx(100.0)


def test_vix_rule_step_ladder_and_daily_high_low():
    state = _update_vix_rule(
        {}, portfolio_value=100.0, vix=15.0, vix_high=16.0, vix_low=14.0, now=1.0
    )
    state = _update_vix_rule(
        state,
        portfolio_value=108.0,
        vix=15.0,
        vix_high=16.0,
        vix_low=14.0,
        now=2.0,
    )
    assert state["stage"] == "buy"
    assert state["steps_bought"] == 1
    assert state["suggested_allocation_pct"] == 1.0

    state = _update_vix_rule(
        state,
        portfolio_value=109.0,
        vix=15.0,
        vix_high=16.0,
        vix_low=14.0,
        now=3.0,
    )
    assert state["steps_bought"] == 2
    assert state["suggested_allocation_pct"] == 2.0

    state = _update_vix_rule(
        state,
        portfolio_value=104.0,
        vix=35.0,
        vix_high=36.0,
        vix_low=20.0,
        now=4.0,
    )
    assert state["stage"] == "half_sold"


def test_drawdown_driven_leverage_target_uses_bracket_and_buffer():
    config = PortfolioConfig.model_validate(
        {
            "name": "test",
            "common_currency": "SEK",
            "leverage": {
                "margin_debt": {"amount": 200.0, "currency": "SEK"},
                "target_leverage": 1.41,
                "target_mode": "drawdown",
                "drawdown_from_ath_pct": 0.0,
                "drawdown_buffer_pct": 8.0,
            },
            "assets": [
                {
                    "ticker": "AAA",
                    "quantity": 1,
                    "target_allocation": 60.0,
                    "lending_value": 70.0,
                    "extended_lending_value": 85.0,
                    "instrument_type": "other",
                },
                {
                    "ticker": "BBB",
                    "quantity": 1,
                    "target_allocation": 40.0,
                    "lending_value": 80.0,
                    "extended_lending_value": 90.0,
                    "instrument_type": "other",
                },
            ],
        }
    )

    class FakeAsset:
        def __init__(self, ticker, value):
            self.ticker = ticker
            self.value = value
            self.name = ticker

        def market_value_in(self, _currency):
            return self.value

    class FakePortfolio:
        common_currency = "SEK"
        assets = {"AAA": FakeAsset("AAA", 600.0), "BBB": FakeAsset("BBB", 400.0)}
        cash = {}

        def market_value(self, _currency):
            return 1000.0

        def cash_value(self, _currency):
            return 0.0

    report = build_leverage_report(FakePortfolio(), config)
    b = report["bracket_max_borrowing_ratio_pct"] / 100.0
    expected = 1.0 / (1.0 - b * (1.0 - 0.08))
    assert report["target_mode"] == "drawdown"
    assert report["target_leverage"] == pytest.approx(expected)
    assert report["configured_target_leverage"] == pytest.approx(1.41)
