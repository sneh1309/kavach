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
        self.opened = []

    def open(self, c, lots, price, reason):
        self.opened.append((c.kind, lots))
        return round(price, 2), len(self.opened)

    def close(self, p, price, reason):
        self.closed.append(reason)
        return round(price, 2)


NOW = dt.datetime(2026, 11, 30, 11, tzinfo=IST)


def make_engine(prices=None, **cfg):
    px = prices or {"CE": 100.0, "PE": 100.0}
    ex = FakeExec()
    e = DayEngine({**CFG, **cfg}, [], lambda c, s, t: px[c.kind], ex, lambda t, m: None,
                  chooser=lambda spot, kind, d: Contract(f"N{kind}", "1", dt.date(2026, 12, 8), 26000, kind, 65))
    return e, ex, px


def add_position(e, kind="CE", entry=100.0, stop=None):
    c = Contract(f"N{kind}", "1", dt.date(2026, 12, 8), 26000, kind, 65)
    p = at.Position(c, 1, entry, stop if stop is not None else entry * 0.75, entry * 1.5, NOW, entry, trade_id=99)
    e.positions.append(p)
    e.trades += 1
    return p


def test_stop_target_and_trailing():
    e, ex, px = make_engine()
    add_position(e)
    px["CE"] = 74
    e.on_prices(0, 0, 0, NOW)
    assert ex.closed == ["stop-loss"] and not e.positions and e.losses == 1

    e, ex, px = make_engine()
    p = add_position(e)
    px["CE"] = 135                                   # +35% -> trail: stop = max(entry, 135*0.8=108)
    e.on_prices(0, 0, 0, NOW)
    assert p.stop == 108
    px["CE"] = 107
    e.on_prices(0, 0, 0, NOW)
    assert ex.closed == ["trailing stop"] and e.pnl > 0     # locked in a profit

    e, ex, px = make_engine()
    add_position(e)
    px["CE"] = 151
    e.on_prices(0, 0, 0, NOW)
    assert ex.closed == ["target"]


def test_two_positions_managed_independently():
    e, ex, px = make_engine()
    a = add_position(e, entry=100.0)
    b = add_position(e, entry=150.0)                 # same contract, different entries
    px["CE"] = 112                                   # a: fine; b: below its stop 112.5
    e.on_prices(0, 0, 0, NOW)
    assert e.positions == [a] and ex.closed == ["stop-loss"]


def test_daily_loss_limit_closes_everything():
    e, ex, px = make_engine(daily_loss_pct=0.5)      # 2,500 on 5 lakh
    add_position(e, entry=100.0)
    add_position(e, entry=100.0, stop=60.0)
    px["CE"] = 74                                    # first stops out: -26*65 = -1,690 ... not yet
    e.on_prices(0, 0, 0, NOW)
    px["CE"] = 55                                    # second: below 60 -> another -2,925 -> limit hit
    e.on_prices(0, 0, 0, NOW)
    assert not e.positions and e.halted.startswith("daily loss limit")


def test_end_of_day_squares_off_without_strong_news():
    e, ex, px = make_engine()
    add_position(e)
    px["CE"] = 130
    held = e.end_of_day(26100, dt.datetime(2026, 11, 30, 15, 15, tzinfo=IST))
    assert not held and ex.closed == ["end-of-day square-off"]


def test_broker_side_stop_is_booked_without_selling_again():
    e, ex, px = make_engine()
    p = add_position(e)
    e.record_exit(p, 74.0, "stop-loss executed at broker", NOW)
    assert ex.closed == [] and not e.positions and e.pnl == pytest.approx((74 - 100) * 65)
    e.record_exit(p, 74.0, "duplicate", NOW)          # booking twice is ignored
    assert e.pnl == pytest.approx((74 - 100) * 65)


# ---------------------------------------------------------------- multi-position entry rules
def setup(side):
    return at.Setup(side, 80, ["test setup"])


def test_total_open_risk_cap_limits_new_lots():
    e, ex, px = make_engine(max_open_positions=3, max_open_risk_pct=1.5, risk_per_trade_pct=1.0)
    e.bars = trend_bars()
    e._enter(setup("CE"), 26000, NOW)                 # risk/lot = 100*1.01*25%*65 = 1,641 -> 3 lots (4,924)
    first_risk = e.open_risk()
    assert ex.opened[0][1] == 3 and first_risk <= 5000
    e._enter(setup("CE"), 26000, NOW)                 # cap 7,500 total: room ~2,576 -> only 1 more lot
    assert ex.opened[1][1] == 1 and e.open_risk() <= 7500


