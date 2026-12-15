"""Auto-pick: account balance, stock option rules, stock volatility, mover score."""
import datetime as dt
import math

import pytest

from kavach import autotrader as at
from kavach import universe as uv

ET = at.ET


def test_us_stocks_route_to_us_with_weekly_friday_expiries():
    assert at.market_for("NVDA") == "US" and at.market_for("RELIANCE") == "IN"
    assert at.yahoo_symbol("NVDA") == "NVDA" and at.yahoo_symbol("RELIANCE") == "RELIANCE.NS"
    assert at.volume_symbol("NIFTY") == "NIFTYBEES.NS" and at.volume_symbol("TSLA") == "TSLA"
    r = at.contract_rules([], "NVDA")
    wed = dt.date(2026, 12, 2)
    assert at.historical_expiry(wed, r, 1) == dt.date(2026, 12, 4)          # that Friday
    c = at.synthetic_contract(r, "NVDA", 151.3, "CE", wed, 1, 0)
    assert c.strike == 152.5 and c.symbol == "NVDA261204C00152500" and c.lot == 100
    assert at.us_strike_step(50) == 1.0 and at.us_strike_step(800) == 5.0


def test_stock_iv_uses_its_own_volatility_never_below_vix():
    calm = [100 * (1.0005 ** i) for i in range(30)]
    assert at.hv_iv(calm, 18.0) == 18.0                                       # floor: the VIX
    wild = [100 * (1.04 if i % 2 else 0.96) for i in range(30)]
    assert at.hv_iv(wild, 18.0) > 60                                          # a jumpy stock is priced as one
    assert at.hv_iv([100, 101], 18.0) == 18.0                                 # too little data -> floor


def bars_for(days, moves, vol_today=1000):
    """5-min bars for several days; the last day can gap/move more."""
    out, vols, px = [], {}, 100.0
    for i, d in enumerate(days):
        last = i == len(days) - 1
        px += moves.get("gap", 0) if last else 0
        for k in range(20):
            t = dt.datetime.combine(d, dt.time(9, 30), tzinfo=ET) + dt.timedelta(minutes=5 * k)
            w = moves.get("width", 0.5) if last else 0.5
            out.append({"time": t, "open": px, "high": px + w, "low": px - w, "close": px})
            vols[t] = vol_today if last else 1000
    return out, vols


def test_in_play_score_ranks_a_gapping_high_volume_mover_first():
    days = [dt.date(2026, 11, 20) + dt.timedelta(days=i) for i in range(8)]
    quiet = uv.in_play_score(*bars_for(days, {}), days[-1], 30)
    mover = uv.in_play_score(*bars_for(days, {"gap": 2.0, "width": 1.0}, vol_today=3000), days[-1], 30)
    assert mover["score"] > quiet["score"]
    assert mover["gap_adr"] == pytest.approx(2.0) and mover["rvol"] == pytest.approx(3.0)
    assert uv.in_play_score(*bars_for(days[:3], {}), days[2], 30) is None    # not enough history


def test_account_capital_paper_compounds_and_respects_max(monkeypatch):
    from kavach import journal
    rows = [{"mode": "paper", "kind": "option_intraday", "status": "closed", "qty": 65,
             "plan": {"entry": 100, "exit_price": 120, "contract": {"market": "IN"}}},
            {"mode": "paper", "kind": "option_intraday", "status": "closed", "qty": 100,
             "plan": {"entry": 2, "exit_price": 1, "contract": {"market": "US"}}},
            {"mode": "paper", "kind": "stock", "status": "closed", "qty": 5, "plan": {"entry": 1, "exit_price": 9}}]
    monkeypatch.setattr(journal, "all_trades", lambda n=50: rows)
    bal, src = uv.account_capital("IN", False, {"capital": 500000})
    assert bal == 500000 + 20 * 65 and src == "paper account"
    assert uv.account_capital("US", False, {"capital": 10000})[0] == 10000 - 100
    assert uv.account_capital("IN", False, {"capital": 500000, "max_capital": 200000})[0] == 200000


