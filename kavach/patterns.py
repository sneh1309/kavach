"""Chart and candlestick pattern recognition on 5-minute candles.

Candles: TA-Lib's 61 candlestick patterns (open source, the industry reference implementation).
Chart patterns (own code, scipy for swing points): bull/bear flag, cup-and-handle (and its inverse),
double top / double bottom. Everything returns plain names so the log can say why.

All functions are pure and work on lists of {"open","high","low","close"} dicts (oldest first).
If TA-Lib is not installed the candle part returns nothing (the old built-in patterns still run).
"""
from __future__ import annotations

from . import indicators as ind

try:
    import numpy as np
    import talib
    _CDL = sorted(talib.get_function_groups()["Pattern Recognition"])
except Exception:                                   # pragma: no cover - optional dependency
    talib = None
    _CDL = []

# Patterns that mark a likely turn UP (bad time to buy a put) / DOWN (bad time to buy a call).
BULL_REVERSAL = {"CDLHAMMER", "CDLINVERTEDHAMMER", "CDLMORNINGSTAR", "CDLMORNINGDOJISTAR", "CDLPIERCING",
                 "CDLDRAGONFLYDOJI", "CDL3WHITESOLDIERS", "CDLTAKURI", "CDLHOMINGPIGEON", "CDLMATCHINGLOW",
                 "CDLLADDERBOTTOM", "CDLUNIQUE3RIVER", "CDLSTICKSANDWICH"}
BEAR_REVERSAL = {"CDLSHOOTINGSTAR", "CDLHANGINGMAN", "CDLEVENINGSTAR", "CDLEVENINGDOJISTAR",
                 "CDLDARKCLOUDCOVER", "CDLGRAVESTONEDOJI", "CDL3BLACKCROWS", "CDLADVANCEBLOCK",
                 "CDLIDENTICAL3CROWS", "CDLUPSIDEGAP2CROWS"}


def _nice(name: str) -> str:
    return name.replace("CDL", "").lower().replace("3", "three ").replace("2", "two ")


def candle_signals(bars: list[dict], lookback: int = 1) -> dict[str, int]:
    """TA-Lib candlestick patterns that fired on the last `lookback` candles: {name: +1 bullish / -1 bearish}."""
    if talib is None or len(bars) < 12:
        return {}
    o = np.array([b["open"] for b in bars], dtype=float)
    h = np.array([b["high"] for b in bars], dtype=float)
    lo = np.array([b["low"] for b in bars], dtype=float)
    c = np.array([b["close"] for b in bars], dtype=float)
    out = {}
    for name in _CDL:
        v = getattr(talib, name)(o, h, lo, c)[-lookback:]
        hit = next((x for x in reversed(v) if x), 0)
        if hit:
            out[name] = 1 if hit > 0 else -1
    return out


def reversal_against(bars: list[dict], side: str, lookback: int = 3) -> str:
    """A reversal candle in the last few bars that argues AGAINST this trade ('' if none).
    side 'PE' (put): a bullish reversal (hammer, morning star...) means the drop may be over."""
    sig = candle_signals(bars, lookback)
    bad = BULL_REVERSAL if side == "PE" else BEAR_REVERSAL
    want = 1 if side == "PE" else -1
    hits = [_nice(n) for n, s in sig.items() if n in bad and s == want]
    return ", ".join(hits)


def candle_confirms(bars: list[dict], side: str) -> list[str]:
    """TA-Lib patterns on the last candle that point the SAME way as the trade."""
    want = 1 if side == "CE" else -1
    return [_nice(n) for n, s in candle_signals(bars, 1).items() if s == want]


def _atr(bars, n=14):
    return ind.atr([b["high"] for b in bars], [b["low"] for b in bars], [b["close"] for b in bars], n)


def flag(bars: list[dict], side: str) -> bool:
    """Bull flag (CE) / bear flag (PE) breaking out on the last candle: a sharp pole (>= 2 ATR within
    <= 6 candles), then 3-10 candles of tight consolidation that gives back <= 50% of the pole, then
    a close beyond the consolidation."""
    a = _atr(bars[:-1])
    if not a or len(bars) < 20:
        return False
    up = side == "CE"
    last = bars[-1]["close"]
    for cons in range(3, 11):
        flag_bars = bars[-1 - cons:-1]
        pole_end = len(bars) - 1 - cons            # index of the first consolidation candle
        hi, lo = max(b["high"] for b in flag_bars), min(b["low"] for b in flag_bars)
        for plen in range(2, 7):
            ps = pole_end - plen
            if ps < 0:
                break
            p0, p1 = bars[ps]["close"], bars[pole_end - 1]["close"]
            pole = (p1 - p0) if up else (p0 - p1)
            if pole < 2 * a:
                continue
            give_back = (p1 - lo) if up else (hi - p1)
            if hi - lo <= 0.6 * pole and give_back <= 0.5 * pole and (last > hi if up else last < lo):
                return True
    return False