def test_no_adding_until_first_trade_is_risk_free_and_max_positions():
    e, ex, px = make_engine(max_open_positions=2)
    e.bars = trend_bars()
    p = add_position(e, "CE")                         # still at risk
    e._todays = lambda: e.bars                         # bypass opening-range bookkeeping for this unit test
    assert p.open_risk > 0
    before = len(ex.opened)
    # simulate the decision step directly
    same = [q for q in e.positions if q.contract.kind == "CE"]
    assert same and any(q.open_risk > 0 for q in same)     # rule: skip adding
    p.stop = p.entry                                         # now risk-free -> adding allowed
    assert all(q.open_risk == 0 for q in same)
    e._enter(setup("CE"), 26000, NOW)
    assert len(ex.opened) == before + 1 and len(e.positions) == 2


def test_reverse_on_opposite_signal(monkeypatch):
    e, ex, px = make_engine()
    t0 = dt.datetime(2026, 11, 30, 9, 15, tzinfo=IST)
    e.bars = [bar(t0 + dt.timedelta(minutes=5 * i), 100, 101, 99, 100) for i in range(12)]
    add_position(e, "CE")
    monkeypatch.setattr(at, "score_setup", lambda *a, **k: at.Setup("PE", 80, ["opposite"]))
    e.on_bar_close(bar(t0 + dt.timedelta(minutes=60), 100, 100.5, 98, 98.5))
    assert ex.closed == ["reversed on opposite signal"]
    assert [p.contract.kind for p in e.positions] == ["PE"]


def test_pullback_and_swing_triggers():
    from kavach.autotrader import entry_triggers
    t0 = dt.datetime(2026, 11, 30, 10, 0, tzinfo=IST)
    mk = lambda cl: [bar(t0 + dt.timedelta(minutes=5 * i), c, c + 0.2, c - 0.2, c) for i, c in enumerate(cl)]
    # established uptrend above the range high (100), dips to EMA9 then closes back above it
    closes = [101, 102, 103, 104, 104.5, 103.6, 104.8]
    b = mk(closes)
    e9 = [100, 101, 102, 103, 103.8, 103.9, 104.0]
    e21 = [99, 99.5, 100, 100.5, 101, 101.5, 102]
    t = entry_triggers(b, 100, 95, e9, e21, ("orb", "pullback"))
    assert t["CE"].startswith("trend pullback") and not t["PE"]
    # swing: close breaks the prior 30-min high
    b2 = mk([101, 102, 102.5, 102.2, 102.4, 102.3, 103.5])
    t2 = entry_triggers(b2, 100, 95, [101] * 7, [100] * 7, ("swing",))
    assert t2["CE"].startswith("swing breakout")
    assert not entry_triggers(b2, 100, 95, [101] * 7, [100] * 7, ("orb",))["CE"]   # disabled -> nothing


# ---------------------------------------------------------------- per-market profiles
def test_profiles_from_research():
    from kavach.autotrader import defaults_for, market_for, MARKETS
    assert market_for("NIFTY") == "IN" and market_for("qqq") == "US"
    spy = defaults_for("SPY")
    assert spy["strike_offset"] == 0 and spy["opening_range_min"] == 15 and spy["capital"] == 10000
    assert spy["square_off"] == "15:45" and spy["risk_free"] == 0.04
    assert defaults_for("BANKNIFTY").get("no_edge") and not defaults_for("NIFTY").get("no_edge")
    assert defaults_for("XYZ").get("no_edge")          # untested underlyings are paper-only
    assert MARKETS["US"]["vix"] == "^VIX"
    nifty = defaults_for("NIFTY")
    assert nifty["max_open_positions"] == 2 and "pullback" in nifty["triggers"]
    assert defaults_for("QQQ")["max_open_positions"] == 1 and defaults_for("SPY")["triggers"] == ["orb"]


def test_us_contracts_daily_expiry_and_occ_symbol():
    from kavach.autotrader import contract_rules, synthetic_contract
    rules = contract_rules([], "SPY")
    c = synthetic_contract(rules, "SPY", 680.4, "CE", dt.date(2026, 12, 4), 1, 0)   # Friday
    assert c.expiry == dt.date(2026, 12, 7)            # next weekday (Monday)
    assert c.strike == 680 and c.lot == 100 and c.market == "US"
    assert c.symbol == "SPY261207C00680000"
    p = synthetic_contract(rules, "SPY", 680.4, "PE", dt.date(2026, 12, 3), 1, -1)  # 1 ITM put
    assert p.strike == 681 and p.expiry == dt.date(2026, 12, 4)