def test_account_capital_falls_back_to_config_if_broker_fails(monkeypatch):
    import sys
    import types
    fake = types.ModuleType("kavach.angelone")

    class Boom:
        def __init__(self):
            raise RuntimeError("login frozen")
    fake.AngelOneBroker = Boom
    monkeypatch.setitem(sys.modules, "kavach.angelone", fake)
    bal, src = uv.account_capital("IN", True, {"capital": 300000})
    assert bal == 300000 and "unavailable" in src


def test_one_lot_risk_flags_what_the_balance_cannot_afford():
    now = dt.datetime(2026, 12, 2, 10, 5, tzinfo=ET)
    cfg = uv.research_cfg("TSLA")
    risk, sym = uv.one_lot_risk("TSLA", 400.0, 55.0, cfg, [], now)
    assert sym.startswith("TSLA261204C") and risk > 100          # > 1% of a $10,000 account
    assert math.isfinite(risk)


def test_qualified_stock_gets_the_stock_profile(monkeypatch, tmp_path):
    from kavach import autopilot, config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "universe-US.json").write_text(
        '{"ts": 0, "symbols": {"NVDA": {"qualified": true}, "AMD": {"qualified": false}}}', encoding="utf-8")
    assert uv.qualified("US") == ["NVDA"]
    nv, amd = autopilot.autopilot_cfg("NVDA"), autopilot.autopilot_cfg("AMD")
    assert not nv.get("no_edge") and nv["max_open_positions"] == 1 and nv["triggers"] == ["orb", "swing"] and nv["min_adx"] == 20
    assert amd["no_edge"]                                             # untested -> paper only


def test_group_members_follow_the_auto_pick(monkeypatch):
    from kavach import autopilot, journal
    monkeypatch.setattr(journal, "state_get",
                        lambda k, d=None: ["TSLA", "QQQ"] if k.startswith("autopilot_group:US:") else d)
    assert autopilot.group_members("US") == ["TSLA", "QQQ"]


def test_rank_follows_the_markets_tested_mode(monkeypatch, tmp_path):
    from kavach import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "universe-US.json").write_text('{"ts": 0, "rank_mode": "calmest", "symbols": {}}', encoding="utf-8")
    monkeypatch.setattr(uv, "auto_settings", lambda: {"universe": "tested", "max_underlyings": 2})
    assert uv.rank_mode("US") == "calmest" and uv.rank_mode("IN") == "movers"   # no file -> movers


def test_rank_ignores_edge_only_test_when_picking_from_all_names(monkeypatch, tmp_path):
    # 15 Dec 2026: the test on 10 edge names said 'calmest', live ranked all 65 names calm-first
    from kavach import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "universe-US.json").write_text('{"ts": 0, "rank_mode": "calmest", "symbols": {}}', encoding="utf-8")
    monkeypatch.setattr(uv, "auto_settings", lambda: {"universe": "all", "max_underlyings": 2})
    assert uv.rank_mode("US") == "movers"


def test_calmest_needs_to_win_both_halves():
    assert uv.best_rank_mode((5.0, 14.0), (20.0, 8.7)) == "movers"     # one lucky half is not enough
    assert uv.best_rank_mode((5.0, 4.0), (6.0, 4.5)) == "calmest"
    assert uv.best_rank_mode((5.0, 4.0), (5.0, 9.0)) == "movers"       # a tie keeps the movers


def test_candidates_cover_every_fo_stock_and_us_canada_names():
    master = [{"exch_seg": "NFO", "instrumenttype": "OPTSTK", "name": n} for n in ("SBIN", "TCS", "SBIN")]
    master += [{"exch_seg": "NFO", "instrumenttype": "OPTIDX", "name": "NIFTY"},
               {"exch_seg": "NSE", "instrumenttype": "", "name": "XYZ"}]
    assert uv.candidates("IN", master) == ["NIFTY", "BANKNIFTY", "FINNIFTY", "SBIN", "TCS"]
    us = uv.candidates("US")
    assert {"SPY", "QQQ", "NVDA", "TSLA", "SHOP", "RY"} <= set(us) and at.market_for("SHOP") == "US"


