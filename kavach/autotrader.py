"""Kavach Autopilot - intraday options trading on ONE underlying, all day, by itself.

    kavach autotrade                 run today's session (paper by default), then stop at close
    kavach autotrade --replay DATE   replay a past day bar by bar (YYYY-MM-DD), full log
    kavach autotrade --backtest      replay every available day (~60) and report the edge

How a day works (times are the underlying's exchange time, e.g. IST for NIFTY):
  09:15-09:45  build the opening range, read world markets + news (bias / veto)
  09:45-14:30  on every 5-minute candle close, score the setup; on a strong one BUY a CALL
               (bullish) or PUT (bearish) - near-ATM, nearest expiry that is not expiring today
  all day      every tick: stop-loss, target, trailing stop (moves to breakeven, then trails)
  15:15        square off everything - unless the overnight-hold rule says hold (strict)
Limits: max trades/day, stop after N losses, daily loss cap, cool-down, one position at a time.

Only option BUYING is used here: the worst case of every trade is the premium paid, and in
live mode a stop-loss order also sits at the broker, so a PC/internet failure stays protected.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from . import indicators as ind
from . import options_math as om

IST = ZoneInfo("Asia/Kolkata")
ET = ZoneInfo("America/New_York")
UNDERLYING_YAHOO = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
                    "SPY": "SPY", "QQQ": "QQQ", "IWM": "IWM"}
VOLUME_PROXY = {"NIFTY": "NIFTYBEES.NS", "BANKNIFTY": "BANKBEES.NS",   # an index has no volume of its own
                "SPY": "SPY", "QQQ": "QQQ", "IWM": "IWM"}

# Per-market session facts. US index ETFs (SPY/QQQ/IWM) have option expiries every weekday.
MARKETS = {
    "IN": {"tz": IST, "open": "09:15", "close": "15:30", "expiry_time": "15:30", "vix": "^INDIAVIX",
           "risk_free": 0.065, "currency": "₹"},
    "US": {"tz": ET, "open": "09:30", "close": "16:00", "expiry_time": "16:00", "vix": "^VIX",
           "risk_free": 0.04, "currency": "$"},
}
US_ETFS = {"SPY", "QQQ", "IWM"}
US_STOCKS = {  # liquid US-listed options (weekly Friday expiries)
    "DIA", "AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD", "AVGO", "NFLX", "JPM", "BAC", "WFC",
    "GS", "XOM", "CVX", "COIN", "PLTR", "MU", "INTC", "UBER", "DIS", "BA", "WMT", "COST", "CRM", "ORCL", "ADBE",
    "PYPL", "MSTR", "SMCI", "ARM", "LLY", "UNH", "V", "MA", "HD", "NKE", "SBUX",
    # Canadian companies also listed in New York (options in USD through IBKR)
    "SHOP", "RY", "TD", "ENB", "CNQ", "CP", "CNI", "BMO", "BNS", "SU",
    "CM", "MFC", "SLF", "TRP", "NTR", "BN", "CVE", "TECK", "WCN", "QSR", "CCJ", "OTEX"}
# Canadian companies whose options trade in New York (USD, weekly, far more liquid than Montreal)
CANADA_DUAL = {"SHOP", "RY", "TD", "ENB", "CNQ", "CP", "CNI", "BMO", "BNS", "SU",
               "CM", "MFC", "SLF", "TRP", "NTR", "BN", "CVE", "TECK", "WCN", "QSR", "CCJ", "OTEX"}
US_UNDERLYINGS = US_ETFS | US_STOCKS
INDEX_LIKE = {"NIFTY", "BANKNIFTY", "FINNIFTY"} | US_ETFS     # priced from the market's VIX


def market_for(underlying: str) -> str:
    return "US" if underlying.upper() in US_UNDERLYINGS else "IN"


def yahoo_symbol(und: str) -> str:
    und = und.upper()
    return UNDERLYING_YAHOO.get(und) or (und if market_for(und) == "US" else f"{und}.NS")


def volume_symbol(und: str) -> str:
    """Indices have no volume of their own: use their ETF. Stocks use their own volume."""
    return VOLUME_PROXY.get(und.upper()) or yahoo_symbol(und)


def us_strike_step(spot: float) -> float:
    """Near-the-money strike spacing of US single-stock options (approximate, for paper/replay)."""
    return 1.0 if spot < 100 else 2.5 if spot < 500 else 5.0

DEFAULTS = {
    "underlying": "NIFTY", "capital": 500000, "risk_per_trade_pct": 1.0, "max_premium_pct": 20.0,
    "max_trades_per_day": 6, "max_losses_per_day": 3, "daily_loss_pct": 2.0, "cooldown_min": 5,
    "max_open_positions": 2, "max_open_risk_pct": 2.0, "reverse_on_opposite": True,
    "triggers": ["orb", "pullback", "swing"],
    "opening_range_min": 30, "entry_start": "09:30", "entry_end": "14:30", "square_off": "15:15",
    "min_confirmations": 2, "strike_offset": -1, "min_days_to_expiry": 1,      # -1 = one strike in the money
    "stop_loss_pct": 25, "target_pct": 50, "trail_trigger_pct": 30, "trail_gap_pct": 20,
    "allow_overnight": True, "overnight_min_profit_pct": 20, "overnight_min_news": 0.5,
    "overnight_min_confidence": 0.6, "overnight_min_dte": 2,
    "slippage_pct": 1.0, "risk_free": 0.065, "require_edge_for_live": True, "min_backtest_trades": 30, "min_backtest_expectancy_r": 0.10,
}


US_DEFAULTS = {"capital": 10000, "risk_free": 0.04, "opening_range_min": 30, "entry_end": "15:00",
               "square_off": "15:45", "min_option_price": 0.30}


# Per-underlying settings from the Dec 2026 research run (~60 real days each, walk-forward checked,
# stressed at 2x/3x slippage). Re-check monthly with `kavach autotrade --walkforward`.
CLASSIC = {"max_open_positions": 1, "triggers": ["orb"], "max_trades_per_day": 3, "max_losses_per_day": 2,
           "cooldown_min": 15}
PROFILES = {
    "NIFTY": {"triggers": ["orb", "pullback"], "max_open_positions": 2,
              "verdict": "edge with multi-trade + pullback re-entries (+12.7% / 56 trades; last third "
                         "+0.42R); robust to 3x slippage"},
    "QQQ": {**CLASSIC, "verdict": "edge with ONE clean breakout trade a day (multi-trade hurt it)"},
    "SPY": {**CLASSIC, "strike_offset": 0, "min_confirmations": 1, "opening_range_min": 15,
            "verdict": "edge only with these SPY settings and one trade at a time (multi-trade lost money)"},
    "BANKNIFTY": {"triggers": ["orb", "swing"], "no_edge": True,
                  "verdict": "promising with multi-trade + swing (+6.4% / 31 trades) but failed an earlier "
                             "walk-forward - PAPER ONLY until more data"},
}


def defaults_for(underlying: str) -> dict:
    und = underlying.upper()
    base = {**DEFAULTS, "underlying": und}
    if market_for(und) == "US":
        base.update(US_DEFAULTS)
    prof = PROFILES.get(und, {"verdict": "untested underlying - run --backtest and --walkforward first",
                              "no_edge": True})
    return {**base, **prof}


def hm(s: str) -> dt.time:
    h, m = s.split(":")
    return dt.time(int(h), int(m))


# =============================================================================== contracts & prices
@dataclass
class Contract:
    symbol: str
    token: str
    expiry: dt.date
    strike: float
    kind: str              # "CE" | "PE"
    lot: int
    exchange: str = "NFO"
    market: str = "IN"


def choose_contract(master: list[dict], underlying: str, spot: float, kind: str, today: dt.date,
                    min_days: int = 1, strike_offset: int = 0) -> Contract | None:
    """Nearest expiry at least `min_days` away (never trade the expiry day itself), ATM strike
    (+offset steps: negative = in the money)."""
    from .angelone import parse_expiry
    rows = []
    for r in master:
        if (r.get("exch_seg") == "NFO" and r.get("name") == underlying
                and r.get("instrumenttype") in ("OPTIDX", "OPTSTK") and r.get("symbol", "").endswith(kind)):
            e = parse_expiry(r.get("expiry", ""))
            if e and (e - today).days >= min_days:
                rows.append((e, float(r["strike"]) / 100, r))
    if not rows:
        return None
    expiry = min(e for e, _, _ in rows)
    chain = sorted([(k, r) for e, k, r in rows if e == expiry], key=lambda x: x[0])
    strikes = [k for k, _ in chain]
    atm = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
    # ITM is a LOWER strike for calls and a HIGHER strike for puts
    i = atm + (strike_offset if kind == "CE" else -strike_offset)
    i = max(0, min(len(chain) - 1, i))
    k, r = chain[i]
    return Contract(r["symbol"], str(r["token"]), expiry, k, kind, int(float(r.get("lotsize") or 1)))


def contract_rules(master: list[dict], underlying: str) -> dict:
    """Read expiry pattern, strike step and lot size from the REAL instrument list.
    US index ETFs: expiries every weekday, $1 strikes, 100 shares per contract."""
    if market_for(underlying) == "US":
        if underlying.upper() in US_STOCKS:     # weekly Friday expiries, strike spacing depends on price
            return {"daily": False, "weekly": True, "weekday": 4, "step": "auto", "lot": 100}
        return {"daily": True, "weekly": False, "weekday": 4, "step": 1.0, "lot": 100}
    import collections
    from .angelone import parse_expiry
    rows = [r for r in master if r.get("exch_seg") == "NFO" and r.get("name") == underlying
            and r.get("instrumenttype") in ("OPTIDX", "OPTSTK")]
    exps = sorted({e for e in (parse_expiry(r.get("expiry", "")) for r in rows) if e})
    near = [e for e in exps if e >= dt.date.today()][:6] or exps[:6]
    gaps = [(b - a).days for a, b in zip(near, near[1:])]
    weekly = bool(gaps) and collections.Counter(gaps).most_common(1)[0][0] == 7
    weekday = collections.Counter(e.weekday() for e in near).most_common(1)[0][0] if near else 1
    first = [float(r["strike"]) / 100 for r in rows if parse_expiry(r.get("expiry", "")) == near[0]] if near else []
    ks = sorted(set(first))
    step = collections.Counter(round(b - a, 2) for a, b in zip(ks, ks[1:])).most_common(1)[0][0] if len(ks) > 1 else 50
    lot = int(float(rows[0].get("lotsize") or 1)) if rows else 1
    return {"weekly": weekly, "weekday": weekday, "step": step, "lot": lot}


def historical_expiry(day: dt.date, rules: dict, min_days: int) -> dt.date:
    d = day + dt.timedelta(days=min_days)
    if rules.get("daily"):
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        return d
    if rules["weekly"]:
        while d.weekday() != rules["weekday"]:
            d += dt.timedelta(days=1)
        return d
    while True:   # monthly: last <weekday> of the month that is >= d
        nxt = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        last = nxt - dt.timedelta(days=1)
        while last.weekday() != rules["weekday"]:
            last -= dt.timedelta(days=1)
        if last >= d:
            return last
        d = nxt


def quote_ok(bid, ask, max_spread_pct: float = 25.0) -> tuple[bool, str]:
    """Is this option really trading right now? Needs a live bid and ask, and a spread no wider than
    `max_spread_pct` of the mid price (wide spreads mean the fill would be far from the modelled price).
    Pure (tested)."""
    try:
        bid, ask = float(bid or 0), float(ask or 0)
    except (TypeError, ValueError):
        return False, "no quote"
    if bid != bid or ask != ask or bid <= 0 or ask <= 0:
        return False, f"no live bid/ask (bid {bid}, ask {ask})"
    if ask < bid:
        return False, f"crossed quote (bid {bid}, ask {ask})"
    spread = (ask - bid) / ((ask + bid) / 2) * 100
    if spread > max_spread_pct:
        return False, f"bid/ask spread {spread:.0f}% is wider than {max_spread_pct:.0f}% (bid {bid}, ask {ask})"
    return True, f"bid {bid} / ask {ask} (spread {spread:.0f}%)"


def snap_to_listed(c: Contract, underlying: str, expiries: list[dt.date], strikes_for) -> Contract:
    """Live US trading: move a rule-built contract onto one the exchange really lists. Expiry = the nearest
    listed one on/after the wanted date (many names only have monthlies); strike = nearest listed strike for
    that expiry (spacing is $1, $2.50, $5...). `strikes_for(expiry) -> list[float]`. Pure (tested).
    Returns the contract unchanged when the chain is unknown (offline), so trading never stops on a data gap."""
    later = sorted(e for e in expiries if e >= c.expiry)
    if not later:
        return c
    exp = later[0]
    ks = [s for s in (strikes_for(exp) or []) if abs(s - c.strike) <= c.strike * 0.05]   # stay near the money
    k = min(ks, key=lambda s: (abs(s - c.strike), s)) if ks else c.strike
    sym = f"{underlying}{exp:%y%m%d}{'C' if c.kind == 'CE' else 'P'}{int(round(k * 1000)):08d}"
    return Contract(sym, c.token, exp, float(k), c.kind, c.lot, c.exchange, c.market)


def synthetic_contract(rules: dict, underlying: str, spot: float, kind: str, day: dt.date,
                       min_days: int = 1, strike_offset: int = 0) -> Contract:
    """For REPLAY of past days only: the contract that existed then (exchange holidays ignored)."""
    step = us_strike_step(spot) if rules["step"] == "auto" else rules["step"]
    k = round(spot / step) * step + (-1 if kind == "CE" else 1) * (-strike_offset) * step
    exp = historical_expiry(day, rules, min_days)
    if market_for(underlying) == "US":     # OCC symbol, e.g. SPY261204C00680000
        sym = f"{underlying}{exp:%y%m%d}{'C' if kind == 'CE' else 'P'}{int(round(k * 1000)):08d}"
        return Contract(sym, "", exp, float(k), kind, rules["lot"], "OPRA", "US")
    return Contract(f"{underlying}{exp:%d%b%y}{int(k)}{kind}".upper(), "", exp, float(k), kind, rules["lot"])


def model_premium(c: Contract, spot: float, now: dt.datetime, iv: float, r: float = 0.065) -> float:
    """Black-Scholes premium (paper trading and replay). Expiry at the market's closing time."""
    m = MARKETS[getattr(c, "market", "IN")]
    exp = dt.datetime.combine(c.expiry, hm(m["expiry_time"]), tzinfo=m["tz"])
    T = max((exp - now).total_seconds(), 60) / (365 * 86400)
    return max(0.05, om.bs_price(spot, c.strike, T, r, max(iv, 0.05), "call" if c.kind == "CE" else "put"))


