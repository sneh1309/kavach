"""Live dashboard: chart + analysis + paper trading in the browser.  `kavach dashboard`

Runs only on this PC (127.0.0.1). Trading from the dashboard is PAPER ONLY: it refuses to place
anything unless mode is paper and the broker is Kavach's own simulator (no real account involved).
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import engine, indicators, journal, safety
from .brokers import PaperBroker, get_broker
from .config import settings
from .data import intraday_bars, live_price
from .markets import is_index, market_is_open, market_of
from .risk import size_stock_trade
from .strategy import stock_plan

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
STATIC = Path(__file__).parent / "static" / "dashboard.html"
_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def cached(key: str, ttl: float, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


def paper_broker(symbol: str) -> PaperBroker:
    b = get_broker(symbol)
    if settings()["mode"] != "paper" or not isinstance(b, PaperBroker):
        raise HTTPException(403, "The dashboard only trades with Kavach's paper simulator (mode: paper, "
                                 "no live broker). Nothing was sent.")
    return b


@app.get("/", response_class=HTMLResponse)
def index():
    return STATIC.read_text(encoding="utf-8")


@app.get("/api/state")
def state():
    cfg = settings()
    return {"mode": cfg["mode"], "open": {m: market_is_open(m) for m in ("US", "IN")},
            "watchlist": cfg["watchlist"], "halted": journal.state_get("halted"),
            "ny_time": dt.datetime.now(dt.timezone.utc).isoformat()}


@app.get("/api/quotes")
async def quotes(symbols: str):
    def one(s):
        try:
            return cached(f"q:{s}", 8, lambda: live_price(s))
        except Exception:
            return None
    syms = [s for s in symbols.upper().split(",") if s][:20]
    return {s: await run_in_threadpool(one, s) for s in syms}


@app.get("/api/bars")
async def bars(symbol: str, interval: str = "5m"):
    period = {"1m": "1d", "5m": "5d", "15m": "1mo", "1d": "1y"}.get(interval, "5d")

    def load():
        rows = intraday_bars(symbol.upper(), interval, period)
        closes = [r["close"] for r in rows]
        e20, e50 = indicators.ema(closes, 20), indicators.ema(closes, 50)
        return {"bars": rows,
                "ema20": [{"time": r["time"], "value": round(v, 4)} for r, v in zip(rows, e20)][20:],
                "ema50": [{"time": r["time"], "value": round(v, 4)} for r, v in zip(rows, e50)][50:]}
    return await run_in_threadpool(lambda: cached(f"b:{symbol}:{interval}", 20, load))


@app.get("/api/analyze")
async def analyze(symbol: str):
    sym = symbol.upper()

    def run():
        r = engine.analyze(sym, get_broker(sym).account())
        r["is_index"] = is_index(sym)
        return r
    return await run_in_threadpool(lambda: cached(f"a:{sym}", 60, run))


class TradeIn(BaseModel):
    symbol: str
    confirm: str
    override: bool = False


@app.post("/api/trade")
async def trade(t: TradeIn):
    if t.confirm.strip().lower() != "yes":
        raise HTTPException(400, 'Type "yes" to confirm. Nothing was placed.')
    sym = t.symbol.upper()

    def run():
        cfg = settings()
        b = paper_broker(sym)
        acct = b.account()
        r = engine.analyze(sym, acct)
        plan = next((p for p in r["plans"] if p["kind"] == "stock" and p["ok"]), None)
        if plan and r["tradeable"]:
            plan = dict(plan)
        elif t.override:
            if is_index(sym):
                raise HTTPException(400, "An index can't be bought like a share - nothing placed.")
            if r["direction"] != "long":
                raise HTTPException(400, "Kavach's view on this stock is not bullish, so even a practice "
                                         "BUY would go against its own analysis - nothing placed.")
            # Practice override (paper only): ignore the gates, but KEEP the risk engine's sizing.
            from .strategy import Signal
            plan = stock_plan(Signal(sym, "long", r["score"], r["price"], r["atr"], r["hv20"]),
                              cfg["risk"]["atr_stop_multiple"], cfg["risk"]["min_reward_risk"])
            d = size_stock_trade(acct, cfg["risk"], plan["entry"], plan["stop"], plan["target"])
            if not d.ok:
                raise HTTPException(400, "Risk engine rejected it: " + "; ".join(d.reasons))
            plan.update({"qty": d.qty, "risk": d.stats, "market": market_of(sym),
                         "demo_override": True, "ignored_gates": r.get("blocked", [])})
        else:
            raise HTTPException(409, "Kavach would not take this trade: "
                                + ("; ".join(r.get("blocked", [])) or "signal not strong enough")
                                + ". Tick the practice override to place it anyway on paper.")
        try:
            safety.check_can_trade()
        except safety.TradingHalted as e:
            raise HTTPException(409, str(e))
        ref = b.place(plan, plan["qty"])
        safety.record_order(True)
        tid = journal.log_trade("paper", sym, "buy", plan["qty"], "stock", plan, "submitted", ref)
        _cache.pop(f"a:{sym}", None)
        return {"id": tid, "ref": ref, "filled": plan.get("filled"), "fill_price": plan.get("fill_price"),
                "plan": plan}
    return await run_in_threadpool(run)


@app.get("/api/autopilot/sessions")
async def autopilot_sessions():
    """Every underlying with an Autopilot session today (auto-pick chooses them, so they vary)."""
    from .autopilot import session_events_path, session_status
    from .autotrader import MARKETS

    def run():
        out = []
        for mkt in ("US", "IN"):
            day = dt.datetime.now(MARKETS[mkt]["tz"]).date()
            folder = session_events_path(mkt, "X", day).parent
            for f in sorted(folder.glob(f"{mkt}-*-{day.isoformat()}.events.jsonl")):
                und = f.name[len(mkt) + 1:-len(f"-{day.isoformat()}.events.jsonl")]
                out.append({"underlying": und, "market": mkt, "status": session_status(mkt, und, day)})
        return out
    return await run_in_threadpool(lambda: cached("ap:sessions", 10, run))


def _live_marks(und: str, mkt: str, day) -> dict:
    """Open Autopilot positions with their live value, priced exactly like the paper session does
    (Black-Scholes; a stock uses its own 20-day volatility, never below the market VIX)."""
    import yfinance as yf

    from .autopilot import intraday_key, pos_from_dict
    from .autotrader import INDEX_LIKE, MARKETS, hv_iv, model_premium, yahoo_symbol
    snap = journal.state_get(intraday_key(mkt, und, day)) or {}
    held = snap.get("positions") or []
    if not held:
        return {}
    prof = MARKETS[mkt]

    def iv():
        v = float(yf.Ticker(prof["vix"]).fast_info["last_price"])
        if und in INDEX_LIKE:
            return v / 100
        closes = [float(x) for x in yf.Ticker(yahoo_symbol(und)).history(period="3mo")["Close"]]
        return hv_iv(closes, v) / 100
    try:
        spot = float(live_price(yahoo_symbol(und)))
        vol = cached(f"iv:{und}", 300, iv)
    except Exception:
        return {}
    now = dt.datetime.now(prof["tz"])
    out = {}
    for h in held:
        p = pos_from_dict(h)
        mark = round(model_premium(p.contract, spot, now, vol, prof["risk_free"]), 2)
        out[p.trade_id] = {"mark": mark, "stop": p.stop, "target": p.target, "spot": round(spot, 2),
                           "unrealized": round((mark - p.entry) * p.qty, 2)}
    return out


@app.get("/api/autopilot")
async def autopilot(underlying: str = "SPY"):
    """Today's Autopilot session for one underlying: decisions, chart markers, trades, day P&L."""
    from .autopilot import read_events, session_status
    from .autotrader import MARKETS, market_for
    und = underlying.upper()

    def run():
        mkt = market_for(und)
        prof = MARKETS[mkt]
        day = dt.datetime.now(prof["tz"]).date()
        ev = read_events(mkt, und, day)
        rows = []
        for r in journal.all_trades(200):
            p = r["plan"]
            c = p.get("contract") or {}
            if r["kind"] != "option_intraday" or not str(r["symbol"]).startswith(und):
                continue
            if not str(r["ts"]).startswith(day.isoformat()) and r["status"] == "closed":
                continue
            pnl = round((p["exit_price"] - p["entry"]) * r["qty"], 2) if p.get("exit_price") else None
            rows.append({"id": r["id"], "symbol": r["symbol"], "qty": r["qty"], "kind": c.get("kind"),
                         "entry": p.get("entry"), "exit": p.get("exit_price"), "pnl": pnl,
                         "status": r["status"], "reason": p.get("reason", "")})
        marks = _live_marks(und, mkt, day)
        for r in rows:
            if r["status"] != "closed" and r["id"] in marks:
                r.update(marks[r["id"]])
        return {"underlying": und, "market": mkt, "currency": prof["currency"], "day": day.isoformat(),
                "status": session_status(mkt, und, day),
                "events": ev[-80:], "trades": rows,
                "day_pnl": round(sum(r["pnl"] or 0 for r in rows), 2),
                "open_pnl": round(sum(r.get("unrealized") or 0 for r in rows if r["status"] != "closed"), 2)}
    return await run_in_threadpool(lambda: cached(f"ap:{und}", 5, run))


