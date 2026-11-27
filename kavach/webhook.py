"""TradingView webhook receiver.

Security layers: localhost bind, IP allow-list, constant-time passphrase check, payload
validation, size limit, rate limit, watchlist-only symbols, and the full risk engine.
A TradingView alert is only a TRIGGER - the agent re-checks the chart and risk itself.
"""
from __future__ import annotations

import hmac
import re
import time
from collections import deque

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from . import engine
from .brokers import get_broker
from .config import get_secret, settings

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_hits: deque[float] = deque()
SYMBOL_RE = re.compile(r"^[A-Z0-9&-]{1,15}(\.[A-Z]{1,2})?$")


def _client_ip(req: Request) -> str:
    peer = req.client.host if req.client else ""
    # Behind Cloudflare Tunnel the peer is localhost and the real IP is in this header.
    if peer in ("127.0.0.1", "::1") and req.headers.get("cf-connecting-ip"):
        return req.headers["cf-connecting-ip"]
    return peer


@app.post("/tv")
async def tradingview(req: Request):
    cfg = settings()
    wh = cfg["webhook"]
    allowed = wh.get("allowed_ips") or []
    if allowed and _client_ip(req) not in allowed:
        raise HTTPException(403)
    now = time.time()
    while _hits and now - _hits[0] > 60:
        _hits.popleft()
    if len(_hits) >= wh["max_requests_per_minute"]:
        raise HTTPException(429)
    _hits.append(now)

    raw = await req.body()
    if len(raw) > 4096:
        raise HTTPException(413)
    try:
        data = await req.json()
    except Exception:
        raise HTTPException(400, "body must be JSON")
    secret = get_secret("WEBHOOK_PASSPHRASE")
    if len(secret) < 16 or not hmac.compare_digest(str(data.get("passphrase", "")), secret):
        raise HTTPException(401)

    raw_sym = str(data.get("symbol", "")).upper()
    exch, _, symbol = raw_sym.rpartition(":")                   # "NASDAQ:AAPL" -> "AAPL"
    if exch in ("NSE", "BSE") and symbol not in ("NIFTY", "BANKNIFTY", "FINNIFTY"):
        symbol += ".NS" if exch == "NSE" else ".BO"             # "NSE:RELIANCE" -> "RELIANCE.NS"
    if exch == "TSX":
        symbol += ".TO"
    action = str(data.get("action", "")).lower()
    prefer = str(data.get("strategy", "stock")).lower()
    if not SYMBOL_RE.match(symbol) or symbol not in cfg["watchlist"]:
        raise HTTPException(422, "symbol not in watchlist")
    if action not in ("buy", "sell", "bullish", "bearish"):
        raise HTTPException(422, "bad action")

    want = "long" if action in ("buy", "bullish") else "short"
    return await run_in_threadpool(_handle, symbol, want, prefer)


def _handle(symbol: str, want: str, prefer: str) -> dict:
    broker = get_broker(symbol)
    report = engine.analyze(symbol, broker.account())
    if report["direction"] != want:
        return {"result": f"ignored: TradingView says {want}, agent analysis says {report['direction']}"}
    kinds = ["option_spread", "stock"] if prefer.startswith("option") else ["stock", "option_spread"]
    for k in kinds:
        for i, p in enumerate(report["plans"]):
            if p["kind"] == k and p["ok"]:
                return {"result": engine.execute(broker, report, i, interactive=False)}
    return {"result": "no plan passed risk checks", "score": report["score"],
            "blocked": report.get("blocked", [])}


@app.get("/health")
def health():
    return {"ok": True, "mode": settings()["mode"]}
