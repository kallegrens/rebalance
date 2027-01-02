from rebalance.web.app import _band_position_pct, _band_width_pct, _fmt_num, _fmt_pct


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
