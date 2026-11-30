"""Walk-forward backtest of the chart signal (no LLM, no look-ahead) + the "edge gate".

Long side:  enter at next day's open when score >= threshold and direction long; exit at the
            ATR stop or the reward:risk target, whichever is hit first (stop assumed first if
            both are hit the same day - the pessimistic assumption).
Short side: the mirror image. (Kavach trades bearish signals with put/call spreads, but the
            direction test is the same: did the price fall to the target before the stop?)

The edge gate only allows a symbol + direction whose own history shows positive expectancy
over enough trades. It is recalculated weekly per symbol.
"""
from __future__ import annotations

from .data import Bars
from .risk import expectancy, max_drawdown
from .strategy import technical_signal

LOOKBACK = 300   # bars each signal sees - enough for the 200-day average, keeps it fast


def run(bars: Bars, min_score: float, atr_mult: float, rr: float, risk_pct: float = 1.0,
        start_equity: float = 10_000, side: str = "long") -> dict:
    eq, curve, trades = start_equity, [start_equity], []
    n = len(bars.closes)
    i = 200
    while i < n - 1:
        lo = max(0, i - LOOKBACK + 1)
        window = Bars(bars.symbol, bars.dates[lo:i + 1], bars.opens[lo:i + 1], bars.highs[lo:i + 1],
                      bars.lows[lo:i + 1], bars.closes[lo:i + 1], bars.volumes[lo:i + 1])
        sig = technical_signal(window)
        if sig.direction != side or sig.score < min_score:
            i += 1
            continue
        entry = bars.opens[i + 1]
        dist = sig.atr * atr_mult
        if side == "long":
            stop, target = entry - dist, entry + dist * rr
        else:
            stop, target = entry + dist, entry - dist * rr
        qty = eq * risk_pct / 100 / dist
        j, exit_px = i + 1, None
        while j < n:
            if (side == "long" and bars.lows[j] <= stop) or (side == "short" and bars.highs[j] >= stop):
                exit_px = stop
                break
            if (side == "long" and bars.highs[j] >= target) or (side == "short" and bars.lows[j] <= target):
                exit_px = target
                break
            j += 1
        if exit_px is None:
            exit_px, j = bars.closes[-1], n - 1
        pnl = (exit_px - entry) * qty * (1 if side == "long" else -1)
        eq += pnl
        curve.append(eq)
        trades.append({"entry_date": bars.dates[i + 1], "exit_date": bars.dates[j], "pnl": round(pnl, 2)})
        i = j + 1

    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    wr = len(wins) / len(trades) if trades else 0
    avg_risk = start_equity * risk_pct / 100
    exp = expectancy(wr, sum(wins) / len(wins) if wins else 0, sum(losses) / len(losses) if losses else 0)
    return {
        "symbol": bars.symbol, "side": side, "trades": len(trades), "win_rate": round(wr, 3),
        "expectancy_per_trade": round(exp, 2),
        "expectancy_r": round(exp / avg_risk, 3),        # in units of risk: +0.2 = +20% of risk per trade
        "return_pct": round((eq / start_equity - 1) * 100, 2),
        "max_drawdown_pct": round(max_drawdown(curve) * 100, 2),
        "last_trades": trades[-5:],
    }


def judge(result: dict, min_trades: int, min_expectancy_r: float) -> tuple[bool, str]:
    """Pure decision (tested): is there a proven edge?"""
    t, e, wr = result["trades"], result["expectancy_r"], result["win_rate"]
    summary = (f"{result['side']} backtest: {t} trades, win {wr:.0%}, {e:+.2f}R per trade, "
               f"{result['return_pct']:+.1f}%")
    if t < min_trades:
        return False, f"not enough history to prove an edge ({summary})"
    if e <= min_expectancy_r:
        return False, f"no proven edge ({summary})"
    return True, f"proven edge ({summary})"


def edge_check(symbol: str, side: str, cfg: dict) -> dict:
    """Cached for 7 days per symbol+side. Never raises: data failure -> blocked (fail safe)."""
    from . import journal
    from .data import get_bars
    key = f"edge:{symbol}:{side}"
    if (hit := journal.cache_get(key, max_age_hours=24 * 7)) is not None:
        return hit
    st, rk = cfg["strategy"], cfg["risk"]
    try:
        res = run(get_bars(symbol, days=st.get("backtest_days", 1500)), st["min_score_to_trade"],
                  rk["atr_stop_multiple"], rk["min_reward_risk"], side=side)
        ok, reason = judge(res, st.get("backtest_min_trades", 15), st.get("backtest_min_expectancy_r", 0.0))
    except Exception as e:
        return {"ok": False, "reason": f"backtest unavailable ({str(e)[:80]}) - blocked to be safe"}
    out = {"ok": ok, "reason": reason, "trades": res["trades"], "win_rate": res["win_rate"],
           "expectancy_r": res["expectancy_r"], "return_pct": res["return_pct"],
           "max_drawdown_pct": res["max_drawdown_pct"]}
    journal.cache_put(key, out)
    return out