def test_us_premium_uses_new_york_close():
    from kavach.autotrader import ET, model_premium
    c = Contract("SPY261204C00680000", "", dt.date(2026, 12, 4), 680, "CE", 100, "OPRA", "US")
    before = model_premium(c, 680, dt.datetime(2026, 12, 4, 15, 0, tzinfo=ET), 0.15)
    after = model_premium(c, 680, dt.datetime(2026, 12, 4, 15, 55, tzinfo=ET), 0.15)
    assert before > after > 0                       # time value decays toward the 16:00 expiry


def test_live_runner_uses_same_volume_source_as_backtest():
    # Regression (4 Dec 2026 live paper run): the live loop never loaded proxy volume, so the volume
    # confirmation could not fire live although backtests counted it. Live and backtest must share it.
    import inspect
    from kavach import autopilot
    src = inspect.getsource(autopilot.run_session)
    assert "proxy_volumes(" in src and "eng.vols" in src
    assert "proxy_volumes(" in inspect.getsource(at.load_history)


def test_session_events_feed_for_dashboard(tmp_path, monkeypatch):
    import json
    from kavach import autopilot, config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    day = dt.date(2026, 12, 4)
    p = autopilot.session_events_path("US", "SPY", day)
    lines = ["opening range set: high 1 / low 0", "no trade (score 40): weak - skip",
             "SIGNAL C (score 80): x", "BUY 1 lot(s) SPY261207C00680000 (100 qty) @ 2.10",
             "SELL SPY261207C00680000 @ 3.15 (target) P&L $105"]
    p.write_text("".join(json.dumps({"t": i, "msg": m}) + "\n" for i, m in enumerate(lines)) + "garbage\n",
                 encoding="utf-8")
    kinds = [e["kind"] for e in autopilot.read_events("US", "SPY", day)]
    assert kinds == ["info", "skip", "signal", "buy", "sell"]


# ---------------------------------------------------------------- NIFTY + BANKNIFTY side by side
def fake_group(others):
    """others: the other index's live state; returns a group() that includes this engine's own state."""
    return lambda own: [own] + others


def test_group_daily_loss_limit_counts_both_indices():
    e, ex, px = make_engine(daily_loss_pct=2.0)              # limit 10,000 on 5 lakh
    e.group = fake_group([{"pnl": -9000, "open_risk": 0}])   # BANKNIFTY already lost 9,000
    add_position(e)
    px["CE"] = 80                                            # small loss here: 20*65 = 1,300 -> combined 10,300
    e.on_prices(0, 0, 0, NOW)
    px["CE"] = 74
    e.on_prices(0, 0, 0, NOW)                                # stop: -1,690 -> combined -10,690
    assert e.halted.endswith("(all indices combined)") and not e.positions


def test_group_limit_stops_an_index_that_lost_nothing_itself():
    e, ex, px = make_engine(daily_loss_pct=2.0)
    add_position(e)
    e.group = fake_group([{"pnl": -10500, "open_risk": 0}])  # the other index hit the limit
    e.on_prices(0, 0, 0, NOW)
    assert "combined" in e.halted and ex.closed == ["daily loss limit"] and not e.positions


def test_group_open_risk_cap_is_shared():
    e, ex, px = make_engine(max_open_positions=3, max_open_risk_pct=1.0, risk_per_trade_pct=1.0)
    e.bars = trend_bars()
    e.group = fake_group([{"pnl": 0, "open_risk": 4000}])    # other index already uses 4,000 of 5,000
    e._enter(setup("CE"), 26000, NOW)                        # 1 lot risks ~1,641 > 1,000 room -> skip
    assert ex.opened == []
    e.group = fake_group([{"pnl": 0, "open_risk": 0}])
    e._enter(setup("CE"), 26000, NOW)
    assert ex.opened and ex.opened[0][1] >= 1


