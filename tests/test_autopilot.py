"""Autopilot rules: patterns, setup scoring, sizing, contracts, exits, limits, overnight rule."""
import datetime as dt

import pytest

from kavach import autotrader as at
from kavach.autotrader import (DEFAULTS, IST, Contract, DayEngine, candle_patterns, choose_contract,
                               historical_expiry, lots_for, score_setup, should_hold_overnight)

CFG = dict(DEFAULTS)


def bar(t, o, h, l, c):
    return {"time": t, "open": o, "high": h, "low": l, "close": c}


# ---------------------------------------------------------------- patterns
def test_patterns():
    t = dt.datetime(2026, 11, 30, 10, 0, tzinfo=IST)
    assert "bullish engulfing" in candle_patterns([bar(t, 10, 10.2, 9.4, 9.5), bar(t, 9.4, 10.6, 9.3, 10.5)])
    assert "bearish engulfing" in candle_patterns([bar(t, 9.5, 10.1, 9.4, 10), bar(t, 10.1, 10.2, 9.2, 9.3)])
    assert "hammer" in candle_patterns([bar(t, 10, 10, 9, 9.5), bar(t, 10, 10.02, 9.0, 10.02)])
    assert "inside-bar breakout up" in candle_patterns([bar(t, 10, 11, 9, 10), bar(t, 10, 10.5, 9.5, 10.2),
                                                        bar(t, 10.2, 11.5, 10.1, 11.3)])


# ---------------------------------------------------------------- setup scoring
def trend_bars(n=40, start=100.0, step=0.15):
    t0 = dt.datetime(2026, 11, 30, 9, 15, tzinfo=IST)
    out, p = [], start
    for i in range(n):
        o, p = p, p + step * (1 if i % 4 else -0.5)
        out.append(bar(t0 + dt.timedelta(minutes=5 * i), o, max(o, p) + 0.05, min(o, p) - 0.05, p))
    return out


def test_breakout_up_with_confirmations_gives_call():
    bars = trend_bars()
    or_high = bars[-1]["close"] - 0.05                # last close just crossed the range high
    bars[-2]["close"] = or_high - 0.1
    s = score_setup(bars, or_high, 90, vol_ratio=1.5, macro=0.3, news=0, news_conf=0, min_conf=2)
    assert s.side == "CE" and s.score >= 62


def test_world_markets_veto_and_too_few_confirmations():
    bars = trend_bars()
    or_high = bars[-1]["close"] - 0.05
    bars[-2]["close"] = or_high - 0.1
    assert score_setup(bars, or_high, 90, 1.5, -0.6, 0, 0, 2).side is None              # veto
    assert score_setup(bars, or_high, 90, None, 0.0, 0, 0, 4).side is None              # needs 4
    assert score_setup(bars, or_high, 90, 1.5, 0.0, -0.8, 0.9, 1).side is None          # news veto


def test_no_trigger_no_trade():
    bars = trend_bars()
    assert score_setup(bars, 10_000, 0, 1.5, 0.5, 0, 0, 1).side is None


# ---------------------------------------------------------------- sizing / overnight
def test_lots_for_risk_and_cash_caps():
    # cash cap binds when the stop is tiny relative to premium
    assert lots_for(500_000, 200, 65, {**CFG, "stop_loss_pct": 1}) == 7   # 20% of 5L / 13000 = 7
    # premium 200, lot 65: risk/lot = 200*25%*65 = 3250 -> 5000/3250 = 1 lot
    assert lots_for(500_000, 200, 65, CFG) == 1
    assert lots_for(50_000, 200, 65, CFG) == 0          # can't afford the risk -> no trade
    assert lots_for(10_000_000, 200, 65, CFG) == 30     # risk allows 30, cash 153 -> smaller wins


def test_overnight_rule_is_strict():
    ok, why = should_hold_overnight(30, 5, 0.7, 0.8, 0.4, "CE", CFG)
    assert ok and why.startswith("HOLD")
    assert not should_hold_overnight(10, 5, 0.7, 0.8, 0.4, "CE", CFG)[0]       # not enough profit
    assert not should_hold_overnight(30, 1, 0.7, 0.8, 0.4, "CE", CFG)[0]       # expiring
    assert not should_hold_overnight(30, 5, 0.7, 0.3, 0.4, "CE", CFG)[0]       # weak news confidence
    assert not should_hold_overnight(30, 5, 0.7, 0.8, 0.4, "PE", CFG)[0]       # news against a put
    assert not should_hold_overnight(30, 5, 0.7, 0.8, 0.4, "CE", {**CFG, "allow_overnight": False})[0]


