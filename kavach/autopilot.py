"""The unattended runner for the Autopilot: start it, leave the PC on and online.

    kavach autotrade            today's session; exits by itself after the close

Paper mode (default): live NIFTY prices, option premiums modelled from live India VIX,
                      trades recorded in the journal. No account needed.
Live mode:            Angel One. Needs mode: live, CONFIRM_LIVE=yes, autotrader.live: true AND a
                      proven backtest edge. Every entry gets a STOP-LOSS ORDER AT THE BROKER, so
                      the position stays protected if this PC, power or internet fails.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from . import journal, safety
from .autotrader import (DEFAULTS, IST, UNDERLYING_YAHOO, Contract, DayEngine, PaperExecutor, backtest,
                         hm, load_history, model_premium)
from .config import live_trading_allowed, settings
from .notify import notify

OPEN, CLOSE = dt.time(9, 15), dt.time(15, 30)
STATE_KEY = "autopilot_overnight"


def autopilot_cfg() -> dict:
    return {**DEFAULTS, **(settings().get("autotrader") or {})}


def keep_awake(on: bool) -> None:
    """Stop Windows from sleeping while the Autopilot runs (screen may still turn off)."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


# ------------------------------------------------------------------------------- executors
class AngelExecutor:
    """Real orders on Angel One (OFFICIAL SmartAPI SDK). Entry = LIMIT BUY; then a STOP-LOSS SELL
    order is placed at the broker immediately. Exits cancel that stop first, then sell.
    NOTE: order field values follow Angel's SDK examples; test with 1 lot before trusting it."""

    def __init__(self, cfg: dict):
        from .angelone import AngelSession
        self.api = AngelSession.api()
        self.cfg = cfg
        self.product = "CARRYFORWARD" if cfg["allow_overnight"] else "INTRADAY"  # INTRADAY: broker also squares off
        self.sl_order: str | None = None

    def ltp(self, c: Contract) -> float:
        from .angelone import _call
        d = _call(self.api.ltpData, c.exchange, c.symbol, c.token).get("data") or {}
        return float(d.get("ltp") or 0)

    def _order(self, c, side, qty, price, variety="NORMAL", ordertype="LIMIT", trigger=None) -> str:
        from .angelone import _call
        safety.check_can_trade()
        p = {"variety": variety, "tradingsymbol": c.symbol, "symboltoken": c.token, "transactiontype": side,
             "exchange": c.exchange, "ordertype": ordertype, "producttype": self.product, "duration": "DAY",
             "price": f"{price:.2f}", "squareoff": "0", "stoploss": "0", "quantity": str(qty)}
        if trigger is not None:
            p["triggerprice"] = f"{trigger:.2f}"
        try:
            resp = _call(self.api.placeOrder, p)
        except Exception as e:
            safety.record_order(False, str(e))
            raise
        oid = resp if isinstance(resp, str) else (resp or {}).get("data", {}).get("orderid")
        safety.record_order(bool(oid), "" if oid else str(resp))
        if not oid:
            raise RuntimeError(f"Angel One rejected the order: {resp}")
        return str(oid)

    def _status(self, oid: str) -> dict:
        from .angelone import _call
        for o in (_call(self.api.orderBook).get("data") or []):
            if str(o.get("orderid")) == oid:
                return o
        return {}

    def _wait_fill(self, oid: str, seconds: int = 45) -> float | None:
        end = time.time() + seconds
        while time.time() < end:
            o = self._status(oid)
            st = str(o.get("status", "")).lower()
            if st == "complete":
                return float(o.get("averageprice") or o.get("price") or 0)
            if st in ("rejected", "cancelled"):
                raise RuntimeError(f"order {oid} {st}: {o.get('text', '')}")
            time.sleep(3)
        return None

    def open(self, c, lots, price, reason):
        qty = lots * c.lot
        limit = round(max(self.ltp(c), price) * 1.005, 1)
        oid = self._order(c, "BUY", qty, limit)
        fill = self._wait_fill(oid)
        if fill is None:
            from .angelone import _call
            _call(self.api.cancelOrder, oid, "NORMAL")
            raise RuntimeError("entry not filled within 45 s - cancelled, nothing bought")
        stop = round(fill * (1 - self.cfg["stop_loss_pct"] / 100), 1)
        self.sl_order = self._order(c, "SELL", qty, round(stop * 0.95, 1), variety="STOPLOSS",
                                    ordertype="STOPLOSS_LIMIT", trigger=stop)
        tid = journal.log_trade("live", c.symbol, "buy", qty, "option_intraday",
                                {"contract": c.__dict__, "entry": fill, "reason": reason,
                                 "sl_order": self.sl_order}, "submitted", oid)
        return fill, tid

    def poll(self, p) -> float | None:
        """If the broker's stop-loss already executed, return its fill price."""
        if not self.sl_order:
            return None
        o = self._status(self.sl_order)
        if str(o.get("status", "")).lower() == "complete":
            self.sl_order = None
            fill = float(o.get("averageprice") or p.stop)
            if p.trade_id:
                journal.update_detail(p.trade_id, {"contract": p.contract.__dict__, "entry": p.entry,
                                                   "exit_price": fill, "reason": "stop-loss at broker"})
                journal.mark_closed(p.trade_id, f"stop-loss executed at broker @ {fill:.2f}")
            return fill
        return None

    def move_stop(self, p) -> None:
        from .angelone import _call
        if not self.sl_order:
            return
        _call(self.api.modifyOrder, {"variety": "STOPLOSS", "orderid": self.sl_order, "ordertype": "STOPLOSS_LIMIT",
                                     "producttype": self.product, "duration": "DAY",
                                     "price": f"{p.stop * 0.95:.1f}", "triggerprice": f"{p.stop:.1f}",
                                     "quantity": str(p.qty), "tradingsymbol": p.contract.symbol,
                                     "symboltoken": p.contract.token, "exchange": p.contract.exchange})

    def close(self, p, price, reason):
        from .angelone import _call
        if self.sl_order:
            try:
                _call(self.api.cancelOrder, self.sl_order, "STOPLOSS")
            finally:
                self.sl_order = None
        oid = self._order(p.contract, "SELL", p.qty, round(min(self.ltp(p.contract), price) * 0.99, 1))
        fill = self._wait_fill(oid) or price
        if p.trade_id:
            journal.update_detail(p.trade_id, {"contract": p.contract.__dict__, "entry": p.entry,
                                               "exit_price": fill, "reason": reason})
            journal.mark_closed(p.trade_id, f"{reason} @ {fill:.2f}")
        return fill


