"""Tests for exits, global markets, Angel One parsing, safety layer and India routing."""
import datetime as dt
import random

import pytest

from kavach import journal, safety
from kavach.angelone import option_instruments, parse_expiry, underlying_name
from kavach.engine import apply_macro, confluence_problems
from kavach.exits import exit_reason_option, exit_reason_stock, spread_pnl
from kavach.markets import market_is_open, market_of, risk_multiplier, score_from_series, yahoo_symbol
from kavach.options_math import vertical_spread
from kavach.strategy import Signal

OPT = {"close_at_profit_pct": 50, "close_at_loss_pct": 60, "close_at_dte": 7}


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "DB", tmp_path / "t.db")


def plan(**kw):
    base = {"strategy": "bull call debit spread", "qty": 2, "max_profit_per_contract": 300,
            "max_loss_per_contract": 200, "expiry": (dt.date.today() + dt.timedelta(days=30)).isoformat(),
            "underlying_stop": 95.0,
            "legs": [{"symbol": "L", "side": "buy"}, {"symbol": "S", "side": "sell"}]}
    return {**base, **kw}


# ---------------- exits
def test_exit_profit_target():
    assert "profit" in exit_reason_option(plan(), 300, 100, dt.date.today(), OPT)   # 50% of 600


def test_exit_loss_limit():
    assert "loss" in exit_reason_option(plan(), -240, 100, dt.date.today(), OPT)    # 60% of 400


def test_exit_expiry_week():
    p = plan(expiry=(dt.date.today() + dt.timedelta(days=5)).isoformat())
    assert "expiry" in exit_reason_option(p, 0, 100, dt.date.today(), OPT)


def test_exit_underlying_stop_bull_and_bear():
    assert "broke" in exit_reason_option(plan(), 0, 94, dt.date.today(), OPT)
    bear = plan(strategy="bear put debit spread", underlying_stop=105.0)
    assert "broke" in exit_reason_option(bear, 0, 106, dt.date.today(), OPT)
    assert exit_reason_option(bear, 0, 100, dt.date.today(), OPT) is None


def test_no_exit_when_fine():
    assert exit_reason_option(plan(), 50, 100, dt.date.today(), OPT) is None


def test_stock_exit():
    p = {"side": "buy", "stop": 95, "target": 110}
    assert "stop" in exit_reason_stock(p, 94.9)
    assert "target" in exit_reason_stock(p, 110)
    assert exit_reason_stock(p, 100) is None


def test_spread_pnl_and_close_value():
    pos = {"L": {"qty": 2, "price": 4.0, "pnl": 150}, "S": {"qty": -2, "price": 1.5, "pnl": -50}}
    assert spread_pnl(plan(), pos) == (100, 2.5)
    assert spread_pnl(plan(), {"L": pos["L"]}) == (None, None)


# ---------------- India lot sizes
def test_lot_size_multiplier():
    r = vertical_spread(24000, 20 / 365, 0.065, 0.14, "call", 24000, 200, 24100, 150, multiplier=75)
    assert r.max_loss == pytest.approx(50 * 75) and r.max_profit == pytest.approx(50 * 75)


# ---------------- global markets
def test_correlated_driver_pushes_score():
    rnd = random.Random(7)
    us = [rnd.gauss(0, 0.01) for _ in range(200)]
    # India today follows US yesterday (+noise)
    india = [0.0] + [0.8 * us[i - 1] + rnd.gauss(0, 0.003) for i in range(1, 200)]
    us[-1] = 0.03                                    # big US rally last night
    res = score_from_series(india, {"S&P 500": us})
    assert res["drivers"][0]["corr"] > 0.8 and res["score"] > 0.9
    us[-1] = -0.03
    assert score_from_series(india, {"S&P 500": us})["score"] < -0.9