# ---------------------------------------------------------------- contracts
MASTER = [
    {"token": str(i), "symbol": f"NIFTY{e}{k}{kind}", "name": "NIFTY", "expiry": e,
     "strike": f"{k * 100}.000000", "lotsize": "65", "instrumenttype": "OPTIDX", "exch_seg": "NFO"}
    for i, (e, k, kind) in enumerate((e, k, kind) for e in ("01DEC2026", "08DEC2026")
                                      for k in (25900, 25950, 26000, 26050, 26100, 26150, 26200)
                                      for kind in ("CE", "PE"))
]


def test_choose_contract_skips_expiry_day_and_picks_itm():
    today = dt.date(2026, 12, 1)                          # expiry day itself
    c = choose_contract(MASTER, "NIFTY", 26040, "CE", today, min_days=1, strike_offset=-1)
    assert c.expiry == dt.date(2026, 12, 8) and c.strike == 26000 and c.lot == 65     # 1 ITM call
    p = choose_contract(MASTER, "NIFTY", 26040, "PE", today, min_days=1, strike_offset=-1)
    assert p.strike == 26100                                                           # 1 ITM put


def test_historical_weekly_and_monthly_expiry():
    weekly = {"weekly": True, "weekday": 1}
    assert historical_expiry(dt.date(2026, 11, 30), weekly, 1) == dt.date(2026, 12, 1)
    assert historical_expiry(dt.date(2026, 12, 1), weekly, 1) == dt.date(2026, 12, 8)   # not same day
    monthly = {"weekly": False, "weekday": 1}
    assert historical_expiry(dt.date(2026, 12, 2), monthly, 1) == dt.date(2026, 12, 29)


# ---------------------------------------------------------------- the day engine
class FakeExec:
    def __init__(self):
        self.closed = []

    def open(self, c, lots, price, reason):
        return round(price, 2), None

    def close(self, p, price, reason):
        self.closed.append(reason)
        return round(price, 2)


def engine_with_position(entry=100.0):
    prices = {"p": entry}
    ex = FakeExec()
    e = DayEngine(CFG, [], lambda c, s, t: prices["p"], ex, lambda t, m: None)
    c = Contract("NIFTY08DEC2626000CE", "1", dt.date(2026, 12, 8), 26000, "CE", 65)
    e.pos = at.Position(c, 1, entry, entry * 0.75, entry * 1.5, dt.datetime(2026, 11, 30, 10, tzinfo=IST), entry)
    e.trades = 1
    return e, ex, prices


def test_stop_target_and_trailing():
    now = dt.datetime(2026, 11, 30, 11, tzinfo=IST)
    e, ex, px = engine_with_position()
    px["p"] = 74
    e.on_prices(0, 0, 0, now)
    assert ex.closed == ["stop-loss"] and e.pos is None and e.losses == 1

    e, ex, px = engine_with_position()
    px["p"] = 135                                   # +35% -> trail: stop = max(entry, 135*0.8=108)
    e.on_prices(0, 0, 0, now)
    assert e.pos.stop == 108
    px["p"] = 107
    e.on_prices(0, 0, 0, now)
    assert ex.closed == ["trailing stop"] and e.pnl > 0     # locked in a profit

    e, ex, px = engine_with_position()
    px["p"] = 151
    e.on_prices(0, 0, 0, now)
    assert ex.closed == ["target"]


def test_daily_limits_stop_trading():
    now = dt.datetime(2026, 11, 30, 11, tzinfo=IST)
    e, ex, px = engine_with_position()
    e.losses = 1
    px["p"] = 70
    e.on_prices(0, 0, 0, now)
    assert e.halted.startswith("2 losing trades")


def test_end_of_day_squares_off_without_strong_news():
    e, ex, px = engine_with_position()
    px["p"] = 130
    held = e.end_of_day(26100, dt.datetime(2026, 11, 30, 15, 15, tzinfo=IST))
    assert not held and ex.closed == ["end-of-day square-off"]


def test_broker_side_stop_is_booked_without_selling_again():
    e, ex, px = engine_with_position()
    e.record_exit(74.0, "stop-loss executed at broker", dt.datetime(2026, 11, 30, 11, tzinfo=IST))
    assert ex.closed == [] and e.pos is None and e.pnl == pytest.approx((74 - 100) * 65)
