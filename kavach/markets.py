"""Global-market context: how other markets moved last session and how much that has
historically mattered for this market. Zero LLM tokens (free Yahoo Finance data, read-only).

Method (no look-ahead):
  1. Daily closes for the home index + its drivers (last ~1 year).
  2. Each driver's return on day t-1 is correlated with the home index return on day t
     (e.g. Wall Street closes AFTER India, so the US session feeds into India's next open).
  3. Today's signal = correlation-weighted z-score of each driver's latest move -> score -1..+1.
  4. Volatility regime (VIX / India VIX) sets a risk multiplier: calm 1.0 -> panic 0 (no new trades).
"""
from __future__ import annotations

import math

from . import journal
from .config import settings

INDEX_ALIASES = {"NIFTY": "^NSEI", "NIFTY50": "^NSEI", "BANKNIFTY": "^NSEBANK",
                 "FINNIFTY": "NIFTY_FIN_SERVICE.NS", "SENSEX": "^BSESN"}

# home index, volatility index, drivers: (yahoo ticker, label)
PROFILES = {
    "IN": {"index": "^NSEI", "vix": "^INDIAVIX", "vix_levels": (16, 22, 30), "drivers": [
        ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^VIX", "US VIX"), ("INR=X", "USD/INR"),
        ("BZ=F", "Brent crude"), ("^TNX", "US 10Y yield"), ("DX-Y.NYB", "US dollar index"),
        ("^N225", "Nikkei"), ("^HSI", "Hang Seng")]},
    "US": {"index": "^GSPC", "vix": "^VIX", "vix_levels": (20, 28, 35), "drivers": [
        ("^STOXX50E", "Euro Stoxx 50"), ("^N225", "Nikkei"), ("^VIX", "VIX"), ("^TNX", "10Y yield"),
        ("DX-Y.NYB", "US dollar index"), ("CL=F", "WTI crude"), ("GC=F", "Gold"), ("BTC-USD", "Bitcoin")]},
    "CA": {"index": "^GSPTSE", "vix": "^VIX", "vix_levels": (20, 28, 35), "drivers": [
        ("^GSPC", "S&P 500"), ("CL=F", "WTI crude"), ("GC=F", "Gold"), ("CAD=X", "USD/CAD"),
        ("^TNX", "US 10Y yield")]},
}


SESSIONS = {"IN": ("Asia/Kolkata", (9, 15), (15, 30)),
            "US": ("America/New_York", (9, 30), (16, 0)),
            "CA": ("America/Toronto", (9, 30), (16, 0))}


def market_is_open(market: str, now=None) -> bool:
    """Weekday + regular hours in the market's own time zone (exchange holidays not included:
    on a holiday the broker simply rejects/doesn't fill the limit order)."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    tz, (oh, om_), (ch, cm) = SESSIONS.get(market, SESSIONS["US"])
    t = (now or dt.datetime.now(dt.timezone.utc)).astimezone(ZoneInfo(tz))
    return t.weekday() < 5 and (oh, om_) <= (t.hour, t.minute) < (ch, cm)


def is_index(symbol: str) -> bool:
    """An index (NIFTY, ^GSPC...) can't be bought like a share - only its options/futures trade."""
    s = symbol.upper()
    return s in INDEX_ALIASES or s.startswith("^")


def market_of(symbol: str | None) -> str:
    if not symbol:
        return settings().get("default_market", "US")
    s = symbol.upper()
    if s.endswith((".NS", ".BO")) or s in INDEX_ALIASES:
        return "IN"
    if s.endswith((".TO", ".V", ".NE")):
        return "CA"
    return "US"


def yahoo_symbol(symbol: str) -> str:
    return INDEX_ALIASES.get(symbol.upper(), symbol)


def _pearson(x: list[float], y: list[float]) -> float:
    n = len(x)
    if n < 20:
        return 0.0
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return sxy / (sx * sy) if sx and sy else 0.0