def test_uncorrelated_driver_ignored():
    rnd = random.Random(1)
    home = [rnd.gauss(0, 0.01) for _ in range(200)]
    noise = [rnd.gauss(0, 0.01) for _ in range(200)]
    assert abs(score_from_series(home, {"noise": noise})["score"]) < 0.5


def test_risk_multiplier_regimes():
    assert risk_multiplier(12, (16, 22, 30))[0] == 1.0
    assert risk_multiplier(18, (16, 22, 30))[0] == 0.6
    assert risk_multiplier(25, (16, 22, 30))[0] == 0.3
    assert risk_multiplier(40, (16, 22, 30))[0] == 0.0


def test_macro_and_confluence():
    s = apply_macro(Signal("X", "long", 70, 100, 2, 0.2), {"score": -0.8, "regime": "calm"}, 0.25)
    assert s.score < 70
    assert confluence_problems("long", None, {"score": -0.5})
    assert confluence_problems("long", {"score": -0.6, "confidence": 0.8}, {"score": 0.2})
    assert not confluence_problems("long", {"score": 0.4, "confidence": 0.8}, {"score": 0.3})


def test_market_routing():
    assert market_of("RELIANCE.NS") == "IN" and market_of("NIFTY") == "IN"
    assert market_of("SHOP.TO") == "CA" and market_of("AAPL") == "US"
    assert yahoo_symbol("BANKNIFTY") == "^NSEBANK"


def test_market_hours():
    utc = dt.timezone.utc
    assert market_is_open("IN", dt.datetime(2026, 11, 26, 5, 0, tzinfo=utc))       # Thu 10:30 IST
    assert not market_is_open("IN", dt.datetime(2026, 11, 28, 5, 0, tzinfo=utc))   # Saturday
    assert market_is_open("US", dt.datetime(2026, 11, 25, 15, 0, tzinfo=utc))      # Wed 10:00 ET
    assert not market_is_open("US", dt.datetime(2026, 11, 25, 22, 0, tzinfo=utc))  # after close


# ---------------- Angel One instrument parsing
def test_angel_instruments():
    today = dt.date(2026, 11, 27)
    master = [
        {"token": "1", "symbol": "NIFTY29DEC2624000CE", "name": "NIFTY", "expiry": "29DEC2026",
         "strike": "2400000.000000", "lotsize": "75", "instrumenttype": "OPTIDX", "exch_seg": "NFO"},
        {"token": "2", "symbol": "NIFTY29DEC2624000PE", "name": "NIFTY", "expiry": "29DEC2026",
         "strike": "2400000.000000", "lotsize": "75", "instrumenttype": "OPTIDX", "exch_seg": "NFO"},
        {"token": "3", "symbol": "NIFTY29DEC2630000CE", "name": "NIFTY", "expiry": "29DEC2026",
         "strike": "3000000.000000", "lotsize": "75", "instrumenttype": "OPTIDX", "exch_seg": "NFO"},
        {"token": "4", "symbol": "NIFTY01DEC2624000CE", "name": "NIFTY", "expiry": "01DEC2026",
         "strike": "2400000.000000", "lotsize": "75", "instrumenttype": "OPTIDX", "exch_seg": "NFO"},
    ]
    rows = option_instruments(master, "NIFTY", 10, 45, 24050, today)
    assert {r["token"] for r in rows} == {"1", "2"}        # far strike + too-near expiry dropped
    assert rows[0]["_strike"] == 24000 and {r["_kind"] for r in rows} == {"call", "put"}
    assert parse_expiry("29DEC2026") == dt.date(2026, 12, 29)
    assert underlying_name("RELIANCE.NS") == "RELIANCE" and underlying_name("BANKNIFTY") == "BANKNIFTY"


# ---------------- safety
def test_circuit_breaker_and_resume():
    for _ in range(3):
        safety.record_result(False, "boom")
    with pytest.raises(safety.TradingHalted):
        safety.check_can_trade()
    safety.resume()
    safety.check_can_trade()


