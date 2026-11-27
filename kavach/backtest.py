"""Walk-forward backtest of the stock signal (no LLM, no look-ahead).

Enter at next day's open when score >= threshold and direction long; exit at ATR stop or
reward/risk target, whichever hits first (stop assumed first if both hit the same day).
"""
from __future__ import annotations

from .data import Bars
from .risk import expectancy, max_drawdown
from .strategy import technical_signal


def run(bars: Bars, min_score: float, atr_mult: float, rr: float, risk_pct: float = 1.0,
        start_equity: float = 10_000) -> dict:
    eq, curve, trades = start_equity, [start_equity], []
    i = 200
    n = len(bars.closes)
    while i < n - 1:
        window = Bars(bars.symbol, bars.dates[:i + 1], bars.opens[:i + 1], bars.highs[:i + 1],
                      bars.lows[:i + 1], bars.closes[:i + 1], bars.volumes[:i + 1])
        sig = technical_signal(window)
        if sig.direction != "long" or sig.score < min_score:
            i += 1
            continue
        entry = bars.opens[i + 1]
        stop = entry - sig.atr * atr_mult
        target = entry + sig.atr * atr_mult * rr
        risk_amt = eq * risk_pct / 100
        qty = risk_amt / (entry - stop)
        j, exit_px = i + 1, None
        while j < n:
            if bars.lows[j] <= stop:
                exit_px = stop; break
            if bars.highs[j] >= target:
                exit_px = target; break
            j += 1
        if exit_px is None:
            exit_px, j = bars.closes[-1], n - 1
        pnl = (exit_px - entry) * qty
        eq += pnl
        curve.append(eq)
        trades.append({"entry_date": bars.dates[i + 1], "exit_date": bars.dates[j], "pnl": round(pnl, 2)})
        i = j + 1

    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    wr = len(wins) / len(trades) if trades else 0
    return {
        "symbol": bars.symbol, "trades": len(trades), "win_rate": round(wr, 3),
        "expectancy_per_trade": round(expectancy(wr, sum(wins) / len(wins) if wins else 0,
                                                 sum(losses) / len(losses) if losses else 0), 2),
        "return_pct": round((eq / start_equity - 1) * 100, 2),
        "max_drawdown_pct": round(max_drawdown(curve) * 100, 2),
        "last_trades": trades[-5:],
    }
