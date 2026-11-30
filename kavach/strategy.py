"""Signal scoring + trade-plan builder (stocks and defined-risk options)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import indicators as ind
from . import options_math as om
from .data import Bars, OptionQuote

RISK_FREE = 0.04


@dataclass
class Signal:
    symbol: str
    direction: str            # long | short | none
    score: float              # 0..100 strength
    price: float
    atr: float
    hv20: float | None
    notes: list[str] = field(default_factory=list)


def technical_signal(bars: Bars) -> Signal:
    c, h, l = bars.closes, bars.highs, bars.lows
    price = c[-1]
    a = ind.atr(h, l, c) or price * 0.02
    if len(c) < 60:
        return Signal(bars.symbol, "none", 0, price, a, None, ["not enough history"])
    e20, e50 = ind.ema(c, 20)[-1], ind.ema(c, 50)[-1]
    s200 = ind.sma(c, 200)
    r = ind.rsi(c) or 50
    m = ind.macd(c)
    pts, notes = 0.0, []

    # trend (40 pts)
    if e20 > e50:
        pts += 20; notes.append("EMA20 > EMA50")
    else:
        pts -= 20; notes.append("EMA20 < EMA50")
    if s200:
        if price > s200:
            pts += 20; notes.append("above 200-day")
        else:
            pts -= 20; notes.append("below 200-day")
    # momentum (30 pts)
    if m:
        line, sig = m
        pts += 15 if line > sig else -15
        notes.append(f"MACD {'above' if line > sig else 'below'} signal")
    if 50 < r < 70:
        pts += 15
    elif 30 < r <= 50:
        pts -= 15
    elif r >= 70:
        pts -= 5; notes.append("RSI overbought")
    elif r <= 30:
        pts += 5; notes.append("RSI oversold")
    notes.append(f"RSI {r:.0f}")
    # volume confirmation (10 pts)
    if len(bars.volumes) > 20:
        avg_v = sum(bars.volumes[-21:-1]) / 20
        if avg_v and bars.volumes[-1] > 1.3 * avg_v:
            pts += 10 if c[-1] > c[-2] else -10
            notes.append("volume spike")

    direction = "long" if pts > 0 else "short" if pts < 0 else "none"
    score = min(abs(pts), 80) / 80 * 100
    return Signal(bars.symbol, direction, round(score, 1), price, a, ind.historical_volatility(c), notes)


def apply_news(sig: Signal, sentiment: dict, weight: float) -> Signal:
    s = sentiment.get("score", 0) * sentiment.get("confidence", 0)
    sign = 1 if sig.direction == "long" else -1 if sig.direction == "short" else 0
    # additive: agreeing news adds up to 100*weight points, disagreeing subtracts, neutral = no change
    sig.score = round(max(0, min(100, sig.score + 100 * weight * s * sign)), 1)
    sig.notes.append(f"news {sentiment.get('score', 0):+.2f} ({sentiment.get('source')}): "
                     f"{sentiment.get('summary', '')}")
    for ev in sentiment.get("risk_events", []):
        sig.notes.append(f"RISK EVENT: {ev}")
    return sig


def stock_plan(sig: Signal, atr_mult: float, min_rr: float) -> dict:
    stop_dist = sig.atr * atr_mult
    if sig.direction == "long":
        stop, target, side = sig.price - stop_dist, sig.price + stop_dist * min_rr, "buy"
    else:
        stop, target, side = sig.price + stop_dist, sig.price - stop_dist * min_rr, "sell"
    return {"kind": "stock", "symbol": sig.symbol, "side": side, "entry": round(sig.price, 2),
            "stop": round(stop, 2), "target": round(target, 2)}


def _pick_by_delta(chain: list[OptionQuote], target: float) -> OptionQuote | None:
    c = [q for q in chain if q.delta is not None]
    return min(c, key=lambda q: abs(abs(q.delta) - target)) if c else None


def options_plan(sig: Signal, calls: list[OptionQuote], puts: list[OptionQuote], cfg: dict) -> dict | None:
    """Defined-risk vertical spread. High IV vs realised vol -> sell credit; else buy debit.

    bullish: debit = bull call spread, credit = bull put spread
    bearish: debit = bear put spread,  credit = bear call spread
    """
    if sig.direction not in ("long", "short"):
        return None
    all_ivs = sorted(q.iv for q in calls + puts if q.iv)
    iv_guess = all_ivs[len(all_ivs) // 2] if all_ivs else (sig.hv20 or 0.3)
    style = cfg.get("style", "auto")      # auto | credit_only | debit_only
    credit = {"credit_only": True, "debit_only": False}.get(style, iv_guess > (sig.hv20 or iv_guess) * 1.2)
    bullish = sig.direction == "long"
    chain = (puts if credit else calls) if bullish else (calls if credit else puts)
    chain = [q for q in chain if q.bid > 0 and q.ask > 0 and q.mid >= cfg["min_option_price"]
             and q.spread_pct <= cfg["max_bid_ask_spread_pct"]]
    if not chain:
        return None
    # one expiry closest to the middle of the DTE window
    mid_dte = (cfg["min_dte"] + cfg["max_dte"]) / 2
    today = dt.date.today()
    expiry = min({q.expiry for q in chain}, key=lambda e: abs((e - today).days - mid_dte))
    chain = sorted([q for q in chain if q.expiry == expiry], key=lambda q: q.strike)
    dte = (expiry - today).days
    T = dte / 365

    ivs = [q.iv for q in chain if q.iv]
    iv = sorted(ivs)[len(ivs) // 2] if ivs else iv_guess
    hv = sig.hv20 or iv
    sell_premium = credit
    kind = chain[0].kind
    strikes = [q.strike for q in chain]
    w = cfg["spread_width_strikes"]

    def neighbour(q: OptionQuote, step: int) -> OptionQuote | None:
        i = strikes.index(q.strike) + step
        return chain[i] if 0 <= i < len(chain) else None

    if sell_premium:
        short = _pick_by_delta(chain, cfg["short_delta"])
        if not short:
            return None
        # credit: bull put -> long leg lower strike; bear call -> long leg higher strike
        long_ = neighbour(short, -w if bullish else +w)
        if not long_:
            return None
        lp, sp = long_.ask, short.bid  # conservative: pay ask, receive bid
    else:
        long_ = _pick_by_delta(chain, cfg["long_delta"])
        if not long_:
            return None
        short = neighbour(long_, +w if bullish else -w)
        if not short:
            return None
        lp, sp = long_.ask, short.bid

    mult = long_.multiplier
    r_free = cfg.get("risk_free_rate", RISK_FREE)
    risk = om.vertical_spread(sig.price, T, r_free, iv, kind, long_.strike, lp, short.strike, sp, mult)
    if risk.max_loss <= 0 or risk.max_profit <= 0:
        return None
    mid_net = round(long_.mid - short.mid, 2)
    return {
        "kind": "option_spread", "symbol": sig.symbol, "strategy": risk.name,
        "expiry": expiry.isoformat(), "dte": dte,
        "legs": [{"symbol": long_.symbol, "side": "buy", "strike": long_.strike, "price": long_.ask,
                  "token": long_.token, "exchange": long_.exchange},
                 {"symbol": short.symbol, "side": "sell", "strike": short.strike, "price": short.bid,
                  "token": short.token, "exchange": short.exchange}],
        "multiplier": mult,
        "underlying_stop": round(sig.price - 1.5 * sig.atr if bullish else sig.price + 1.5 * sig.atr, 2),
        "limit_price": mid_net,     # net: + debit / - credit (start at mid)
        "worst_fill_net": risk.net_price,
        "max_loss_per_contract": risk.max_loss, "max_profit_per_contract": risk.max_profit,
        "breakeven": risk.breakeven, "prob_profit": risk.prob_profit, "reward_risk": risk.reward_risk,
        "iv": round(iv, 3), "hv20": round(hv, 3),
        "expected_move": round(om.expected_move(sig.price, iv, dte), 2),
        "exit_rules": f"take profit at {cfg['close_at_profit_pct']}% of max profit; "
                      f"close all at {cfg['close_at_dte']} DTE; close at {cfg.get('close_at_loss_pct', 60)}% of max loss or if the underlying breaks "
                      f"{round(sig.price - 1.5 * sig.atr if bullish else sig.price + 1.5 * sig.atr, 2)}",
    }
