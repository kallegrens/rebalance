from rebalance.web.app import _band_position_pct, _band_width_pct, _fmt_num, _fmt_pct
from rebalance.web.charts import build_chart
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


def test_build_chart_geometry_and_thresholds():
    chart = build_chart(
        [
            {"date": "2026-01-01", "value": 1.0},
            {"date": "2026-01-02", "value": 3.0},
            {"date": "2026-01-03", "value": 2.0},
        ],
        [{"label": "Reset", "value": 1.5, "kind": "reset"}],
    )
    assert chart["path"].startswith("M ")
    assert chart["area"].endswith("Z")
    assert len(chart["thresholds"]) == 1
    assert chart["thresholds"][0]["label"] == "Reset"
    assert chart["last_value"] == 2.0


def test_build_chart_empty_series():
    chart = build_chart([], [])
    assert chart["path"] == ""
    assert chart["last_value"] is None