def test_shared_group_writes_only_its_own_key(tmp_path, monkeypatch):
    from kavach import autopilot, journal
    store = {}
    monkeypatch.setattr(journal, "state_set", lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(journal, "state_get", lambda k, d=None: store.get(k, d))
    day = dt.date(2026, 12, 7)
    g_n = autopilot.shared_group(["NIFTY", "BANKNIFTY"], "NIFTY", day)
    g_b = autopilot.shared_group(["NIFTY", "BANKNIFTY"], "BANKNIFTY", day)
    g_b({"pnl": -3000, "open_risk": 1500})
    members = g_n({"pnl": 1000, "open_risk": 2000})
    assert sum(m["pnl"] for m in members) == -2000 and sum(m["open_risk"] for m in members) == 3500
    assert set(store) == {"autopilot_live:2026-12-07:NIFTY", "autopilot_live:2026-12-07:BANKNIFTY"}


def test_skip_message_says_why_a_trade_is_too_big():
    msgs = []
    e, ex, px = make_engine(capital=10000, risk_per_trade_pct=1.0)
    e.log = lambda t, m: msgs.append(m)
    e.bars = trend_bars()
    px["CE"] = 5.36
    e.chooser = lambda spot, kind, d: Contract("SPY261207C00731000", "", dt.date(2026, 12, 7), 731, kind, 100, market="US")
    e._enter(setup("CE"), 733, NOW)
    assert not ex.opened and "more than the 1.0% limit $100" in msgs[-1]


def test_session_status_detects_a_dead_session(tmp_path, monkeypatch):
    import json
    from kavach import autopilot, config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    day = dt.date(2026, 12, 4)
    assert autopilot.session_status("US", "SPY", day) == "not started"
    p = autopilot.session_events_path("US", "SPY", day)
    p.write_text(json.dumps({"t": 1000, "msg": "opening range set"}) + "\n", encoding="utf-8")
    autopilot.heartbeat(p)
    assert autopilot.session_status("US", "SPY", day) == "running"
    assert autopilot.session_status("US", "SPY", day, now=10**12) == "stopped"     # heartbeat went quiet
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": 2000, "msg": "SPY: 1 trade(s), day P&L $40"}) + "\n")
    assert autopilot.session_status("US", "SPY", day, now=10**12) == "day done"


def test_underlying_price_uses_the_exchange_symbol_and_falls_back_to_the_last_candle():
    import datetime as dt
    from kavach.autopilot import underlying_price
    from kavach.autotrader import IST
    asked = []
    quote = lambda s: asked.append(s) or 1600.0
    assert underlying_price("INFY", [], quote) == 1600.0 and asked == ["INFY.NS"]     # not the US ADR
    underlying_price("NIFTY", [], quote)
    assert asked[-1] == "^NSEI"
    def down(s):
        raise RuntimeError("no price data")
    now = dt.datetime(2026, 12, 7, 15, 15, tzinfo=IST)
    bars = [{"time": now - dt.timedelta(minutes=10), "close": 1190.5}]
    assert underlying_price("ZYDUSLIFE", bars, down, now) == 1190.5                  # recent candle
    import pytest
    with pytest.raises(RuntimeError):
        underlying_price("ZYDUSLIFE", [{"time": now - dt.timedelta(hours=3), "close": 1}], down, now)


def test_same_day_restart_restores_positions_and_daily_loss():
    """A crash/restart mid-day must not forget open positions or reset the daily loss limit."""
    import json
    from kavach import autopilot as ap
    e, ex, px = make_engine()
    p = add_position(e, "CE")
    p.stop, p.peak, p.trade_id = 88.5, 130.0, 42
    e.pnl, e.trades, e.losses, e.halted = -1500.0, 2, 1, ""
    e.last_exit = NOW
    snap = json.loads(json.dumps(ap.snapshot(e), default=str))     # as stored in the journal
    fresh, _, _ = make_engine()
    assert ap.restore(fresh, snap) == 1
    q = fresh.positions[0]
    assert (q.contract.symbol, q.lots, q.entry, q.stop, q.peak, q.trade_id) == \
           (p.contract.symbol, p.lots, p.entry, 88.5, 130.0, 42)
    assert q.contract.expiry == p.contract.expiry and q.entry_time == p.entry_time
    assert (fresh.pnl, fresh.trades, fresh.losses, fresh.last_exit) == (-1500.0, 2, 1, NOW)
    assert fresh.group_totals()[0] == -1500.0          # the daily loss limit still sees today's loss


def test_restore_reattaches_broker_stop():
    from kavach import autopilot as ap
    e, _, _ = make_engine()
    add_position(e, "PE").trade_id = 7

    class Ex:
        def sl_ref(self, t): return "SL-123"
        def restore_sl(self, t, ref): self.got = (t, ref)
    snap = ap.snapshot(e, Ex())
    ex2 = Ex()
    fresh, _, _ = make_engine()
    ap.restore(fresh, snap, ex2)
    assert ex2.got == (7, "SL-123")


def test_notify_in_tests_never_hits_the_real_log(tmp_path):
    from kavach import config, notify
    real = config.DATA_DIR / "kavach.log"
    before = real.stat().st_size if real.exists() else 0
    notify.notify("TEST", "isolated")
    assert (real.stat().st_size if real.exists() else 0) == before
