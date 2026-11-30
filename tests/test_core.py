import datetime as dt
import math
import random

import pytest

from kavach import indicators as ind
from kavach import options_math as om
from kavach.backtest import run as backtest
from kavach.data import Bars, OptionQuote, parse_occ
from kavach.risk import Account, size_options_trade, size_stock_trade, max_drawdown
from kavach.strategy import Signal, options_plan, technical_signal

RISK = {"risk_per_trade_pct": 1.0, "max_position_pct": 10.0, "max_daily_loss_pct": 3.0,
        "max_open_positions": 5, "max_trades_per_day": 4, "min_reward_risk": 2.0,
        "min_cash_buffer_pct": 20.0}
OPT = {"defined_risk_only": True, "max_premium_risk_pct": 2.0, "min_dte": 21, "max_dte": 60,
       "max_bid_ask_spread_pct": 10.0, "min_option_price": 0.2, "spread_width_strikes": 1,
       "long_delta": 0.55, "short_delta": 0.30, "close_at_profit_pct": 50, "close_at_dte": 7}


# ---------------- options math
def test_black_scholes_known_value():
    # Hull textbook: S=42 K=40 r=10% sigma=20% T=0.5 -> call 4.76, put 0.81
    assert om.bs_price(42, 40, 0.5, 0.10, 0.20, "call") == pytest.approx(4.76, abs=0.01)
    assert om.bs_price(42, 40, 0.5, 0.10, 0.20, "put") == pytest.approx(0.81, abs=0.01)


def test_put_call_parity():
    S, K, T, r, v = 100, 105, 0.3, 0.04, 0.3
    c, p = om.bs_price(S, K, T, r, v, "call"), om.bs_price(S, K, T, r, v, "put")
    assert c - p == pytest.approx(S - K * math.exp(-r * T), abs=1e-9)


def test_implied_vol_roundtrip():
    price = om.bs_price(100, 100, 0.25, 0.04, 0.37, "call")
    assert om.implied_vol(price, 100, 100, 0.25, 0.04, "call") == pytest.approx(0.37, abs=1e-4)


def test_greeks_signs():
    g = om.greeks(100, 100, 0.25, 0.04, 0.3, "put")
    assert -1 < g.delta < 0 and g.gamma > 0 and g.theta_per_day < 0 and g.vega_per_1pct > 0


def test_bull_call_debit_spread():
    r = om.vertical_spread(100, 30 / 365, 0.04, 0.3, "call", 100, 3.0, 105, 1.2)
    assert r.max_loss == pytest.approx(180) and r.max_profit == pytest.approx(320)
    assert r.breakeven == pytest.approx(101.8) and "bull call debit" in r.name


def test_bull_put_credit_spread():
    r = om.vertical_spread(100, 30 / 365, 0.04, 0.3, "put", 90, 0.8, 95, 2.0)
    assert r.max_profit == pytest.approx(120) and r.max_loss == pytest.approx(380)
    assert r.breakeven == pytest.approx(93.8) and "bull put credit" in r.name
    assert 0.5 < r.prob_profit < 1


def test_bear_call_credit_and_bear_put_debit():
    bc = om.vertical_spread(100, 30 / 365, 0.04, 0.3, "call", 110, 0.5, 105, 1.5)
    assert "bear call credit" in bc.name and bc.max_loss == pytest.approx(400) and bc.breakeven == 106
    bp = om.vertical_spread(100, 30 / 365, 0.04, 0.3, "put", 100, 3.0, 95, 1.0)
    assert "bear put debit" in bp.name and bp.max_loss == pytest.approx(200) and bp.breakeven == 98


def test_parse_occ():
    assert parse_occ("AAPL260116C00200000") == ("AAPL", dt.date(2026, 1, 16), "call", 200.0)


# ---------------- risk engine
def test_stock_sizing_caps_risk_at_1pct():
    acct = Account(equity=50_000, cash=50_000)
    d = size_stock_trade(acct, RISK, entry=100, stop=97, target=106)
    assert d.ok and d.stats["max_loss"] <= 500 and d.qty == 50  # 10% position cap = 50 shares


