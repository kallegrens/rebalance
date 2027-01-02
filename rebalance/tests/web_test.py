from rebalance.web.app import _band_position_pct, _band_width_pct, _fmt_num, _fmt_pct
from rebalance.web.service import categorize_plan_rows


def test_band_position_and_width_helpers():
    assert _band_position_pct(5.5, 5.5, 4.0, 7.0) == 0.0
    assert _band_position_pct(7.0, 5.5, 4.0, 7.0) == 100.0
    assert _band_position_pct(4.0, 5.5, 4.0, 7.0) == -100.0
    assert _band_width_pct(7.0, 5.5, 4.0, 7.0) == 50.0
    assert _band_width_pct(8.0, 5.5, 4.0, 7.0) == 50.0


def test_number_formatting_helpers():
    assert _fmt_num(1234.5, 1) == "1,234.5"
    assert _fmt_pct(12.345) == "12.35%"
    assert _fmt_num(None) == "—"


def test_categorize_plan_rows_marks_triggers_funding_and_no_action():
    status = type(
        "Status",
        (),
        {"ticker": "TRIG", "triggered": True, "direction": "above"},
    )()
    rows = [
        {"ticker": "TRIG"},
        {"ticker": "FUND"},
        {"ticker": "IDLE"},
        {"ticker": "EXIT"},
    ]
    exit_status = type(
        "Status",
        (),
        {"ticker": "EXIT", "triggered": True, "direction": "above"},
    )()
    enriched = categorize_plan_rows(
        rows,
        [status, exit_status],
        {"TRIG": 5.0, "FUND": 5.0, "IDLE": 5.0, "EXIT": 0.0},
        {"FUND": "buy"},
    )
    by_ticker = {row["ticker"]: row for row in enriched}
    assert by_ticker["TRIG"]["category"] == "trigger"
    assert by_ticker["FUND"]["category"] == "funding"
    assert by_ticker["IDLE"]["category"] == "no_action"
    assert by_ticker["EXIT"]["category"] == "trigger"
    assert by_ticker["EXIT"]["reason"] == "Target-zero exit"