# =============================================================================== research: patterns
def candle_patterns(bars: list[dict]) -> list[str]:
    """Classic candlestick patterns on the last bars. Pure function (tested)."""
    if len(bars) < 2:
        return []
    a, b = bars[-2], bars[-1]
    out = []
    body_b, rng_b = abs(b["close"] - b["open"]), max(b["high"] - b["low"], 1e-9)
    if a["close"] < a["open"] and b["close"] > b["open"] and b["close"] >= a["open"] and b["open"] <= a["close"]:
        out.append("bullish engulfing")
    if a["close"] > a["open"] and b["close"] < b["open"] and b["close"] <= a["open"] and b["open"] >= a["close"]:
        out.append("bearish engulfing")
    lower = min(b["open"], b["close"]) - b["low"]
    upper = b["high"] - max(b["open"], b["close"])
    if lower >= 2 * body_b and upper <= body_b and body_b / rng_b < 0.4:
        out.append("hammer")
    if upper >= 2 * body_b and lower <= body_b and body_b / rng_b < 0.4:
        out.append("shooting star")
    if len(bars) >= 3:
        m = bars[-3]
        if a["high"] <= m["high"] and a["low"] >= m["low"]:      # bar -2 was an inside bar
            if b["close"] > m["high"]:
                out.append("inside-bar breakout up")
            elif b["close"] < m["low"]:
                out.append("inside-bar breakout down")
    return out