def score_from_series(home: list[float], drivers: dict[str, list[float]], window: int = 120) -> dict:
    """Pure function (tested). Inputs are aligned daily RETURNS, oldest first.

    For each driver: corr(driver[t-1], home[t]) over `window`. Only statistically meaningful
    links count (|corr| >= 2/sqrt(n), ~95% confidence). Then
    score = tanh(sum(corr_i * z_i) / sqrt(k)), z_i = latest driver move / its std, k = drivers used
    (sqrt(k) damps double-counting of related drivers such as S&P 500 and Nasdaq).
    """
    out, num, used = [], 0.0, 0
    h = home[-window:]
    min_corr = max(0.1, 2 / math.sqrt(max(len(h), 1)))
    for name, r in drivers.items():
        lagged = r[-window - 1:-1]            # driver t-1 ...
        if len(lagged) != len(h) or len(h) < 20:
            continue
        c = _pearson(lagged, h)               # ... vs home t
        sd = math.sqrt(sum(v * v for v in r[-window:]) / window) or 1e-9
        z = r[-1] / sd                        # latest driver move, in std units
        out.append({"driver": name, "last_move_pct": round(r[-1] * 100, 2), "corr": round(c, 2),
                    "push": round(c * z, 2)})
        if abs(c) >= min_corr:                # ignore chance-level relationships
            num += c * z
            used += 1
    score = math.tanh(num / math.sqrt(used)) if used else 0.0
    out.sort(key=lambda d: -abs(d["push"]))
    return {"score": round(score, 3), "drivers": out}


def risk_multiplier(vix: float | None, levels: tuple[float, float, float]) -> tuple[float, str]:
    if vix is None:
        return 1.0, "unknown volatility"
    calm, stressed, panic = levels
    if vix < calm:
        return 1.0, f"calm (vol index {vix:.1f})"
    if vix < stressed:
        return 0.6, f"elevated volatility ({vix:.1f}) - position size cut to 60%"
    if vix < panic:
        return 0.3, f"stressed market ({vix:.1f}) - position size cut to 30%"
    return 0.0, f"PANIC volatility ({vix:.1f}) - no new trades"


def global_context(market: str) -> dict:
    """Cached 4h. Never raises: on data failure returns a neutral context."""
    key = f"macro:{market}"
    if (hit := journal.cache_get(key, max_age_hours=4)) is not None:
        return hit
    prof = PROFILES.get(market, PROFILES["US"])
    try:
        import yfinance as yf
        tickers = [prof["index"], prof["vix"]] + [t for t, _ in prof["drivers"]]
        df = yf.download(sorted(set(tickers)), period="1y", interval="1d", auto_adjust=True,
                         progress=False)["Close"]
        df = df.dropna(subset=[prof["index"]]).ffill()
        rets = df.pct_change().iloc[1:].fillna(0.0)
        home = rets[prof["index"]].tolist()
        drivers = {label: rets[t].tolist() for t, label in prof["drivers"] if t in rets}
        res = score_from_series(home, drivers)
        vix = float(df[prof["vix"]].dropna().iloc[-1]) if prof["vix"] in df else None
    except Exception as e:
        return {"market": market, "score": 0.0, "risk_multiplier": 1.0, "regime": f"data unavailable: {e}"[:120],
                "drivers": []}
    mult, regime = risk_multiplier(vix, prof["vix_levels"])
    ctx = {"market": market, "score": res["score"], "risk_multiplier": mult, "regime": regime,
           "drivers": res["drivers"][:5]}
    journal.cache_put(key, ctx)
    return ctx


def describe(ctx: dict) -> str:
    lines = [f"Global markets for {ctx['market']}: score {ctx['score']:+.2f}, {ctx['regime']}"]
    for d in ctx.get("drivers", []):
        lines.append(f"   {d['driver']:<16} moved {d['last_move_pct']:+.2f}%  corr {d['corr']:+.2f}"
                     f"  push {d['push']:+.2f}")
    return "\n".join(lines)
