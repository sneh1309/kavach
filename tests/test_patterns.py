"""Chart/candle pattern recognition and the late-entry / reversal / support filters."""
import datetime as dt

import pytest

from kavach import patterns as pt
from kavach.autotrader import entry_filters

pytestmark = pytest.mark.skipif(pt.talib is None, reason="TA-Lib not installed")


def _bars(ohlc):
    t0 = dt.datetime(2026, 12, 10, 9, 30)
    return [{"time": t0 + dt.timedelta(minutes=5 * i), "open": o, "high": h, "low": l, "close": c}
            for i, (o, h, l, c) in enumerate(ohlc)]


def _flat(n, px=100.0, w=0.3):
    return [(px, px + w, px - w, px) for _ in range(n)]


def test_extension_measures_how_far_price_ran_from_its_average():
    drop = _flat(40) + [(100 - i, 100 - i + 0.2, 100 - i - 1.2, 100 - i - 1) for i in range(8)]
    x = pt.extension_atr(_bars(drop))
    assert x < -2
    assert "late entry" in entry_filters(_bars(drop), "PE", 1.0, None, {"max_extension_atr": 2.0})
    assert entry_filters(_bars(drop), "PE", 1.0, None, {"max_extension_atr": 10}) == ""


def test_hammer_after_a_drop_vetoes_a_put_but_not_a_call():
    ohlc = _flat(20) + [(100 - i, 100 - i + 0.1, 100 - i - 1.1, 100 - i - 1) for i in range(6)]
    ohlc.append((94.0, 94.1, 91.0, 94.05))                   # long lower shadow, tiny body at the top
    b = _bars(ohlc)
    assert "hammer" in pt.reversal_against(b, "PE")
    assert pt.reversal_against(b, "CE") == ""
    assert "reversal" in entry_filters(b, "PE", 1.0, None, {"reversal_veto": True})


def test_bear_flag_breakdown_is_recognised():
    pole = [(100 - 1.5 * i, 100 - 1.5 * i + 0.2, 100 - 1.5 * (i + 1) - 0.2, 100 - 1.5 * (i + 1)) for i in range(4)]
    cons = [(94.0, 94.6, 93.8, 94.3), (94.3, 94.7, 94.0, 94.4), (94.4, 94.8, 94.1, 94.2), (94.2, 94.6, 93.9, 94.1)]
    brk = [(94.1, 94.2, 92.8, 93.0)]
    b = _bars(_flat(20) + pole + cons + brk)
    assert pt.flag(b, "PE") and not pt.flag(b, "CE")
    assert "bear flag" in pt.chart_confirms(b, "PE")


def test_double_bottom_blocks_a_put_into_support():
    leg = lambda a, z, n: [(a + (z - a) * k / n, max(a + (z - a) * k / n, a + (z - a) * (k + 1) / n) + 0.1,
                            min(a + (z - a) * k / n, a + (z - a) * (k + 1) / n) - 0.1, a + (z - a) * (k + 1) / n)
                           for k in range(n)]
    ohlc = _flat(10) + leg(100, 95, 6) + leg(95, 99, 6) + leg(99, 95.05, 6) + leg(95.05, 95.25, 2)
    b = _bars(ohlc)
    assert pt.double_top_bottom(b, "PE") == "double bottom"
    assert "double bottom" in entry_filters(b, "PE", 1.0, None, {"support_veto": True})
    assert pt.double_top_bottom(b, "CE") == ""


def test_cup_and_handle_breakout():
    import math
    cup = [100 - 4 * math.sin(math.pi * k / 30) for k in range(31)]
    handle = [99.2, 98.9, 99.1]
    closes = [100.0] * 10 + cup + handle + [101.0]
    ohlc, prev = [], closes[0]
    for c in closes:
        ohlc.append((prev, max(prev, c) + 0.15, min(prev, c) - 0.15, c))
        prev = c
    assert pt.cup_handle(_bars(ohlc), "CE")
    assert not pt.cup_handle(_bars(ohlc), "PE")


def test_all_61_talib_candle_patterns_are_available():
    assert len(pt._CDL) == 61 and pt.BULL_REVERSAL <= set(pt._CDL) and pt.BEAR_REVERSAL <= set(pt._CDL)


def test_pattern_rules_are_compared_on_paper_not_traded():
    from kavach.universe import COMPARE_MODES, STOCK_PROFILE
    assert COMPARE_MODES["patterns"] == {"rich_patterns": True}
    for k in ("rich_patterns", "max_extension_atr", "reversal_veto", "support_veto"):
        assert k not in STOCK_PROFILE
