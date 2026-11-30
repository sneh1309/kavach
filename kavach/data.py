"""Market data: daily bars, news headlines and option chains."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

import requests

from .config import get_secret, settings

DATA_URL = "https://data.alpaca.markets"
TIMEOUT = 20


@dataclass
class Bars:
    symbol: str
    dates: list[str]
    opens: list[float]
    highs: list[float]
    lows: list[float]
    closes: list[float]
    volumes: list[float]


@dataclass
class OptionQuote:
    symbol: str          # OCC symbol, e.g. AAPL260116C00200000
    underlying: str
    expiry: dt.date
    kind: str            # "call" | "put"
    strike: float
    bid: float
    ask: float
    iv: float | None
    delta: float | None
    multiplier: int = 100        # shares per contract (US 100; India = lot size)
    token: str = ""              # broker instrument id (Angel One symboltoken)
    exchange: str = ""

    @property
    def mid(self) -> float:
        return round((self.bid + self.ask) / 2, 2)

    @property
    def spread_pct(self) -> float:
        return (self.ask - self.bid) / self.mid * 100 if self.mid > 0 else 999.0


def _alpaca_headers() -> dict:
    key, secret = get_secret("ALPACA_API_KEY"), get_secret("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Alpaca keys missing. Run: python -m kavach set-secret ALPACA_API_KEY")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def get_bars(symbol: str, days: int = 300) -> Bars:
    from .markets import market_of
    no_alpaca_keys = not (get_secret("ALPACA_API_KEY") and get_secret("ALPACA_SECRET_KEY"))
    if settings().get("data_provider") == "yfinance" or market_of(symbol) != "US" or no_alpaca_keys:
        return _bars_yfinance(symbol, days)
    start = (dt.date.today() - dt.timedelta(days=int(days * 1.5))).isoformat()
    params = {"timeframe": "1Day", "start": start, "limit": 10000, "adjustment": "all", "feed": "iex"}
    r = requests.get(f"{DATA_URL}/v2/stocks/{symbol}/bars", headers=_alpaca_headers(),
                     params=params, timeout=TIMEOUT)
    r.raise_for_status()
    rows = r.json().get("bars") or []
    if not rows:
        raise RuntimeError(f"no price data for {symbol}")
    return Bars(symbol, [b["t"][:10] for b in rows], [b["o"] for b in rows], [b["h"] for b in rows],
                [b["l"] for b in rows], [b["c"] for b in rows], [b["v"] for b in rows])


def _bars_yfinance(symbol: str, days: int) -> Bars:
    import yfinance as yf
    from .markets import yahoo_symbol
    df = yf.Ticker(yahoo_symbol(symbol)).history(period=f"{max(days, 60)}d", auto_adjust=True)
    df = df.dropna(subset=["Open", "High", "Low", "Close"])   # drop incomplete latest bar
    if df.empty:
        raise RuntimeError(f"no price data for {symbol}")
    return Bars(symbol, [d.strftime("%Y-%m-%d") for d in df.index], df["Open"].tolist(),
                df["High"].tolist(), df["Low"].tolist(), df["Close"].tolist(), df["Volume"].tolist())


def live_price(symbol: str) -> float:
    """Latest traded price (seconds-to-minutes fresh during market hours). Read-only, free."""
    import yfinance as yf
    from .markets import yahoo_symbol
    try:
        px = float(yf.Ticker(yahoo_symbol(symbol)).fast_info["last_price"])
        if px > 0:
            return px
    except Exception:
        pass
    return get_bars(symbol, days=10).closes[-1]


def intraday_bars(symbol: str, interval: str = "5m", period: str = "5d") -> list[dict]:
    """Candles for charts: [{time (unix s), open, high, low, close, volume}]."""
    import yfinance as yf
    from .markets import yahoo_symbol
    df = yf.Ticker(yahoo_symbol(symbol)).history(period=period, interval=interval)
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    return [{"time": int(ts.timestamp()), "open": round(float(r.Open), 4), "high": round(float(r.High), 4),
             "low": round(float(r.Low), 4), "close": round(float(r.Close), 4), "volume": float(r.Volume)}
            for ts, r in df.iterrows()]


def get_news(symbol: str, limit: int = 8) -> list[dict]:
    """Recent headlines (last 3 days). Returns [{id, headline, summary, created_at, source}]."""
    from .markets import market_of
    if market_of(symbol) != "US" or settings().get("data_provider") == "yfinance" \
            or not get_secret("ALPACA_API_KEY"):
        return _news_yfinance(symbol, limit)
    try:
        start = (dt.datetime.utcnow() - dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        r = requests.get(f"{DATA_URL}/v1beta1/news", headers=_alpaca_headers(),
                         params={"symbols": symbol.split(".")[0], "limit": limit, "start": start,
                                 "sort": "desc"}, timeout=TIMEOUT)
        r.raise_for_status()
        return [{"id": str(n["id"]), "headline": n.get("headline", ""),
                 "summary": (n.get("summary") or "")[:300], "created_at": n.get("created_at", ""),
                 "source": n.get("source", "")} for n in r.json().get("news", [])]
    except Exception:
        return []


def _news_yfinance(symbol: str, limit: int) -> list[dict]:
    try:
        import yfinance as yf
        from .markets import yahoo_symbol
        out = []
        for n in (yf.Ticker(yahoo_symbol(symbol)).news or [])[:limit]:
            c = n.get("content") or n
            title = c.get("title") or ""
            if title:
                prov = c.get("provider")
                out.append({"id": str(n.get("id") or c.get("id") or abs(hash(title))), "headline": title,
                            "summary": (c.get("summary") or "")[:300],
                            "created_at": str(c.get("pubDate") or c.get("providerPublishTime") or ""),
                            "source": prov.get("displayName", "yahoo") if isinstance(prov, dict) else "yahoo"})
        return out
    except Exception:
        return []


_OCC = re.compile(r"^([A-Z.]+)(\d{6})([CP])(\d{8})$")


def parse_occ(sym: str) -> tuple[str, dt.date, str, float]:
    m = _OCC.match(sym)
    if not m:
        raise ValueError(f"bad OCC symbol {sym}")
    root, ymd, cp, strike = m.groups()
    expiry = dt.datetime.strptime(ymd, "%y%m%d").date()
    return root, expiry, "call" if cp == "C" else "put", int(strike) / 1000


def get_option_chain(underlying: str, kind: str, min_dte: int, max_dte: int) -> list[OptionQuote]:
    today = dt.date.today()
    params = {
        "feed": "indicative", "type": kind, "limit": 1000,
        "expiration_date_gte": (today + dt.timedelta(days=min_dte)).isoformat(),
        "expiration_date_lte": (today + dt.timedelta(days=max_dte)).isoformat(),
    }
    out: list[OptionQuote] = []
    url = f"{DATA_URL}/v1beta1/options/snapshots/{underlying}"
    for _ in range(10):  # pagination guard
        r = requests.get(url, headers=_alpaca_headers(), params=params, timeout=TIMEOUT)
        r.raise_for_status()
        js = r.json()
        for sym, snap in (js.get("snapshots") or {}).items():
            q = snap.get("latestQuote") or {}
            g = snap.get("greeks") or {}
            try:
                root, exp, k, strike = parse_occ(sym)
            except ValueError:
                continue
            out.append(OptionQuote(sym, root, exp, k, strike, float(q.get("bp") or 0),
                                   float(q.get("ap") or 0), snap.get("impliedVolatility"),
                                   g.get("delta")))
        token = js.get("next_page_token")
        if not token:
            break
        params["page_token"] = token
    return out