def test_daily_order_cap(monkeypatch):
    monkeypatch.setattr(safety, "_cfg", lambda: {"max_orders_per_day": 2, "min_seconds_between_orders": 0})
    safety.record_order(True)
    safety.record_order(True)
    with pytest.raises(safety.TradingHalted):
        safety.check_can_trade()


def test_login_freeze_until_unlock():
    journal.state_set("login_frozen:angelone", "bad totp")
    with pytest.raises(safety.TradingHalted):
        safety.login_allowed("angelone")
    safety.unlock("angelone")
    safety.login_allowed("angelone")


# ---------------- edge gate
def test_judge_edge():
    from kavach.backtest import judge
    base = {"side": "long", "win_rate": 0.5, "return_pct": 10.0}
    assert judge({**base, "trades": 30, "expectancy_r": 0.25}, 15, 0.0)[0]
    assert not judge({**base, "trades": 30, "expectancy_r": -0.1}, 15, 0.0)[0]
    ok, why = judge({**base, "trades": 5, "expectancy_r": 0.9}, 15, 0.0)
    assert not ok and "not enough history" in why


def test_backtest_short_side_profits_in_downtrend():
    from kavach.backtest import run
    from tests.test_core import _trend_bars
    down = _trend_bars(n=600, drift=-0.002)
    short = run(down, 60, 1.5, 2.0, side="short")
    assert short["side"] == "short" and short["trades"] >= 1 and short["return_pct"] > 0
    assert run(down, 60, 1.5, 2.0, side="long")["return_pct"] < short["return_pct"]   # shorts beat longs in a downtrend


def test_engine_blocks_symbol_without_edge(monkeypatch):
    from kavach import backtest, engine
    from kavach.config import settings
    from tests.test_core import _trend_bars
    monkeypatch.setattr(engine, "get_bars", lambda s: _trend_bars(drift=0.003))
    monkeypatch.setattr(engine, "global_context", lambda m: {"market": "IN", "score": 0.0, "risk_multiplier": 1.0,
                                                              "regime": "calm", "drivers": []})
    monkeypatch.setattr(engine, "news_sentiment", lambda s, n: {"score": 0, "confidence": 0})
    monkeypatch.setattr(engine, "get_news", lambda s: [])
    monkeypatch.setitem(settings()["options"], "enabled", False)
    monkeypatch.setitem(settings()["strategy"], "min_score_to_trade", 20)   # fake chart scores 25
    from kavach.risk import Account
    acct = Account(equity=100_000, cash=100_000)
    monkeypatch.setattr(backtest, "edge_check", lambda s, side, c: {"ok": False, "reason": "no proven edge (x)"})
    r = engine.analyze("TEST.NS", acct)
    assert not r["tradeable"] and "no proven edge (x)" in r["blocked"]
    monkeypatch.setattr(backtest, "edge_check", lambda s, side, c: {"ok": True, "reason": "proven edge (x)"})
    r = engine.analyze("TEST.NS", acct)
    assert r["tradeable"] and r["edge"] == "proven edge (x)"


def test_neutral_news_and_markets_do_not_change_score():
    from kavach.strategy import apply_news
    s = apply_macro(Signal("X", "long", 70, 100, 2, 0.2), {"score": 0.0, "regime": "calm"}, 0.25)
    assert s.score == 70
    assert apply_news(s, {"score": 0.0, "confidence": 0.0, "source": "none"}, 0.2).score == 70
    assert apply_macro(Signal("X", "long", 70, 100, 2, 0.2), {"score": 0.4, "regime": "c"}, 0.25).score == 80
    assert apply_macro(Signal("X", "short", 70, 100, 2, 0.2), {"score": 0.4, "regime": "c"}, 0.25).score == 60


