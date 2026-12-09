"""Pure-Python technical indicators (no LLM, no tokens)."""
from __future__ import annotations

import math


def ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def sma(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0)) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def atr(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    trs = [
        max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        for i in range(1, len(closes))
    ]
    a = sum(trs[:period]) / period
    for tr in trs[period:]:
        a = (a * (period - 1) + tr) / period
    return a


def macd(closes: list[float]) -> tuple[float, float] | None:
    if len(closes) < 35:
        return None
    line = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    signal = ema(line, 9)
    return line[-1], signal[-1]


def historical_volatility(closes: list[float], period: int = 20) -> float | None:
    """Annualised close-to-close volatility (e.g. 0.25 = 25%)."""
    if len(closes) <= period:
        return None
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - period, len(closes))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252)


def adx(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float | None:
    """Wilder's ADX: trend STRENGTH (not direction). Below ~20 = choppy, above ~25 = trending."""
    n = len(closes)
    if n < 2 * period + 1:
        return None
    trs, pdm, mdm = [], [], []
    for i in range(1, n):
        up, down = highs[i] - highs[i - 1], lows[i - 1] - lows[i]
        pdm.append(up if up > down and up > 0 else 0.0)
        mdm.append(down if down > up and down > 0 else 0.0)
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    tr_s, p_s, m_s = sum(trs[:period]), sum(pdm[:period]), sum(mdm[:period])
    dxs = []
    for i in range(period, len(trs) + 1):
        if i > period:
            tr_s = tr_s - tr_s / period + trs[i - 1]
            p_s = p_s - p_s / period + pdm[i - 1]
            m_s = m_s - m_s / period + mdm[i - 1]
        if tr_s <= 0:
            dxs.append(0.0)
            continue
        pdi, mdi = 100 * p_s / tr_s, 100 * m_s / tr_s
        dxs.append(100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0)
    a = sum(dxs[:period]) / period
    for d in dxs[period:]:
        a = (a * (period - 1) + d) / period
    return a


def vwap(bars: list[dict], vols: list[float]) -> float | None:
    """Volume-weighted average of the typical price (h+l+c)/3 over the given bars (one session)."""
    num = sum((b["high"] + b["low"] + b["close"]) / 3 * v for b, v in zip(bars, vols) if v)
    den = sum(v for v in vols if v)
    return num / den if den else None