BULL_PATTERNS = {"bullish engulfing", "hammer", "inside-bar breakout up"}
BEAR_PATTERNS = {"bearish engulfing", "shooting star", "inside-bar breakout down"}


# =============================================================================== the decision
@dataclass
class Setup:
    side: str | None             # "CE" | "PE" | None
    score: int
    reasons: list[str]
    trigger: str = ""


def entry_triggers(bars: list[dict], or_high: float, or_low: float, e9: list[float], e21: list[float],
                   enabled=("orb",)) -> dict:
    """Which entry setups fired on the just-closed candle, per side. Pure function (tested).
      orb      - first close beyond the opening range
      pullback - in an established trend (price already beyond the range), price dipped to the
                 9 EMA and closed back through it: a second chance in the same direction
      swing    - in an established trend, close beyond the last 30 minutes' high/low"""
    c, prev = bars[-1]["close"], bars[-2]["close"]
    hi6 = max(b["high"] for b in bars[-7:-1])
    lo6 = min(b["low"] for b in bars[-7:-1])
    out = {"CE": "", "PE": ""}
    if "orb" in enabled:
        if prev <= or_high < c:
            out["CE"] = f"broke opening range high {or_high:.1f}"
        if prev >= or_low > c:
            out["PE"] = f"broke opening range low {or_low:.1f}"
    if "pullback" in enabled:
        if not out["CE"] and c > or_high and e9[-1] > e21[-1] and prev <= e9[-2] and c > e9[-1]:
            out["CE"] = f"trend pullback: closed back above EMA9 {e9[-1]:.1f}"
        if not out["PE"] and c < or_low and e9[-1] < e21[-1] and prev >= e9[-2] and c < e9[-1]:
            out["PE"] = f"trend pullback: closed back below EMA9 {e9[-1]:.1f}"
    if "swing" in enabled:
        if not out["CE"] and c > or_high and prev <= hi6 < c:
            out["CE"] = f"swing breakout above 30-min high {hi6:.1f}"
        if not out["PE"] and c < or_low and prev >= lo6 > c:
            out["PE"] = f"swing breakdown below 30-min low {lo6:.1f}"
    return out