# ---------------- bug fixes: index plans, realistic paper fills
def test_index_symbols_never_get_stock_plans(monkeypatch):
    from kavach import engine
    from kavach.config import settings
    from kavach.markets import is_index
    from kavach.risk import Account
    from tests.test_core import _trend_bars
    assert is_index("NIFTY") and is_index("BANKNIFTY") and is_index("^GSPC")
    assert not is_index("RELIANCE.NS") and not is_index("SPY")
    monkeypatch.setattr(engine, "get_bars", lambda s: _trend_bars(drift=0.003))
    monkeypatch.setattr(engine, "global_context", lambda m: {"market": "IN", "score": 0.0, "risk_multiplier": 1.0,
                                                              "regime": "calm", "drivers": []})
    monkeypatch.setattr(engine, "news_sentiment", lambda s, n: {"score": 0, "confidence": 0})
    monkeypatch.setattr(engine, "get_news", lambda s: [])
    monkeypatch.setitem(settings()["options"], "enabled", False)
    acct = Account(equity=500_000, cash=500_000)
    assert not any(p["kind"] == "stock" for p in engine.analyze("NIFTY", acct)["plans"])
    assert any(p["kind"] == "stock" for p in engine.analyze("HDFCBANK.NS", acct)["plans"])


def test_paper_buy_fills_only_at_or_below_limit():
    from kavach.brokers import paper_try_fill
    p = {"side": "buy", "entry": 100.0}
    assert not paper_try_fill(p, 100.5) and p["filled"] is False      # price above limit: waits
    assert not paper_try_fill(p, None)                                  # no fresh price: waits
    assert paper_try_fill(p, 99.8) and p["fill_price"] == 99.8          # fills at the better price
    assert paper_try_fill(p, 120)                                       # stays filled


def test_paper_order_waits_then_fills_then_expires(monkeypatch):
    import datetime as dt
    from kavach import journal
    from kavach.brokers import PaperBroker
    from kavach.exits import manage
    b = PaperBroker("IN")
    prices = {"X.NS": 101.0}
    monkeypatch.setattr(b, "last_price", lambda s: prices[s])
    plan = {"kind": "stock", "symbol": "X.NS", "side": "buy", "entry": 100.0, "stop": 95.0, "target": 110.0}
    b.place(plan, 10)
    assert plan["filled"] is False
    tid = journal.log_trade("paper", "X.NS", "buy", 10, "stock", plan, "submitted", "paper-1")
    assert "waiting to fill" in manage(b)[0]
    prices["X.NS"] = 99.5
    assert "filled at 99.5" in manage(b)[0]
    assert journal.open_trades()[0][4]["filled"] is True
    # a second order that never fills expires the next day
    plan2 = {**plan, "symbol": "X.NS", "filled": False,
             "placed_date": (dt.date.today() - dt.timedelta(days=1)).isoformat()}
    plan2.pop("fill_price", None)
    journal.log_trade("paper", "X.NS", "buy", 10, "stock", plan2, "submitted", "paper-2")
    prices["X.NS"] = 105.0
    assert any("expired unfilled" in line for line in manage(b))


def test_paper_spread_fills_at_worst_case_price():
    from kavach.brokers import PaperBroker
    plan = {"kind": "option_spread", "symbol": "NIFTY", "limit_price": 1.8, "worst_fill_net": 2.05}
    PaperBroker("IN").place(plan, 1)
    assert plan["filled"] and plan["fill_net"] == 2.05


def test_manage_only_touches_its_own_market(monkeypatch):
    from kavach.brokers import PaperBroker
    from kavach.config import settings
    from kavach.exits import manage
    monkeypatch.setitem(settings(), "broker_by_market", {"IN": "angelone"})   # US = automatic here
    b = PaperBroker("US")
    monkeypatch.setattr(b, "last_price", lambda s: 50.0)
    base = {"kind": "stock", "side": "buy", "entry": 100.0, "stop": 95.0, "target": 110.0, "filled": True}
    journal.log_trade("paper", "RELIANCE.NS", "buy", 1, "stock", {**base, "symbol": "RELIANCE.NS"}, "submitted")
    journal.log_trade("paper", "AAPL", "buy", 1, "stock", {**base, "symbol": "AAPL"}, "submitted")
    out = manage(b, "US")
    assert any("AAPL" in l for l in out) and not any("RELIANCE" in l for l in out)
    assert [t[1] for t in journal.open_trades()] == ["RELIANCE.NS"]   # India trade untouched