class JournalPaperExecutor(PaperExecutor):
    def __init__(self):
        super().__init__(journal_mode="paper")


# ------------------------------------------------------------------------------- the edge gate
def edge_ok(cfg: dict, master) -> tuple[bool, str]:
    key = f"autopilot-edge:{cfg['underlying']}:{dt.date.today()}"
    r = journal.cache_get(key, max_age_hours=24)
    if r is None:
        r = backtest(cfg, master)
        journal.cache_put(key, r)
    ok = r["trades"] >= cfg["min_backtest_trades"] and r["expectancy_r"] >= cfg["min_backtest_expectancy_r"]
    msg = (f"backtest {r['days']} days: {r['trades']} trades, win {r['win_rate']:.0%}, "
           f"{r['expectancy_r']:+.2f}R per trade, {r['return_pct']:+.1f}%, worst day ₹{r['worst_day']:,.0f}")
    return ok, msg


# ------------------------------------------------------------------------------- the session
def run_session(force_paper: bool = False) -> None:
    import yfinance as yf
    from .angelone import scrip_master
    from .data import get_news, live_price
    from .llm import news_sentiment
    from .markets import global_context

    cfg = autopilot_cfg()
    und = cfg["underlying"]
    live = (not force_paper and cfg.get("live") and settings()["mode"] == "live" and live_trading_allowed())
    say = lambda t, m: print(f"[{t.astimezone(IST):%H:%M:%S}] {m}", flush=True)
    now = dt.datetime.now(IST)
    if now.weekday() >= 5 or now.time() >= CLOSE:
        print("Indian market is closed today / for the day. Try:  kavach autotrade --replay YYYY-MM-DD")
        return
    master = scrip_master()
    if live:
        ok, msg = edge_ok(cfg, master)
        say(now, ("EDGE OK - " if ok else "NO PROVEN EDGE - ") + msg)
        if cfg.get("require_edge_for_live", True) and not ok:
            notify("AUTOPILOT: switched to PAPER", f"Live trading refused - {msg}")
            live = False
    mode = "LIVE (Angel One - REAL MONEY)" if live else "PAPER (simulated, live prices)"
    keep_awake(True)
    notify("AUTOPILOT STARTED", f"{und} options · {mode} · capital ₹{cfg['capital']:,.0f}")

    # world markets + news: bias/veto, refreshed hourly (cached, few tokens)
    macro = global_context("IN")["score"]
    news = news_sentiment(und, get_news(und))
    iv_holder = {"iv": 0.15, "t": 0.0}

    def iv_now():
        if time.time() - iv_holder["t"] > 300:
            try:
                iv_holder["iv"] = float(yf.Ticker("^INDIAVIX").fast_info["last_price"]) / 100
                iv_holder["t"] = time.time()
            except Exception:
                pass
        return iv_holder["iv"]

    executor = AngelExecutor(cfg) if live else JournalPaperExecutor()
    pricer = (lambda c, s, t: executor.ltp(c)) if live else (lambda c, s, t: model_premium(c, s, t, iv_now(), cfg["risk_free"]))
    eng = DayEngine(cfg, master, pricer, executor, say, macro=macro, news=news.get("score", 0),
                    news_conf=news.get("confidence", 0))
    say(now, f"{mode} | world markets {macro:+.2f} | news {eng.news:+.2f} ({news.get('source')})")

    # resume a position held overnight
    held = journal.state_get(STATE_KEY)
    if held:
        c = Contract(**{**held["contract"], "expiry": dt.date.fromisoformat(held["contract"]["expiry"])})
        from .autotrader import Position
        eng.pos = Position(c, held["lots"], held["entry"], held["stop"], held["target"],
                           dt.datetime.fromisoformat(held["entry_time"]), held["entry"], held.get("trade_id"))
        journal.state_set(STATE_KEY, None)
        say(now, f"resumed overnight position {c.symbol} - stop {eng.pos.stop}, target {eng.pos.target}")

    # warm-up with the previous sessions' candles
    hist = yf.Ticker(UNDERLYING_YAHOO.get(und, und)).history(period="5d", interval="5m").dropna()
    to_bar = lambda ts, r: {"time": ts.to_pydatetime().astimezone(IST), "open": float(r.Open),
                            "high": float(r.High), "low": float(r.Low), "close": float(r.Close)}
    eng.bars = [to_bar(ts, r) for ts, r in hist.iterrows() if ts.date() < now.date()][-30:]
    seen = set()
    fails, last_news = 0, time.time()
    sq = hm(cfg["square_off"])
    while True:
        now = dt.datetime.now(IST)
        if now.time() < OPEN:
            time.sleep(20)
            continue
        try:
            if journal.state_get("halted"):
                say(now, "SAFETY HALT active - Autopilot will not trade. Run: kavach resume")
                break
            df = yf.Ticker(UNDERLYING_YAHOO.get(und, und)).history(period="1d", interval="5m").dropna()
            for ts, r in df.iterrows():
                b = to_bar(ts, r)
                if b["time"] in seen or b["time"] + dt.timedelta(minutes=5) > now:
                    continue          # skip the candle that is still forming
                seen.add(b["time"])
                eng.on_bar_close(b)
            spot = live_price(und)
            if eng.pos and hasattr(executor, "poll"):
                broker_fill = executor.poll(eng.pos)
                if broker_fill:          # the broker already sold it: book only, never sell again
                    eng.record_exit(broker_fill, "stop-loss executed at broker", now)
            eng.on_prices(spot, spot, spot, now)
            if time.time() - last_news > 3600:
                n = news_sentiment(und, get_news(und))
                eng.news, eng.news_conf, last_news = n.get("score", 0), n.get("confidence", 0), time.time()
            fails = 0
        except Exception as e:
            fails += 1
            say(now, f"data/broker problem ({fails}): {str(e)[:120]}")
            if fails == 3:
                notify("AUTOPILOT: connection problem",
                       f"{e}\n" + ("Your position is still protected by the stop-loss at Angel One." if live
                                   else "Paper mode - nothing at risk."))
        if now.time() >= sq:
            held_over = eng.end_of_day(live_price(und), now)
            if held_over and eng.pos:
                p = eng.pos
                journal.state_set(STATE_KEY, {"contract": {**p.contract.__dict__, "expiry": p.contract.expiry.isoformat()},
                                              "lots": p.lots, "entry": p.entry, "stop": p.stop, "target": p.target,
                                              "entry_time": p.entry_time.isoformat(), "trade_id": p.trade_id})
            break
        time.sleep(20)
    keep_awake(False)
    summary = (f"{eng.trades} trade(s), day P&L ₹{eng.pnl:,.0f}"
               + (f" · stopped early: {eng.halted}" if eng.halted else "")
               + (" · 1 position held overnight" if journal.state_get(STATE_KEY) else ""))
    notify("AUTOPILOT DAY DONE", summary)
    say(dt.datetime.now(IST), summary)