FILTER_KEYS = ("trend_ema", "min_adx", "require_volume", "vwap_filter", "strong_close",
               "max_extension_atr", "reversal_veto", "support_veto")


def entry_filters(bars: list[dict], side: str, vol_ratio: float | None, vwap: float | None,
                  f: dict) -> str:
    """Optional hard gates on top of the trigger + trend (all off unless set in the config).
    Returns "" if the trade passes, otherwise why it was blocked. Pure function (tested).
      trend_ema N     - price must also be on the right side of the slower N-candle EMA
      min_adx X       - ADX(14) must be at least X (skips choppy, directionless tape)
      require_volume X- the breakout candle's volume must be at least X times the recent average
      vwap_filter     - calls only above VWAP, puts only below it
      strong_close    - the breakout candle must close in its outer third with a real body
      max_extension_atr X - too late: price already more than X ATR past its EMA21 (don't buy the bottom
                        for a put / the top for a call)
      reversal_veto   - a reversal candle (TA-Lib: hammer, morning star... for puts; shooting star,
                        evening star... for calls) in the last 3 candles blocks the trade
      support_veto    - a put into a double bottom / a call into a double top blocks the trade"""
    c = bars[-1]["close"]
    up = side == "CE"
    if f.get("trend_ema"):
        slow = ind.ema([b["close"] for b in bars], int(f["trend_ema"]))[-1]
        if (c <= slow) if up else (c >= slow):
            return f"price on the wrong side of EMA{int(f['trend_ema'])} {slow:.1f}"
    if f.get("min_adx"):
        a = ind.adx([b["high"] for b in bars], [b["low"] for b in bars], [b["close"] for b in bars], 14)
        if a is not None and a < f["min_adx"]:
            return f"ADX {a:.1f} < {f['min_adx']} (no trend strength)"
    if f.get("require_volume") and vol_ratio is not None and vol_ratio < f["require_volume"]:
        return f"breakout volume {vol_ratio:.1f}x < {f['require_volume']}x"
    if f.get("vwap_filter") and vwap is not None and ((c <= vwap) if up else (c >= vwap)):
        return f"price on the wrong side of VWAP {vwap:.1f}"
    if f.get("max_extension_atr") or f.get("reversal_veto") or f.get("support_veto"):
        from . import patterns as pt
        recent = bars[-120:]
        if f.get("max_extension_atr"):
            x = pt.extension_atr(recent)
            if x is not None and ((x > f["max_extension_atr"]) if up else (x < -f["max_extension_atr"])):
                return (f"late entry: price already {abs(x):.1f} ATR {'above' if up else 'below'} EMA21 "
                        f"(max {f['max_extension_atr']}) - not chasing")
        if f.get("reversal_veto"):
            r = pt.reversal_against(recent, side)
            if r:
                return f"reversal candle against the trade ({r})"
        if f.get("support_veto"):
            d = pt.double_top_bottom(recent, side)
            if d:
                return f"{d} right here - {'support' if side == 'PE' else 'resistance'} held twice"
    if f.get("strong_close"):
        b = bars[-1]
        rng = max(b["high"] - b["low"], 1e-9)
        pos = (b["close"] - b["low"]) / rng
        if abs(b["close"] - b["open"]) / rng < 0.5 or (pos < 2 / 3 if up else pos > 1 / 3):
            return "weak breakout candle (no strong close)"
    return ""


def score_setup(bars: list[dict], or_high: float, or_low: float, vol_ratio: float | None,
                macro: float, news: float, news_conf: float, min_conf: int, triggers=("orb",),
                filters: dict | None = None, vwap: float | None = None) -> Setup:
    """Deep analysis of the just-closed 5-min candle. A trigger + the trend are required, then at
    least `min_conf` confirmations (momentum, pattern, volume, world markets). Strong news or world
    markets AGAINST the trade veto it. Pure function (tested)."""
    if len(bars) < 22:
        return Setup(None, 0, ["warming up"])
    closes = [b["close"] for b in bars]
    c = closes[-1]
    e9s, e21s = ind.ema(closes, 9), ind.ema(closes, 21)
    e9, e21 = e9s[-1], e21s[-1]
    rsi = ind.rsi(closes, 14) or 50
    pats = candle_patterns(bars)
    trig = entry_triggers(bars, or_high, or_low, e9s, e21s, triggers)
    for side, trend, mom, pset, msign in (
        ("CE", e9 > e21 and c > e21, 55 <= rsi <= 78, BULL_PATTERNS, 1),
        ("PE", e9 < e21 and c < e21, 22 <= rsi <= 45, BEAR_PATTERNS, -1),
    ):
        if not trig[side]:
            continue
        reasons = [trig[side]]
        if not trend:
            return Setup(None, 20, reasons + ["trend (EMA 9/21) does not agree - skip"])
        reasons.append(f"trend EMA9 {e9:.1f} {'>' if side == 'CE' else '<'} EMA21 {e21:.1f}")
        blocked = entry_filters(bars, side, vol_ratio, vwap, filters or {})
        if blocked:
            return Setup(None, 25, reasons + [blocked + " - skip"])
        conf = 0
        if mom:
            conf += 1; reasons.append(f"momentum RSI {rsi:.0f}")
        hits = [p for p in pats if p in pset]
        if (filters or {}).get("rich_patterns"):
            from . import patterns as pt
            recent = bars[-120:]
            hits += [p for p in pt.candle_confirms(recent, side) + pt.chart_confirms(recent, side) if p not in hits]
        if hits:
            conf += 1; reasons.append("pattern: " + ", ".join(hits))
        if vol_ratio is not None and vol_ratio >= 1.2:
            conf += 1; reasons.append(f"volume {vol_ratio:.1f}x average")
        if macro * msign >= 0.2:
            conf += 1; reasons.append(f"world markets agree ({macro:+.2f})")
        if macro * msign <= -0.4:
            return Setup(None, 30, reasons + [f"VETO: world markets strongly against ({macro:+.2f})"])
        if news_conf >= 0.5 and news * msign <= -0.4:
            return Setup(None, 30, reasons + [f"VETO: news strongly against ({news:+.2f})"])
        score = 50 + 12 * conf + (5 if (60 <= rsi <= 70 or 30 <= rsi <= 40) else 0)
        if conf < min_conf:
            return Setup(None, score, reasons + [f"only {conf} confirmation(s), need {min_conf} - skip"])
        return Setup(side, min(score, 100), reasons, trig[side].split(":")[0].split(" ")[0])
    return Setup(None, 0, [])


