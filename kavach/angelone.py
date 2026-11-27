"""Angel One (India: NSE equity + NFO options) via the OFFICIAL SmartAPI Python SDK.

Account-safety rules built in (see safety.py):
  * one login per day; the session is stored encrypted in Windows Credential Manager and reused
  * a failed login is NEVER retried automatically (wrong PIN/TOTP retries are what lock accounts)
  * 1 API call per second, limit orders only, daily order cap, circuit breaker
  * SEBI retail-algo rules: Angel One may require your machine's STATIC IP to be registered
    for API order placement - see docs/brokers/angelone.md
"""
from __future__ import annotations

import datetime as dt
import json
import time

import requests

from . import safety
from .brokers import Broker
from .config import DATA_DIR, get_secret, live_trading_allowed, set_secret, settings
from .data import OptionQuote
from .risk import Account

SCRIP_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
SCRIP_FILE = DATA_DIR / "angel_scrip_master.json"
INDEX_NAMES = {"NIFTY": "NIFTY", "NIFTY50": "NIFTY", "BANKNIFTY": "BANKNIFTY", "FINNIFTY": "FINNIFTY"}
INDIA_RISK_FREE = 0.065


# ------------------------------------------------------------------------------ instrument master
def scrip_master() -> list[dict]:
    """Downloaded once per day (one request), then read from disk."""
    fresh = SCRIP_FILE.exists() and dt.date.fromtimestamp(SCRIP_FILE.stat().st_mtime) == dt.date.today()
    if not fresh:
        r = requests.get(SCRIP_MASTER_URL, timeout=60)
        r.raise_for_status()
        SCRIP_FILE.write_bytes(r.content)
    return json.loads(SCRIP_FILE.read_text(encoding="utf-8"))