@app.get("/api/trades")
async def trades():
    def run():
        rows = [r for r in journal.all_trades(40) if r["mode"] == "paper" and r["kind"] == "stock"]
        for r in rows:
            p = r["plan"]
            entry = p.get("fill_price") or p.get("entry")
            if r["status"] == "closed" and p.get("exit_price") and entry and p.get("filled"):
                r["pnl"] = round((p["exit_price"] - entry) * r["qty"], 2)
            elif r["status"] != "closed" and p.get("filled") and r["kind"] == "stock":
                try:
                    px = cached(f"q:{r['symbol']}", 8, lambda s=r["symbol"]: live_price(s))
                    r["last"] = px
                    r["pnl"] = round((px - entry) * r["qty"], 2)
                except Exception:
                    pass
        return rows
    return await run_in_threadpool(run)


class CloseIn(BaseModel):
    id: int


@app.post("/api/close")
async def close(c: CloseIn):
    def run():
        row = next((r for r in journal.all_trades(200) if r["id"] == c.id), None)
        if not row or row["status"] == "closed":
            raise HTTPException(404, "No open trade with that number.")
        b = paper_broker(row["symbol"])
        plan = row["plan"]
        if not plan.get("filled"):
            journal.mark_closed(c.id, "cancelled by you before it filled")
            return {"result": "cancelled (it had not filled)"}
        px = live_price(row["symbol"])
        b.close_stock(row["symbol"], int(row["qty"]), px)
        plan["exit_price"] = round(px, 2)
        journal.update_detail(c.id, plan)
        journal.mark_closed(c.id, f"closed by you at {px:.2f}")
        return {"result": f"closed at {px:.2f}"}
    return await run_in_threadpool(run)


@app.post("/api/manage")
async def manage():
    def run():
        from .exits import manage as run_exits
        out = []
        for m in ("US", "IN"):
            b = get_broker("SPY" if m == "US" else "RELIANCE.NS")
            if isinstance(b, PaperBroker):
                out += [f"[{m}] {line}" for line in run_exits(b, m)]
        return {"log": out, "time": dt.datetime.now().strftime("%H:%M:%S")}
    return await run_in_threadpool(run)