def lots_for(capital: float, premium: float, lot: int, cfg: dict) -> int:
    """Risk-based sizing: losing the stop (stop_loss_pct of premium) costs <= risk_per_trade_pct,
    and premium outlay <= max_premium_pct of capital."""
    if premium <= 0:
        return 0
    risk_per_lot = premium * cfg["stop_loss_pct"] / 100 * lot
    by_risk = math.floor(capital * cfg["risk_per_trade_pct"] / 100 / risk_per_lot)
    by_cash = math.floor(capital * cfg["max_premium_pct"] / 100 / (premium * lot))
    return max(0, min(by_risk, by_cash))


def should_hold_overnight(profit_pct: float, dte: int, news: float, news_conf: float, macro: float,
                          side: str, cfg: dict) -> tuple[bool, str]:
    """Strict: hold only when it is in profit AND fresh news + world markets both point the same
    way AND it isn't about to expire. Otherwise square off. Pure function (tested)."""
    sign = 1 if side == "CE" else -1
    if not cfg["allow_overnight"]:
        return False, "overnight holding is switched off"
    checks = [
        (profit_pct >= cfg["overnight_min_profit_pct"], f"profit {profit_pct:.0f}% (need {cfg['overnight_min_profit_pct']}%)"),
        (dte >= cfg["overnight_min_dte"], f"{dte} day(s) to expiry (need {cfg['overnight_min_dte']})"),
        (news * sign >= cfg["overnight_min_news"] and news_conf >= cfg["overnight_min_confidence"],
         f"news {news:+.2f} at confidence {news_conf:.1f} (need {cfg['overnight_min_news']} at {cfg['overnight_min_confidence']})"),
        (macro * sign >= 0.2, f"world markets {macro:+.2f} (need +0.20 in our favour)"),
    ]
    failed = [msg for ok, msg in checks if not ok]
    if failed:
        return False, "square off: " + "; ".join(failed)
    return True, "HOLD overnight: " + "; ".join(msg for _, msg in checks) + "; stop moved to entry"


# =============================================================================== the day engine
@dataclass
class Position:
    contract: Contract
    lots: int
    entry: float
    stop: float
    target: float
    entry_time: dt.datetime
    peak: float = 0.0
    trade_id: int | None = None

    @property
    def qty(self) -> int:
        return self.lots * self.contract.lot

    @property
    def open_risk(self) -> float:
        """Money still at risk if the stop hits (0 once the stop is at or above entry)."""
        return max(0.0, (self.entry - self.stop) * self.qty)