def parse_expiry(s: str) -> dt.date | None:
    for fmt in ("%d%b%Y", "%d%b%y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s.strip().upper(), fmt).date()
        except (ValueError, AttributeError):
            continue
    return None


def underlying_name(symbol: str) -> str:
    s = symbol.upper().replace(".NS", "").replace(".BO", "")
    return INDEX_NAMES.get(s, s)


def equity_instrument(symbol: str, master: list[dict] | None = None) -> dict:
    name = underlying_name(symbol)
    for r in master or scrip_master():
        if r.get("exch_seg") == "NSE" and r.get("symbol") == f"{name}-EQ":
            return r
    raise KeyError(f"{symbol} not found on NSE in Angel One instrument list")


def option_instruments(master: list[dict], name: str, min_dte: int, max_dte: int,
                       spot: float, today: dt.date | None = None) -> list[dict]:
    """NFO option rows for one underlying, expiry window and +-12% strike band.
    Angel's master stores strike x100 (e.g. 2400000.0 = 24000)."""
    today = today or dt.date.today()
    out = []
    for r in master:
        if r.get("exch_seg") != "NFO" or r.get("name") != name or r.get("instrumenttype") not in ("OPTIDX", "OPTSTK"):
            continue
        exp = parse_expiry(r.get("expiry", ""))
        if not exp or not (min_dte <= (exp - today).days <= max_dte):
            continue
        strike = float(r.get("strike") or 0) / 100
        if spot and abs(strike - spot) / spot > 0.12:
            continue
        out.append({**r, "_expiry": exp, "_strike": strike,
                    "_kind": "call" if r["symbol"].endswith("CE") else "put"})
    return out


# ------------------------------------------------------------------------------ session
class AngelSession:
    """Lazily creates ONE SmartConnect session per day and caches it securely."""
    _api = None

    @classmethod
    def api(cls):
        if cls._api is not None:
            return cls._api
        from SmartApi import SmartConnect
        api_key = get_secret("ANGEL_API_KEY")
        client = get_secret("ANGEL_CLIENT_CODE")
        if not api_key or not client:
            raise RuntimeError("Angel One not set up. Run: kavach setup")
        safety.login_allowed("angelone")
        cached = get_secret("ANGEL_SESSION")
        api = SmartConnect(api_key=api_key)
        if cached:
            s = json.loads(cached)
            if s.get("date") == dt.date.today().isoformat():
                api.setAccessToken(s["jwt"])
                api.setRefreshToken(s["refresh"])
                api.setFeedToken(s.get("feed", ""))
                api.setUserId(client)
                cls._api = api
                return api
        import pyotp
        pin, totp_secret = get_secret("ANGEL_PIN"), get_secret("ANGEL_TOTP_SECRET")
        try:
            resp = api.generateSession(client, pin, pyotp.TOTP(totp_secret).now())
        except Exception as e:
            safety.login_failed("angelone", str(e))
            raise
        if not resp or not resp.get("status") or not (resp.get("data") or {}).get("jwtToken"):
            safety.login_failed("angelone", str((resp or {}).get("message", "login rejected")))
            raise RuntimeError(f"Angel One login failed: {(resp or {}).get('message')}")
        d = resp["data"]
        set_secret("ANGEL_SESSION", json.dumps({"date": dt.date.today().isoformat(), "jwt": d["jwtToken"],
                                                "refresh": d["refreshToken"], "feed": d.get("feedToken", "")}))
        cls._api = api
        return api


def _call(fn, *args, **kwargs):
    safety.throttle("angelone", settings().get("safety", {}).get("angel_calls_per_second", 1))
    resp = fn(*args, **kwargs)
    if isinstance(resp, dict) and resp.get("status") is False:
        raise RuntimeError(f"Angel One: {resp.get('message')} ({resp.get('errorcode')})")
    return resp


# ------------------------------------------------------------------------------ market data
def _best(depth: dict, side: str) -> float:
    rows = (depth or {}).get(side) or []
    prices = [float(r.get("price") or 0) for r in rows if float(r.get("price") or 0) > 0]
    return (max(prices) if side == "buy" else min(prices)) if prices else 0.0


def india_option_chain(symbol: str, spot: float, min_dte: int, max_dte: int
                       ) -> tuple[list[OptionQuote], list[OptionQuote]]:
    """Calls and puts for ONE expiry (closest to the middle of the window), with bid/ask from
    Angel One market depth and IV/delta computed locally (Black-Scholes)."""
    from . import options_math as om
    master = scrip_master()
    rows = option_instruments(master, underlying_name(symbol), min_dte, max_dte, spot)
    if not rows:
        return [], []
    today = dt.date.today()
    mid = (min_dte + max_dte) / 2
    expiry = min({r["_expiry"] for r in rows}, key=lambda e: abs((e - today).days - mid))
    rows = [r for r in rows if r["_expiry"] == expiry]
    by_token = {r["token"]: r for r in rows}
    api = AngelSession.api()
    quotes: list[OptionQuote] = []
    tokens = list(by_token)
    for i in range(0, len(tokens), 50):
        resp = _call(api.getMarketData, "FULL", {"NFO": tokens[i:i + 50]})
        for q in ((resp or {}).get("data") or {}).get("fetched", []):
            r = by_token.get(str(q.get("symbolToken")))
            if not r:
                continue
            bid, ask = _best(q.get("depth"), "buy"), _best(q.get("depth"), "sell")
            T = max((expiry - today).days, 1) / 365
            iv = om.implied_vol((bid + ask) / 2, spot, r["_strike"], T, INDIA_RISK_FREE, r["_kind"]) \
                if bid and ask else None
            delta = om.greeks(spot, r["_strike"], T, INDIA_RISK_FREE, iv, r["_kind"]).delta if iv else None
            quotes.append(OptionQuote(r["symbol"], underlying_name(symbol), expiry, r["_kind"], r["_strike"],
                                      bid, ask, iv, delta, multiplier=int(float(r.get("lotsize") or 1)),
                                      token=r["token"], exchange="NFO"))
    return [q for q in quotes if q.kind == "call"], [q for q in quotes if q.kind == "put"]


# ------------------------------------------------------------------------------ broker
class AngelOneBroker(Broker):
    name = "angelone"

    def __init__(self):
        if settings()["mode"] != "live" or not live_trading_allowed():
            raise RuntimeError("Angel One has no paper account: use mode: paper (local simulator) "
                               "until you are ready, then mode: live + CONFIRM_LIVE=yes")
        self.api = AngelSession.api()

    def account(self) -> Account:
        from .journal import trades_today
        d = _call(self.api.rmsLimit).get("data") or {}
        f = lambda k: float(d.get(k) or 0)
        rows = _call(self.api.position).get("data") or []
        open_und = {r.get("symbolname") or r["tradingsymbol"] for r in rows if float(r.get("netqty") or 0)}
        values = {}
        for u in open_und:
            values[u] = values[f"{u}.NS"] = 1.0
        return Account(equity=f("net"), cash=f("availablecash"),
                       day_pnl=f("m2mrealized") + f("m2munrealized"), open_positions=len(open_und),
                       trades_today=trades_today(), position_values=values)

    def positions(self) -> dict[str, dict]:
        rows = _call(self.api.position).get("data") or []
        return {r["tradingsymbol"]: {"qty": float(r.get("netqty") or 0), "price": float(r.get("ltp") or 0),
                                     "pnl": float(r.get("unrealised") or r.get("pnl") or 0)}
                for r in rows if float(r.get("netqty") or 0)}

    def last_price(self, symbol: str) -> float:
        if underlying_name(symbol) in INDEX_NAMES.values():
            return super().last_price(symbol)
        ins = equity_instrument(symbol)
        d = _call(self.api.ltpData, "NSE", ins["symbol"], ins["token"]).get("data") or {}
        return float(d.get("ltp") or 0) or super().last_price(symbol)

    def _order(self, exchange, tradingsymbol, token, side, qty, price, product) -> str:
        params = {"variety": "NORMAL", "tradingsymbol": tradingsymbol, "symboltoken": str(token),
                  "transactiontype": side.upper(), "exchange": exchange, "ordertype": "LIMIT",
                  "producttype": product, "duration": "DAY", "price": str(round(price, 2)),
                  "squareoff": "0", "stoploss": "0", "quantity": str(int(qty))}
        resp = _call(self.api.placeOrder, params)
        oid = resp if isinstance(resp, str) else (resp or {}).get("data", {}).get("orderid")
        if not oid:
            raise RuntimeError(f"Angel One rejected order: {resp}")
        return str(oid)

    def place(self, plan: dict, qty: int) -> str:
        if plan["kind"] == "stock":
            ins = equity_instrument(plan["symbol"])
            plan["bracket"] = False  # exit manager enforces stop/target
            return self._order("NSE", ins["symbol"], ins["token"], plan["side"], qty, plan["entry"], "DELIVERY")
        lot = plan["multiplier"]
        legs = sorted(plan["legs"], key=lambda l: l["side"] != "buy")  # BUY first: never naked short
        refs = []
        for leg in legs:
            try:
                refs.append(self._order("NFO", leg["symbol"], leg["token"], leg["side"], qty * lot,
                                        leg["price"], "CARRYFORWARD"))
            except Exception as e:
                if refs:
                    from .notify import notify
                    notify("ACTION NEEDED: spread half-filled",
                           f"Bought {legs[0]['symbol']} but the sell leg failed: {e}\n"
                           f"Your risk is limited to the premium paid. Sell {legs[0]['symbol']} or place the "
                           f"sell leg manually.")
                raise
            time.sleep(1)
        return ",".join(refs)

    def close_stock(self, symbol: str, qty: int, price: float) -> str:
        ins = equity_instrument(symbol)
        return self._order("NSE", ins["symbol"], ins["token"], "sell", qty, price * 0.998, "DELIVERY")

    def close_spread(self, legs: list[dict], qty: int, close_value: float | None) -> str:
        pos = self.positions()
        refs = []
        lot_qty = {l["symbol"]: abs(pos.get(l["symbol"], {}).get("qty", 0)) for l in legs}
        # buy back the SHORT leg first, then sell the long leg -> never left with a naked short
        for leg in sorted(legs, key=lambda l: l["side"] == "buy"):
            ltp = pos.get(leg["symbol"], {}).get("price") or leg.get("price", 0)
            closing = "buy" if leg["side"] == "sell" else "sell"
            price = ltp * (1.03 if closing == "buy" else 0.97)
            refs.append(self._order("NFO", leg["symbol"], leg["token"], closing, lot_qty[leg["symbol"]],
                                    price, "CARRYFORWARD"))
            time.sleep(1)
        return ",".join(refs)