def test_all_universe_trades_untested_names_on_paper_only(monkeypatch, tmp_path):
    from kavach import autopilot, config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "universe-US.json").write_text(
        '{"ts": 0, "symbols": {"NVDA": {"qualified": true}, "TSLA": {"qualified": false},'
        ' "XX": {"qualified": false, "error": "no data"}}}', encoding="utf-8")
    monkeypatch.setattr(uv, "auto_settings", lambda: {"max_underlyings": 2, "universe": "all"})
    assert uv.tradable("US") == ["NVDA", "TSLA"]                     # no-data names are skipped
    monkeypatch.setattr(uv, "auto_settings", lambda: {"max_underlyings": 2, "universe": "tested"})
    assert uv.tradable("US") == ["NVDA"]
    t = autopilot.autopilot_cfg("TSLA")
    assert t["no_edge"] and t["triggers"] == ["orb", "swing"] and "PAPER only" in t["verdict"]


def test_help_flag_never_runs_a_command(monkeypatch, capsys):
    from kavach import __main__ as m
    monkeypatch.setattr(m, "settings", lambda: (_ for _ in ()).throw(AssertionError("ran a command")))
    m.main(["autotrade", "--help"])
    assert "AUTOPILOT" in capsys.readouterr().out


def test_lab_day_character_and_summary():
    from kavach import lab
    t0 = dt.datetime(2026, 12, 1, 9, 30, tzinfo=ET)
    mk = lambda o, c, i: {"time": t0 + dt.timedelta(minutes=5 * i), "open": o, "high": max(o, c) + .1,
                          "low": min(o, c) - .1, "close": c}
    prev = [[mk(100, 100.5, i), mk(100.5, 100, i + 1)] for i in range(5)]     # ADR 0.7
    trend = [mk(100 + .1 * i, 100 + .1 * (i + 1), i) for i in range(10)]
    chop = [mk(100, 100.3, i) if i % 2 else mk(100.3, 100, i) for i in range(10)]
    assert lab.day_character(trend, prev)["type"] == "trend"
    assert lab.day_character(chop, prev)["type"] == "choppy"
    assert lab.side_of("NIFTY08DEC2626000PE") == "PE" and lab.side_of("BAJFINANCE30DEC261000CE") == "CE"
    assert lab.side_of("NVDA261204C00152500") == "CE" and lab.side_of("NVDA261204P00152500") == "PE"
    rows = [{"und": "A", "trades": 1, "R": 2.0, "trade_list": [{"side": "CE", "R": 2.0}], "character": {"type": "trend"}},
            {"und": "B", "trades": 1, "R": -1.0, "trade_list": [{"side": "PE", "R": -1.0}], "character": {"type": "choppy"}}]
    s = lab.summarise(rows, ["B"])
    assert s["picks_R"] == -1.0 and s["calls"] == {"trades": 1, "R": 2.0} and s["by_day_type"]["trend"]["R"] == 2.0


def test_time_stop_exits_a_trade_that_goes_nowhere():
    cfg = {**at.defaults_for("NIFTY"), "stale_exit_min": 60, "stale_min_gain_pct": 10}
    eng = at.DayEngine.__new__(at.DayEngine)
    eng.cfg, eng.group, eng.halted, eng.log = cfg, None, None, (lambda *a: None)
    closed = []
    eng.pricer = lambda c, s, now: 100.0 + (s - 26000) * 0.5
    eng._exit = lambda p, px, reason, now: closed.append(reason)
    t = dt.datetime(2026, 12, 1, 10, 0, tzinfo=at.IST)
    fake_c = type("C", (), {"kind": "CE", "symbol": "NIFTYXCE"})()
    p = at.Position(fake_c, 1, 100.0, 75.0, 150.0, t)
    eng.positions = [p]
    eng.on_prices(26000, 26002, 26001, t + dt.timedelta(minutes=30))
    assert closed == []                                                # too early
    eng.on_prices(26000, 26002, 26001, t + dt.timedelta(minutes=61))
    assert closed == ["time stop (no follow-through)"]
    closed.clear()
    p.stop = 100.0                                                     # stop at break-even: let it run
    eng.on_prices(26010, 26012, 26011, t + dt.timedelta(minutes=90))
    assert closed == []


