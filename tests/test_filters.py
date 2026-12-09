"""Optional entry filters: ADX, VWAP, slow EMA, volume, strong close."""
import datetime as dt
import math

from kavach import indicators as ind
from kavach.autotrader import entry_filters, score_setup


def _bars(closes, wick=0.2):
    t0 = dt.datetime(2026, 12, 9, 9, 15)
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        out.append({"time": t0 + dt.timedelta(minutes=5 * i), "open": prev, "close": c,
                    "high": max(prev, c) + wick, "low": min(prev, c) - wick})
        prev = c
    return out


def test_adx_high_in_a_trend_low_in_chop():
    trend = _bars([100 + i for i in range(60)])
    chop = _bars([100 + 3 * math.sin(i) for i in range(60)])
    h = lambda b: ([x["high"] for x in b], [x["low"] for x in b], [x["close"] for x in b])
    assert ind.adx(*h(trend)) > 40
    assert ind.adx(*h(chop)) < 20
    assert ind.adx(*h(trend[:10])) is None


def test_vwap_weights_by_volume():
    b = _bars([10, 20], wick=0)
    assert ind.vwap(b, [0, 0]) is None
    assert abs(ind.vwap(b, [1, 3]) - (10 * 1 + (10 + 20 + 20) / 3 * 3) / 4) < 1e-9


def test_filters_off_by_default_and_each_one_blocks():
    up = _bars([100 + 0.5 * i for i in range(60)])
    assert entry_filters(up, "CE", 1.0, None, {}) == ""
    assert "EMA50" in entry_filters(up, "PE", 1.0, None, {"trend_ema": 50})
    assert entry_filters(up, "CE", 1.0, None, {"trend_ema": 50}) == ""
    assert "volume" in entry_filters(up, "CE", 0.9, None, {"require_volume": 1.2})
    assert entry_filters(up, "CE", None, None, {"require_volume": 1.2}) == ""      # no data: not blocked
    assert "VWAP" in entry_filters(up, "CE", 1.0, 1000.0, {"vwap_filter": True})
    assert entry_filters(up, "CE", 1.0, 50.0, {"vwap_filter": True}) == ""
    chop = _bars([100 + 3 * math.sin(i) for i in range(60)])
    assert "ADX" in entry_filters(chop, "CE", 1.0, None, {"min_adx": 20})


def test_strong_close_needs_a_real_body_near_the_high():
    b = _bars([100] * 30)
    b[-1] = {**b[-1], "open": 100, "close": 101.9, "high": 102, "low": 99.9}
    assert entry_filters(b, "CE", 1.0, None, {"strong_close": True}) == ""
    b[-1] = {**b[-1], "open": 100, "close": 100.3, "high": 102, "low": 99.9}       # long upper wick
    assert "weak" in entry_filters(b, "CE", 1.0, None, {"strong_close": True})


def test_score_setup_reports_the_blocking_filter():
    closes = [100] * 25 + [100 + i for i in range(1, 8)]
    b = _bars(closes)
    s = score_setup(b, or_high=100.5, or_low=99.5, vol_ratio=0.5, macro=0, news=0, news_conf=0,
                    min_conf=0, triggers=("orb", "swing"), filters={"require_volume": 1.5})
    assert s.side is None and any("volume" in r for r in s.reasons)


def test_stock_profile_uses_the_study_winner_without_raising_risk():
    from kavach.autotrader import DEFAULTS
    from kavach.universe import STOCK_PROFILE, research_cfg
    assert STOCK_PROFILE["triggers"] == ["orb", "swing"]
    assert STOCK_PROFILE["min_adx"] == 20 and STOCK_PROFILE["target_pct"] == 80
    cfg = research_cfg("UBER")
    for k in ("risk_per_trade_pct", "stop_loss_pct", "daily_loss_pct", "max_open_risk_pct", "max_premium_pct"):
        assert cfg[k] == DEFAULTS[k]
    assert cfg["max_open_positions"] == 1