def test_dashboard_refuses_without_confirmation_and_serves_page():
    from fastapi.testclient import TestClient
    from kavach.dashboard import app
    c = TestClient(app)
    assert c.get("/").status_code == 200 and "KAVACH LIVE" in c.get("/").text
    r = c.post("/api/trade", json={"symbol": "AAPL", "confirm": "no"})
    assert r.status_code == 400 and "Nothing was placed" in r.json()["detail"]


def test_wealthsimple_market_gets_tickets_while_angel_one_stays_automatic(monkeypatch):
    from kavach import brokers, exits
    from kavach.config import settings
    monkeypatch.setitem(settings(), "mode", "paper")
    monkeypatch.setitem(settings(), "broker_by_market", {"IN": "angelone", "CA": "manual", "US": "webull"})
    brokers._cache.clear()
    assert brokers.is_manual("CA") and brokers.is_manual("US") and not brokers.is_manual("IN")
    wb = brokers.get_broker("AAPL")
    assert isinstance(wb, brokers.ManualBroker) and wb.app == "Webull"                # Webull: tickets
    assert isinstance(brokers.get_broker("SHOP.TO"), brokers.ManualBroker)
    assert not isinstance(brokers.get_broker("RELIANCE.NS"), brokers.ManualBroker)    # paper simulator
    sent = []
    monkeypatch.setattr(exits, "notify", lambda t, b: sent.append(t))
    b = brokers.ManualBroker(10000)
    monkeypatch.setattr(b, "last_price", lambda s: 90.0)                              # below the stop
    plan = {"kind": "stock", "side": "buy", "entry": 100.0, "stop": 95.0, "target": 110.0, "symbol": "SHOP.TO"}
    journal.log_trade("paper", "SHOP.TO", "buy", 5, "stock", plan, "manual", "manual")
    out = exits.manage(b, "CA")
    assert sent == ["EXIT NOW SHOP.TO"] and "exit ticket sent" in out[0]
    assert [t[1] for t in journal.open_trades()] == ["SHOP.TO"]       # you close it in Wealthsimple
    from kavach import __main__ as m
    tid = journal.open_trades()[0][0]
    m.main(["closed", str(tid), "91.5"])
    assert journal.open_trades() == []


def test_cad_ticket_account_is_sized_in_usd_for_us_stocks(monkeypatch):
    from kavach import brokers
    from kavach.config import settings
    monkeypatch.setitem(settings(), "manual_account_currency", "CAD")
    us = brokers.ManualBroker(500, "webull", "US", fx=lambda a, b: 0.72)
    ca = brokers.ManualBroker(500, "webull", "CA", fx=lambda a, b: 0.72)
    assert us.account().equity == 360.0 and ca.account().equity == 500
    def down(a, b):
        raise RuntimeError("offline")
    assert brokers.ManualBroker(500, "webull", "US", fx=down).account().equity == 350.0   # conservative


def test_hidden_run_writes_output_to_a_console_log(tmp_path, monkeypatch):
    """pythonw has no console: output must go to data/console/, never be lost."""
    import sys
    from kavach import __main__ as cli, config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    cli.headless_output(["autotrade", "--auto", "--market", "US"])
    print("hello from a hidden run")
    sys.stdout.flush()
    logs = list((tmp_path / "console").glob("autotrade-auto-market-US-*.log"))
    assert logs and "hello from a hidden run" in logs[0].read_text(encoding="utf-8")
    sys.stdout.close()