def test_names_per_market_can_differ(monkeypatch):
    monkeypatch.setattr(uv, "auto_settings", lambda: {"max_underlyings": {"IN": 3, "US": 2}})
    assert uv.max_names("IN") == 3 and uv.max_names("US") == 2
    monkeypatch.setattr(uv, "auto_settings", lambda: {"max_underlyings": 2})
    assert uv.max_names("IN") == 2


def test_fresh_install_reads_the_shipped_seed(tmp_path, monkeypatch):
    """A new PC (empty data/) can pick names straight away from kavach/seed/, and the weekly
    refresh writes to data/, never into the seed that git tracks."""
    from kavach import config, universe as uv
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert uv._read_path("US").parent.name == "seed"
    assert uv.qualified("US") and uv.tradable("US")
    assert uv._cache_path("US").parent == tmp_path
    (tmp_path / "universe-US.json").write_text('{"ts": 0, "symbols": {"SPY": {"qualified": true}}}')
    assert uv._read_path("US").parent == tmp_path and uv.qualified("US") == ["SPY"]


def test_auto_pick_restart_keeps_todays_names(monkeypatch):
    """A restart mid-day must trade the SAME names (their positions and P&L are restored),
    never re-rank and orphan the morning's positions."""
    import datetime as real_dt
    from kavach import journal, universe as uv
    from kavach.autotrader import ET

    class FakeDT(real_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return real_dt.datetime(2026, 12, 8, 11, 40, tzinfo=ET)
    monkeypatch.setattr(uv.dt, "datetime", FakeDT)
    monkeypatch.setattr(journal, "state_get", lambda k, d=None: ["OTEX", "BN"] if k == "autopilot_group:US:2026-12-08" else d)
    monkeypatch.setattr(uv, "account_capital", lambda *a, **k: (10000.0, "paper"))
    monkeypatch.setattr(uv, "scan_universe", lambda *a, **k: {})
    monkeypatch.setattr(uv, "tradable", lambda m: ["OTEX", "BN", "BA"])
    monkeypatch.setattr(uv, "qualified", lambda m: [])
    monkeypatch.setattr(uv, "rank_movers", lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-ranked")))
    got = {}
    monkeypatch.setattr(uv, "_trade_picks", lambda m, picks, fp, now, say: got.update(picks=picks))
    uv.run_auto("US", force_paper=True)
    assert got["picks"] == ["OTEX", "BN"]


def test_picker_skips_thin_volume_and_untradable_options():
    from kavach import universe as uv
    ranked = [{"underlying": "CP", "affordable": True, "rvol": 1.28},      # moving, but options don't trade
              {"underlying": "TECK", "affordable": True, "rvol": 0.49},    # dead volume
              {"underlying": "BIG", "affordable": False, "rvol": 2.0},     # can't afford
              {"underlying": "UBER", "affordable": True, "rvol": 1.33},
              {"underlying": "BAC", "affordable": True, "rvol": 2.06},
              {"underlying": "NFLX", "affordable": True, "rvol": 0.95}]
    thin = {"CP": (False, "put 92.5: spread 149%")}
    logs = []
    picks = uv.choose_picks(ranked, 2, lambda u: thin.get(u, (True, "ok")), log=logs.append)
    assert picks == ["UBER", "BAC"]
    assert any("CP" in m and "too thin" in m for m in logs) and any("TECK" in m and "volume" in m for m in logs)


def test_empty_ranking_waits_for_late_data_instead_of_skipping_the_day():
    from kavach.universe import rank_with_retry
    calls, slept, said = [], [], []
    def rank():
        calls.append(1)
        return [] if len(calls) < 3 else [{"underlying": "SBIN"}]
    out = rank_with_retry(rank, said.append, tries=5, wait_s=60, sleep=slept.append)
    assert out == [{"underlying": "SBIN"}] and len(calls) == 3 and slept == [60, 60]
    assert "data feed" in said[0]
    calls.clear(); slept.clear()
    assert rank_with_retry(lambda: calls.append(1) or [], said.append, tries=3, wait_s=1, sleep=slept.append) == []
    assert len(calls) == 3 and len(slept) == 2           # gives up after the last try, no sleep after it