@dataclass
class DayEngine:
    """Shared by live, paper and replay. Holds up to `max_open_positions` at once.
    `pricer(contract, spot, now)` -> premium; `executor` has open(contract, lots, price, reason)
    -> (fill, trade_id) and close(position, price, reason) -> fill."""
    cfg: dict
    master: list[dict]
    pricer: object
    executor: object
    log: object
    chooser: object = None        # (spot, kind, day) -> Contract; defaults to the live instrument list
    macro: float = 0.0
    news: float = 0.0
    news_conf: float = 0.0
    bars: list[dict] = field(default_factory=list)
    vols: dict = field(default_factory=dict)
    positions: list[Position] = field(default_factory=list)
    trades: int = 0
    losses: int = 0
    pnl: float = 0.0
    last_exit: dt.datetime | None = None
    halted: str = ""
    results: list[dict] = field(default_factory=list)
    # When several indices trade together: group(own_state) publishes this engine's realised P&L and
    # open risk and returns every member's, so the daily loss limit and open-risk cap cover ALL of them.
    group: object = None

    # ---------------------------------------------------------------- helpers
    def _todays(self):
        today = self.bars[-1]["time"].date()
        return [b for b in self.bars if b["time"].date() == today]

    def _opening_range_today(self):
        n = max(1, self.cfg["opening_range_min"] // 5)
        first = self._todays()[:n]
        return max(b["high"] for b in first), min(b["low"] for b in first)

    def _vol_ratio(self, t):
        v = self.vols.get(t)
        hist = [self.vols[b["time"]] for b in self.bars[-21:-1] if self.vols.get(b["time"])]
        if not v or len(hist) < 10:
            return None
        return v / (sum(hist) / len(hist))

    def _vwap(self):
        if not self.cfg.get("vwap_filter"):
            return None
        today = self._todays()
        return ind.vwap(today, [self.vols.get(b["time"], 0) for b in today])

    def open_risk(self) -> float:
        return sum(p.open_risk for p in self.positions)

    def group_totals(self) -> tuple[float, float]:
        """(realised P&L today, open risk) for this engine, or for the whole group if one is set."""
        if not self.group:
            return self.pnl, self.open_risk()
        members = self.group({"pnl": self.pnl, "open_risk": self.open_risk()})
        return (sum(m.get("pnl", 0) for m in members), sum(m.get("open_risk", 0) for m in members))

    def _loss_limit(self) -> float:
        return -self.cfg["capital"] * self.cfg["daily_loss_pct"] / 100

    # ---------------------------------------------------------------- per candle
    def on_bar_close(self, bar: dict):
        self.bars.append(bar)
        now = bar["time"] + dt.timedelta(minutes=5)
        n_or = max(1, self.cfg["opening_range_min"] // 5)
        n_today = len(self._todays())
        if n_today == n_or:
            hi, lo = self._opening_range_today()
            self.log(now, f"opening range set: high {hi:.1f} / low {lo:.1f}")
        if self.halted or n_today <= n_or:
            return
        if not (hm(self.cfg["entry_start"]) <= now.time() <= hm(self.cfg["entry_end"])):
            return
        if self.last_exit and now - self.last_exit < dt.timedelta(minutes=self.cfg["cooldown_min"]):
            return
        hi, lo = self._opening_range_today()
        s = score_setup(self.bars, hi, lo, self._vol_ratio(bar["time"]), self.macro, self.news,
                        self.news_conf, self.cfg["min_confirmations"], tuple(self.cfg.get("triggers", ("orb",))),
                        {k: self.cfg[k] for k in FILTER_KEYS + ("rich_patterns",) if self.cfg.get(k)}, self._vwap())
        if s.reasons and s.reasons != ["warming up"]:
            self.log(now, f"{'SIGNAL ' + s.side if s.side else 'no trade'} (score {s.score}): " + "; ".join(s.reasons))
        if not s.side:
            return
        # opposite position(s): reverse (close first) or skip - never hold calls and puts together
        opposite = [p for p in self.positions if p.contract.kind != s.side]
        if opposite:
            if not self.cfg.get("reverse_on_opposite", True):
                return self.log(now, "opposite position open - skip")
            for p in opposite:
                self._exit(p, self.pricer(p.contract, bar["close"], now), "reversed on opposite signal", now)
            if self.halted:
                return
        same = [p for p in self.positions if p.contract.kind == s.side]
        if len(self.positions) >= self.cfg["max_open_positions"]:
            return self.log(now, f"already {len(self.positions)} position(s) open - max reached, skip")
        if same and any(p.open_risk > 0 for p in same):
            return self.log(now, "existing trade in this direction is not risk-free yet - skip adding")
        self._enter(s, bar["close"], now)

    def _enter(self, s: Setup, spot: float, now: dt.datetime):
        c = (self.chooser(spot, s.side, now.date()) if self.chooser else
             choose_contract(self.master, self.cfg["underlying"], spot, s.side, now.date(),
                             self.cfg["min_days_to_expiry"], self.cfg["strike_offset"]))
        if not c:
            self.log(now, "no suitable option contract found - skip")
            return
        prem = self.pricer(c, spot, now) * (1 + self.cfg["slippage_pct"] / 100)
        lots = lots_for(self.cfg["capital"], prem, c.lot, self.cfg)
        # total-risk cap across ALL open positions
        room = self.cfg["capital"] * self.cfg["max_open_risk_pct"] / 100 - self.group_totals()[1]
        risk_per_lot = prem * self.cfg["stop_loss_pct"] / 100 * c.lot
        lots = min(lots, math.floor(max(room, 0) / risk_per_lot)) if risk_per_lot > 0 else 0
        if lots < 1:
            cur = MARKETS[getattr(c, "market", "IN")]["currency"]
            per_trade = self.cfg["capital"] * self.cfg["risk_per_trade_pct"] / 100
            if risk_per_lot > per_trade:
                why = (f"1 lot risks {cur}{risk_per_lot:,.0f} (premium {prem:.2f} x {c.lot}, {self.cfg['stop_loss_pct']}% "
                       f"stop), more than the {self.cfg['risk_per_trade_pct']}% limit {cur}{per_trade:,.0f} on "
                       f"{cur}{self.cfg['capital']:,.0f} capital")
            elif prem * c.lot > self.cfg["capital"] * self.cfg["max_premium_pct"] / 100:
                why = f"1 lot costs {cur}{prem * c.lot:,.0f}, over the {self.cfg['max_premium_pct']}% premium limit"
            else:
                why = f"open-risk budget used up ({cur}{max(room, 0):,.0f} left, 1 lot needs {cur}{risk_per_lot:,.0f})"
            self.log(now, f"{c.symbol}: {why} - skip")
            return
        verify = getattr(self.executor, "verify", None)       # live/paper: is this exact contract real and trading?
        if verify:
            ok, why = verify(c)
            if not ok:
                self.log(now, f"{c.symbol}: contract check failed - {why} - skip (nothing bought)")
                return
        fill, tid = self.executor.open(c, lots, prem, "; ".join(s.reasons))
        p = Position(c, lots, fill, round(fill * (1 - self.cfg["stop_loss_pct"] / 100), 2),
                     round(fill * (1 + self.cfg["target_pct"] / 100), 2), now, peak=fill, trade_id=tid)
        self.positions.append(p)
        self.trades += 1
        self.log(now, f"BUY {lots} lot(s) {c.symbol} ({p.qty} qty) @ {fill:.2f} | SL {p.stop:.2f} | "
                      f"target {p.target:.2f} | risk {p.open_risk:,.0f} | open positions {len(self.positions)} | "
                      f"total open risk {self.open_risk():,.0f}")
        if self.trades >= self.cfg["max_trades_per_day"]:
            self.halted = f"max {self.cfg['max_trades_per_day']} trades reached (open trades still managed)"
            self.log(now, "NO MORE ENTRIES today: " + self.halted)

    # ---------------------------------------------------------------- per tick / intrabar
    def on_prices(self, spot_low: float, spot_high: float, spot_now: float, now: dt.datetime):
        """Manage every open position. Replay passes the candle's low/high (the stop is assumed to
        hit first - pessimistic); live passes the same live price three times."""
        if self.group and not self.halted and self.group_totals()[0] <= self._loss_limit():
            self.halted = f"daily loss limit {self.cfg['daily_loss_pct']}% reached (all indices combined)"
            self.log(now, "STOP for the day: " + self.halted)
            for q in list(self.positions):
                self._exit(q, self.pricer(q.contract, spot_now, now), "daily loss limit", now)
            return
        for p in list(self.positions):
            ce = p.contract.kind == "CE"
            worst = self.pricer(p.contract, spot_low if ce else spot_high, now)
            best = self.pricer(p.contract, spot_high if ce else spot_low, now)
            if worst <= p.stop:
                self._exit(p, p.stop, "stop-loss" if p.stop < p.entry else "trailing stop", now)
                continue
            if best >= p.target:
                self._exit(p, p.target, "target", now)
                continue
            stale = self.cfg.get("stale_exit_min")
            if stale and now - p.entry_time >= dt.timedelta(minutes=stale) and p.stop < p.entry:
                cur = self.pricer(p.contract, spot_now, now)
                if (cur - p.entry) / p.entry * 100 < self.cfg.get("stale_min_gain_pct", 10):
                    self._exit(p, cur, "time stop (no follow-through)", now)    # choppy day: get out early
                    continue
            p.peak = max(p.peak, best)
            gain = (p.peak - p.entry) / p.entry * 100
            if gain >= self.cfg["trail_trigger_pct"]:
                new_stop = round(max(p.entry, p.peak * (1 - self.cfg["trail_gap_pct"] / 100)), 2)
                if new_stop > p.stop:          # both rounded, so an unchanged stop isn't re-announced
                    p.stop = new_stop
                    self.log(now, f"{p.contract.symbol}: trailing stop raised to {p.stop:.2f} (peak {p.peak:.2f})")
                    getattr(self.executor, "move_stop", lambda *a: None)(p)

    def _exit(self, p: Position, price: float, reason: str, now: dt.datetime):
        """Sell through the executor, then book it."""
        fill = self.executor.close(p, price * (1 - self.cfg["slippage_pct"] / 100), reason)
        self.record_exit(p, fill, reason, now)

    def record_exit(self, p: Position, fill: float, reason: str, now: dt.datetime):
        """Book an exit that ALREADY happened (e.g. the broker's stop-loss order executed).
        Never sends an order - selling again would leave a naked short."""
        if p not in self.positions:
            return
        pnl = (fill - p.entry) * p.qty
        self.pnl += pnl
        self.losses += pnl < 0
        self.last_exit = now
        self.results.append({"symbol": p.contract.symbol, "entry_time": p.entry_time, "exit_time": now,
                             "entry": p.entry, "exit": fill, "qty": p.qty, "pnl": pnl, "reason": reason,
                             "risk": p.entry * self.cfg["stop_loss_pct"] / 100 * p.qty})
        self.positions.remove(p)
        cur = MARKETS[getattr(p.contract, "market", "IN")]["currency"]
        self.log(now, f"SELL {p.contract.symbol} @ {fill:.2f} ({reason}) P&L {cur}{pnl:,.0f} | "
                      f"day {cur}{self.pnl:,.0f} | open positions {len(self.positions)}")
        if self.halted:
            return
        if self.losses >= self.cfg["max_losses_per_day"]:
            self.halted = f"{self.losses} losing trades - no more entries today"
        elif self.group_totals()[0] <= self._loss_limit():
            self.halted = (f"daily loss limit {self.cfg['daily_loss_pct']}% reached"
                           + (" (all indices combined)" if self.group else ""))
            for q in list(self.positions):       # protect the day: close everything else too
                self._exit(q, self.pricer(q.contract, self.bars[-1]["close"], now), "daily loss limit", now)
        if self.halted:
            self.log(now, "STOP for the day: " + self.halted)

    # ---------------------------------------------------------------- end of day
    def end_of_day(self, spot: float, now: dt.datetime) -> bool:
        """Square off every position, except those that pass the strict overnight rule.
        Returns True if anything is held overnight."""
        held = False
        for p in list(self.positions):
            px = self.pricer(p.contract, spot, now)
            profit = (px - p.entry) / p.entry * 100
            dte = (p.contract.expiry - now.date()).days
            hold, why = should_hold_overnight(profit, dte, self.news, self.news_conf, self.macro,
                                              p.contract.kind, self.cfg)
            self.log(now, f"{p.contract.symbol}: {why}")
            if hold:
                p.stop = max(p.stop, p.entry)
                getattr(self.executor, "move_stop", lambda *a: None)(p)
                held = True
            else:
                self._exit(p, px, "end-of-day square-off", now)
        return held


# =============================================================================== data for replay/backtest
def proxy_volumes(underlying: str, period: str, tz) -> dict:
    """5-min volume of the underlying's ETF proxy (an index has no volume), keyed by candle time.
    Used by backtests AND the live runner, so the volume confirmation means the same thing in both."""
    proxy = volume_symbol(underlying)
    try:
        import yfinance as yf
        v = yf.Ticker(proxy).history(period=period, interval="5m")
        return {ts.to_pydatetime().astimezone(tz): float(x) for ts, x in v["Volume"].items() if x}
    except Exception:
        return {}


def hv_iv(closes: list[float], floor_pct: float) -> float:
    """Implied-volatility proxy for a single stock, in %: its 20-day realised volatility x 1.1
    (option IV usually sits a little above realised), never below the market's VIX.
    A stock is far more volatile than an index, so pricing its options from the VIX would make
    them look cheap and every backtest too good."""
    rets = [math.log(b / a) for a, b in zip(closes[-21:], closes[-20:]) if a > 0 and b > 0]
    if len(rets) < 10:
        return floor_pct
    mu = sum(rets) / len(rets)
    hv = math.sqrt(sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(252) * 100
    return max(floor_pct, hv * 1.1)


def stock_iv_series(underlying: str, vix: dict) -> dict:
    """{date: IV proxy %} for a single stock, from its own daily closes (no look-ahead: day d uses
    closes before d)."""
    import yfinance as yf
    try:
        d = yf.Ticker(yahoo_symbol(underlying)).history(period="1y", interval="1d")["Close"]
    except Exception:
        return vix
    days = [ts.date() for ts in d.index]
    closes = [float(x) for x in d]
    out = {}
    for i, day in enumerate(days):
        floor = vix.get(day) or (max(vix.values()) if vix else 20.0)
        out[day] = hv_iv(closes[:i], floor)
    return out


def load_history(underlying: str, days: str = "60d"):
    """5-min candles (exchange time) for the underlying + volume proxy + daily volatility index."""
    import yfinance as yf
    prof = MARKETS[market_for(underlying)]
    tz = prof["tz"]
    df = yf.Ticker(yahoo_symbol(underlying)).history(period=days, interval="5m")
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    bars = [{"time": ts.to_pydatetime().astimezone(tz), "open": float(r.Open), "high": float(r.High),
             "low": float(r.Low), "close": float(r.Close)} for ts, r in df.iterrows()]
    if volume_symbol(underlying) == yahoo_symbol(underlying):
        vols = {ts.to_pydatetime().astimezone(tz): float(x) for ts, x in df["Volume"].items() if x}
    else:
        vols = proxy_volumes(underlying, days, tz)
    vix = {}
    try:
        vd = yf.Ticker(prof["vix"]).history(period="1y", interval="1d")
        vix = {ts.date(): float(x) for ts, x in vd["Close"].items()}
    except Exception:
        pass
    if underlying.upper() not in INDEX_LIKE:
        vix = stock_iv_series(underlying, vix)
    return bars, vols, vix


class PaperExecutor:
    """Fills at the modelled premium (slippage already applied). Records to the journal if asked."""
    def __init__(self, journal_mode: str | None = None):
        self.journal_mode = journal_mode

    def open(self, c, lots, price, reason):
        tid = None
        if self.journal_mode:
            from . import journal
            tid = journal.log_trade(self.journal_mode, c.symbol, "buy", lots * c.lot, "option_intraday",
                                    {"contract": c.__dict__, "entry": price, "reason": reason}, "submitted",
                                    "paper")
        return round(price, 2), tid

    def close(self, p, price, reason):
        if self.journal_mode and p.trade_id:
            from . import journal
            journal.update_detail(p.trade_id, {"contract": p.contract.__dict__, "entry": p.entry,
                                               "exit_price": round(price, 2), "reason": reason})
            journal.mark_closed(p.trade_id, f"{reason} @ {price:.2f}")
        return round(price, 2)


def replay_day(day: dt.date, bars: list[dict], vols: dict, vix: dict, master: list[dict], cfg: dict,
               log=None, macro: float = 0.0) -> DayEngine:
    """Re-run one real trading day candle by candle with the exact live logic."""
    log = log or (lambda t, m: None)
    iv = (vix.get(day) or vix.get(max([d for d in vix if d < day], default=day)) or 15.0) / 100
    pricer = lambda c, s, now: model_premium(c, s, now, iv, cfg["risk_free"])
    rules = contract_rules(master, cfg["underlying"])
    chooser = lambda spot, kind, d: synthetic_contract(rules, cfg["underlying"], spot, kind, d,
                                                       cfg["min_days_to_expiry"], cfg["strike_offset"])
    eng = DayEngine(cfg, master, pricer, PaperExecutor(), log, chooser=chooser, macro=macro)
    history = [b for b in bars if b["time"].date() < day][-cfg.get("warmup_bars", 80):]   # indicator warm-up
    eng.bars = list(history)
    eng.vols = vols
    sq = hm(cfg["square_off"])
    for b in [b for b in bars if b["time"].date() == day]:
        close_t = b["time"] + dt.timedelta(minutes=5)
        if eng.positions:
            eng.on_prices(b["low"], b["high"], b["close"], close_t)
        if close_t.time() >= sq:
            eng.end_of_day(b["close"], close_t)
            break
        eng.on_bar_close(b)
    else:
        if eng.positions:
            eng.end_of_day(eng.bars[-1]["close"], eng.bars[-1]["time"] + dt.timedelta(minutes=5))
    return eng


def backtest(cfg: dict, master: list[dict], history=None) -> dict:
    bars, vols, vix = history or load_history(cfg["underlying"])
    cfg = {**cfg, "allow_overnight": False}       # no historical news to judge holds -> square off
    days = sorted({b["time"].date() for b in bars})[1:]          # first day = warm-up only
    res, day_pnls = [], []
    for d in days:
        eng = replay_day(d, bars, vols, vix, master, cfg)
        res += eng.results
        day_pnls.append(eng.pnl)
    wins = [r for r in res if r["pnl"] > 0]
    total = sum(r["pnl"] for r in res)
    avg_risk = sum(r["risk"] for r in res) / len(res) if res else 1
    eq, peak, mdd = cfg["capital"], cfg["capital"], 0.0
    for p in day_pnls:
        eq += p
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak)
    return {"underlying": cfg["underlying"], "days": len(days), "trades": len(res),
            "win_rate": round(len(wins) / len(res), 3) if res else 0,
            "expectancy_r": round(total / len(res) / avg_risk, 3) if res else 0,
            "net_pnl": round(total), "return_pct": round(total / cfg["capital"] * 100, 2),
            "worst_day": round(min(day_pnls), 0) if day_pnls else 0,
            "best_day": round(max(day_pnls), 0) if day_pnls else 0,
            "max_drawdown_pct": round(mdd * 100, 2),
            "by_reason": {k: sum(1 for r in res if r["reason"] == k) for k in {r["reason"] for r in res}}}


GRID = {"strike_offset": [0, -1], "min_confirmations": [1, 2, 3],
        "stop_target": [(30, 60), (25, 50), (35, 90)], "opening_range_min": [15, 30]}


def walk_forward(cfg: dict, master: list[dict], history=None, train_share: float = 0.67,
                 min_train_trades: int = 10) -> dict:
    """Honest tuning: choose settings on the first part of history only, then score them on the
    later days they never saw. Settings with too few trades are ignored (luck, not evidence)."""
    import itertools
    bars, vols, vix = history or load_history(cfg["underlying"])
    days = sorted({b["time"].date() for b in bars})
    cut = days[int(len(days) * train_share)]
    train = ([b for b in bars if b["time"].date() < cut], vols, vix)
    warm = days[max(0, days.index(cut) - 1)]
    test = ([b for b in bars if b["time"].date() >= warm], vols, vix)
    best = None
    for off, conf, (sl, tp), orm in itertools.product(*GRID.values()):
        c = {**cfg, "strike_offset": off, "min_confirmations": conf, "stop_loss_pct": sl,
             "target_pct": tp, "opening_range_min": orm}
        r = backtest(c, master, train)
        if r["trades"] >= min_train_trades and (best is None or r["expectancy_r"] > best[0]["expectancy_r"]):
            best = (r, c)
    if not best:
        return {"verdict": "not enough trades in the training period to choose settings"}
    r_train, chosen = best
    r_test = backtest(chosen, master, test)
    keys = ("strike_offset", "min_confirmations", "stop_loss_pct", "target_pct", "opening_range_min")
    return {"chosen": {k: chosen[k] for k in keys}, "train": r_train, "unseen": r_test,
            "verdict": ("held up on unseen days" if r_test["expectancy_r"] > 0 and r_test["trades"] >= 5
                        else "did NOT hold up on unseen days - do not trade these settings live")}