def test_stock_sizing_rejects_bad_rr():
    d = size_stock_trade(Account(equity=50_000, cash=50_000), RISK, 100, 97, 103)
    assert not d.ok and "reward/risk" in d.reasons[0]


def test_kill_switch():
    d = size_stock_trade(Account(equity=10_000, cash=10_000, day_pnl=-350), RISK, 100, 97, 106)
    assert not d.ok and "KILL SWITCH" in d.reasons[0]


def test_cash_buffer():
    d = size_stock_trade(Account(equity=10_000, cash=1_000), RISK, 100, 99, 102)
    assert not d.ok  # 1000 cash - 2000 buffer -> nothing spendable


def test_options_sizing():
    d = size_options_trade(Account(equity=20_000, cash=20_000), RISK, OPT, 180, 320)
    assert d.ok and d.qty == 2 and d.stats["max_loss"] == 360  # budget 400
    assert not size_options_trade(Account(equity=5_000, cash=5_000), RISK, OPT, 180, 320).ok
    assert not size_options_trade(Account(equity=1e6, cash=1e6), RISK, OPT, 100, 50, undefined_risk=True).ok


def test_max_drawdown():
    assert max_drawdown([100, 120, 90, 130]) == pytest.approx(0.25)


# ---------------- indicators / strategy
def _trend_bars(n=300, drift=0.001, seed=1):
    rnd = random.Random(seed)
    c = [100.0]
    for _ in range(n - 1):
        c.append(c[-1] * (1 + drift + rnd.gauss(0, 0.01)))
    return Bars("TEST", [str(i) for i in range(n)], c, [x * 1.01 for x in c], [x * 0.99 for x in c],
                c, [1e6] * n)


def test_rsi_bounds_and_uptrend_signal():
    b = _trend_bars(drift=0.003)
    assert 0 <= ind.rsi(b.closes) <= 100
    assert technical_signal(b).direction == "long"
    assert technical_signal(_trend_bars(drift=-0.003)).direction == "short"


def test_options_plan_picks_defined_risk_spread():
    exp = dt.date.today() + dt.timedelta(days=40)
    def q(k, kind, delta):
        mid = max(0.3, 100 - k) if kind == "call" else max(0.3, k - 100)
        mid = mid + 2.0
        return OptionQuote(f"TEST{exp:%y%m%d}{'C' if kind == 'call' else 'P'}{int(k * 1000):08d}", "TEST",
                           exp, kind, k, mid - 0.05, mid + 0.05, 0.25, delta)
    calls = [q(k, "call", d) for k, d in [(95, .7), (100, .55), (105, .35), (110, .2)]]
    puts = [q(k, "put", d) for k, d in [(90, -.15), (95, -.3), (100, -.45), (105, -.65)]]
    sig = Signal("TEST", "long", 80, 100, 2, 0.30)   # IV 0.25 < HV -> debit spread
    p = options_plan(sig, calls, puts, OPT)
    assert p and "bull call debit" in p["strategy"] and p["max_loss_per_contract"] > 0
    assert [l["side"] for l in p["legs"]] == ["buy", "sell"]


def test_backtest_runs_without_lookahead():
    res = backtest(_trend_bars(n=600, drift=0.002), 60, 1.5, 2.0)
    assert res["trades"] >= 1 and 0 <= res["win_rate"] <= 1


def test_rounded_prices_at_exact_min_rr_are_accepted():
    # entry/stop/target rounded to 2 decimals can make rr 1.9999 - must not be rejected
    from kavach.strategy import Signal, stock_plan
    p = stock_plan(Signal("INFY.NS", "long", 70, 1184.4, 36.61, 0.34), 1.5, 2.0)
    d = size_stock_trade(Account(equity=500_000, cash=500_000), RISK, p["entry"], p["stop"], p["target"])
    assert d.ok and d.qty > 0