def _swings(values: list[float], distance: int = 3, peaks: bool = True) -> list[int]:
    from scipy.signal import find_peaks
    arr = np.array(values if peaks else [-v for v in values], dtype=float)
    idx, _ = find_peaks(arr, distance=distance)
    return [int(i) for i in idx]


def double_top_bottom(bars: list[dict], side: str) -> str:
    """'double bottom' when a put is about to be bought into support that held twice,
    'double top' when a call is about to be bought into resistance that held twice ('' if neither).
    Two swing lows (highs) within 0.3 ATR, at least 5 candles apart, a bounce of >= 1 ATR between,
    and the price now within 0.5 ATR of that level."""
    a = _atr(bars)
    if not a or len(bars) < 25:
        return ""
    w = bars[-60:]
    last = w[-1]["close"]
    if side == "PE":
        lows = [b["low"] for b in w]
        sw = [i for i in _swings(lows, peaks=False) if i < len(w) - 1]
        for i in range(len(sw)):
            for j in range(i + 1, len(sw)):
                x, y = sw[i], sw[j]
                if y - x >= 5 and abs(lows[x] - lows[y]) <= 0.3 * a:
                    bounce = max(b["high"] for b in w[x:y + 1]) - max(lows[x], lows[y])
                    if bounce >= a and abs(last - min(lows[x], lows[y])) <= 0.5 * a:
                        return "double bottom"
    else:
        highs = [b["high"] for b in w]
        sw = [i for i in _swings(highs, peaks=True) if i < len(w) - 1]
        for i in range(len(sw)):
            for j in range(i + 1, len(sw)):
                x, y = sw[i], sw[j]
                if y - x >= 5 and abs(highs[x] - highs[y]) <= 0.3 * a:
                    dip = min(highs[x], highs[y]) - min(b["low"] for b in w[x:y + 1])
                    if dip >= a and abs(last - max(highs[x], highs[y])) <= 0.5 * a:
                        return "double top"
    return ""


def cup_handle(bars: list[dict], side: str) -> bool:
    """Cup-and-handle breakout (CE) / inverse cup-and-handle breakdown (PE) on the last candle:
    a rounded base of 15-50 candles at least 1.5 ATR deep with both rims within 0.5 ATR, a handle
    pullback of <= 1/3 of the depth, and a close through the rim."""
    a = _atr(bars[:-1])
    if not a or len(bars) < 30:
        return False
    up = side == "CE"
    sign = 1 if up else -1
    px = [sign * b["close"] for b in bars]          # mirror for the inverse pattern
    last = px[-1]
    for handle in range(2, 9):
        for cup in range(15, 51):
            s = len(px) - 1 - handle - cup
            if s < 0:
                break
            seg = px[s:s + cup + 1]
            left, right = seg[0], seg[-1]
            bottom = min(seg)
            depth = min(left, right) - bottom
            rim = max(left, right)
            if depth < 1.5 * a or abs(left - right) > 0.5 * a:
                continue
            mid = seg.index(bottom)
            if not (cup * 0.25 <= mid <= cup * 0.75):       # rounded, not a V at either end
                continue
            h = px[-1 - handle:-1]
            if rim - min(h) <= depth / 3 and max(h) <= rim + 0.2 * a and last > rim:
                return True
    return False


def chart_confirms(bars: list[dict], side: str) -> list[str]:
    out = []
    if flag(bars, side):
        out.append("bull flag" if side == "CE" else "bear flag")
    if cup_handle(bars, side):
        out.append("cup-and-handle" if side == "CE" else "inverse cup-and-handle")
    return out


def extension_atr(bars: list[dict], ema_period: int = 21) -> float | None:
    """How far the close already is from its EMA, in ATRs (signed: + above, - below)."""
    a = _atr(bars)
    if not a:
        return None
    e = ind.ema([b["close"] for b in bars], ema_period)[-1]
    return (bars[-1]["close"] - e) / a
