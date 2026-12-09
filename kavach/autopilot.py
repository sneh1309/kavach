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
from .autotrader import (IST, INDEX_LIKE, MARKETS, Contract, hv_iv, yahoo_symbol, DayEngine, PaperExecutor, backtest,
                         contract_rules, defaults_for, hm, load_history, proxy_volumes, market_for, model_premium,
                         synthetic_contract, snap_to_listed)
from .config import live_trading_allowed, settings
from .notify import notify

STATE_KEY = "autopilot_overnight"


def autopilot_cfg(underlying: str | None = None) -> dict:
    """Market defaults, then config.yaml: `autotrader:` (India) or `autotrader_us:` (US)."""
    india = settings().get("autotrader") or {}
    und = (underlying or india.get("underlying") or "NIFTY").upper()
    overlay = india if market_for(und) == "IN" else (settings().get("autotrader_us") or {})
    base = defaults_for(und)
    from .autotrader import PROFILES
    if und not in PROFILES:          # stocks use the stock profile (the settings they are tested with)
        from .universe import STOCK_PROFILE, qualified
        base = {**base, **STOCK_PROFILE}
        if und in qualified(market_for(und)):
            base.update({"no_edge": False,
                         "verdict": "passed the weekly universe test (edge, recent days and 3x slippage all positive)"})
        else:
            base.update({"no_edge": True,
                         "verdict": "has not passed the weekly universe test - PAPER only until it does"})
    return {**base, **{k: v for k, v in overlay.items() if k not in ("underlying", "underlyings")},
            "underlying": und}


def live_wanted(cfg: dict, force_paper: bool = False) -> bool:
    return bool(not force_paper and cfg.get("live") and settings()["mode"] == "live" and live_trading_allowed())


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
        self.sl_orders: dict = {}      # trade_id -> broker stop-loss order id (one per position)

    def sl_ref(self, trade_id):
        return self.sl_orders.get(trade_id)

    def restore_sl(self, trade_id, ref) -> None:
        self.sl_orders[trade_id] = ref

    def verify(self, c: Contract) -> tuple[bool, str]:
        """Before every buy: the contract must be in Angel's instrument list (token), and its live market
        depth (official getMarketData FULL) must show a bid and an ask no wider apart than max_spread_pct.
        If Angel returns no depth for it, fall back to last price > 0 and say the spread was unchecked."""
        from .angelone import _best, _call
        from .autotrader import quote_ok
        if not c.token:
            return False, "no Angel One instrument token - not a listed contract"
        try:
            resp = _call(self.api.getMarketData, "FULL", {c.exchange: [str(c.token)]})
            fetched = ((resp or {}).get("data") or {}).get("fetched") or []
            q = next((x for x in fetched if str(x.get("symbolToken")) == str(c.token)), None)
        except Exception as e:
            q, why = None, str(e)
        else:
            why = "no market depth returned"
        if q is not None and q.get("depth") is not None:
            return quote_ok(_best(q["depth"], "buy"), _best(q["depth"], "sell"), self.cfg.get("max_spread_pct", 25.0))
        try:
            px = self.ltp(c)
        except Exception as e:
            return False, f"Angel One quote failed: {e}"
        if px <= 0:
            return False, "no last price - contract not trading"
        return True, f"last price {px} (spread unchecked: {why})"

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
        sl = self._order(c, "SELL", qty, round(stop * 0.95, 1), variety="STOPLOSS",
                         ordertype="STOPLOSS_LIMIT", trigger=stop)
        tid = journal.log_trade("live", c.symbol, "buy", qty, "option_intraday",
                                {"contract": c.__dict__, "entry": fill, "reason": reason,
                                 "sl_order": sl}, "submitted", oid)
        self.sl_orders[tid] = sl
        return fill, tid

    def poll(self, p) -> float | None:
        """If the broker's stop-loss already executed, return its fill price."""
        sl = self.sl_orders.get(p.trade_id)
        if not sl:
            return None
        o = self._status(sl)
        if str(o.get("status", "")).lower() == "complete":
            self.sl_orders.pop(p.trade_id, None)
            fill = float(o.get("averageprice") or p.stop)
            if p.trade_id:
                journal.update_detail(p.trade_id, {"contract": p.contract.__dict__, "entry": p.entry,
                                                   "exit_price": fill, "reason": "stop-loss at broker"})
                journal.mark_closed(p.trade_id, f"stop-loss executed at broker @ {fill:.2f}")
            return fill
        return None

    def move_stop(self, p) -> None:
        from .angelone import _call
        sl = self.sl_orders.get(p.trade_id)
        if not sl:
            return
        _call(self.api.modifyOrder, {"variety": "STOPLOSS", "orderid": sl, "ordertype": "STOPLOSS_LIMIT",
                                     "producttype": self.product, "duration": "DAY",
                                     "price": f"{p.stop * 0.95:.1f}", "triggerprice": f"{p.stop:.1f}",
                                     "quantity": str(p.qty), "tradingsymbol": p.contract.symbol,
                                     "symboltoken": p.contract.token, "exchange": p.contract.exchange})

    def close(self, p, price, reason):
        from .angelone import _call
        sl = self.sl_orders.pop(p.trade_id, None)
        if sl:
            _call(self.api.cancelOrder, sl, "STOPLOSS")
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
def group_members(market: str = "IN") -> list[str]:
    """Underlyings trading side by side today: the auto-picker's choice, else config
    `autotrader.underlyings` (India)."""
    picked = journal.state_get(f"autopilot_group:{market}:{dt.datetime.now(MARKETS[market]['tz']).date().isoformat()}")
    if picked:
        return list(picked)
    if market != "IN":
        return []
    a = settings().get("autotrader") or {}
    return [u.upper() for u in (a.get("underlyings") or [a.get("underlying") or "NIFTY"])]


def shared_group(members: list[str], und: str, day: dt.date):
    """Each index's session writes only its own key (no write races) and reads everyone's."""
    def group(own: dict) -> list[dict]:
        journal.state_set(f"autopilot_live:{day.isoformat()}:{und}", own)
        return [journal.state_get(f"autopilot_live:{day.isoformat()}:{m}") or {"pnl": 0, "open_risk": 0}
                for m in members]
    return group


def run_group(force_paper: bool = False) -> None:
    """`kavach autotrade` with several underlyings: one session per index, side by side."""
    import subprocess
    import sys
    from .config import DATA_DIR
    members = group_members("IN")
    day = dt.datetime.now(IST).date().isoformat()
    (DATA_DIR / "sessions").mkdir(parents=True, exist_ok=True)
    procs = []
    for u in members:
        log = DATA_DIR / "sessions" / f"IN-{u}-{day}.log"
        cmd = [sys.executable, "-m", "kavach", "autotrade", "--underlying", u] + (["--paper"] if force_paper else [])
        f = open(log, "a", encoding="utf-8")
        procs.append((u, subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT,
                                          env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
                                          creationflags=0x08000000 if sys.platform == "win32" else 0), f, log))
        print(f"{u}: started - log {log}")
    print("Both sessions run until the close. Watch them in `kavach dashboard`.")
    for u, p, f, log in procs:
        p.wait()
        f.close()
        print(f"{u}: finished (exit {p.returncode})")


def underlying_price(und: str, bars: list[dict], fetch=None, now: dt.datetime | None = None,
                     max_age_min: int = 15) -> float:
    """Spot price of the UNDERLYING on its own exchange. Uses the exchange symbol (INFY -> INFY.NS,
    NIFTY -> ^NSEI): a bare "INFY" is the US-listed ADR in dollars, a bare "ZYDUSLIFE" has no data.
    If the quote fails, the last closed 5-min candle is used when it is recent, so stops, targets
    and the square-off still work; otherwise the error is raised."""
    if fetch is None:
        from .data import live_price as fetch
    try:
        px = float(fetch(yahoo_symbol(und)))
        if px > 0:
            return px
        raise RuntimeError("zero price")
    except Exception:
        if bars:
            last = bars[-1]
            age = ((now or dt.datetime.now(last["time"].tzinfo)) - last["time"]).total_seconds() / 60
            if age <= max_age_min:
                return float(last["close"])
        raise


def listed_chain(und: str, max_spread_pct: float = 25.0) -> dict:
    """The option expiries and strikes the exchange really lists today (Yahoo), with their quotes.
    `strikes(e, kind)` prefers strikes quoting a live, tight market (so the picker lands on a contract that
    actually trades); when Yahoo shows no quotes at all it returns every listed strike. `verify(c)` is the
    paper twin of the broker's pre-buy check. Any data error -> empty chain; snap_to_listed then keeps the
    rule-built contract and verify lets it through (marked unchecked)."""
    from .autotrader import quote_ok
    empty = {"expiries": [], "strikes": lambda e, kind, liquid=True: [], "verify": lambda c: (True, "chain unavailable - unchecked")}
    try:
        import yfinance as yf
        t = yf.Ticker(yahoo_symbol(und))
        expiries = [dt.date.fromisoformat(e) for e in t.options]
    except Exception:
        return empty
    cache: dict = {}

    def rows(e, kind):
        if (e, kind) not in cache:
            try:
                ch = t.option_chain(e.isoformat())
                df = ch.calls if kind == "CE" else ch.puts
                cache[(e, kind)] = {float(r.strike): (float(r.bid or 0), float(r.ask or 0)) for r in df.itertuples()}
            except Exception:
                cache[(e, kind)] = {}
        return cache[(e, kind)]

    def strikes(e, kind, liquid=True):
        q = rows(e, kind)
        if not liquid or not any(b > 0 and a > 0 for b, a in q.values()):
            return sorted(q)                                   # no quotes (data gap): every listed strike
        return sorted(k for k, (b, a) in q.items() if quote_ok(b, a, max_spread_pct)[0])

    def verify(c):
        q = rows(c.expiry, c.kind)
        if not q:
            if expiries and c.expiry not in expiries:
                return False, f"{c.expiry} is not a listed expiry"
            return True, "chain unavailable - unchecked"
        if c.strike not in q:
            return False, f"strike {c.strike} is not listed for {c.expiry}"
        if not any(b > 0 and a > 0 for b, a in q.values()):
            return True, "listed (Yahoo shows no quotes right now - unchecked)"
        return quote_ok(*q[c.strike], max_spread_pct)
    return {"expiries": expiries, "strikes": strikes, "verify": verify}


def pos_to_dict(p, executor=None) -> dict:
    return {"contract": {**p.contract.__dict__, "expiry": p.contract.expiry.isoformat()},
            "lots": p.lots, "entry": p.entry, "stop": p.stop, "target": p.target,
            "entry_time": p.entry_time.isoformat(), "peak": p.peak, "trade_id": p.trade_id,
            "sl_order": getattr(executor, "sl_ref", lambda t: None)(p.trade_id) if executor else None}


def pos_from_dict(h: dict):
    from .autotrader import Position
    c = Contract(**{**h["contract"], "expiry": dt.date.fromisoformat(h["contract"]["expiry"])})
    return Position(c, h["lots"], h["entry"], h["stop"], h["target"],
                    dt.datetime.fromisoformat(h["entry_time"]), h.get("peak") or h["entry"], h.get("trade_id"))


def intraday_key(market: str, und: str, day: dt.date) -> str:
    return f"autopilot_intraday:{market}:{day.isoformat()}:{und}"


def snapshot(eng, executor=None) -> dict:
    """Everything a same-day restart needs: open positions AND today's realised P&L / trade count /
    halt, so a crash + restart can neither forget a position nor reset the daily loss limit."""
    return {"positions": [pos_to_dict(p, executor) for p in eng.positions], "pnl": eng.pnl,
            "trades": eng.trades, "losses": eng.losses, "halted": eng.halted,
            "last_exit": eng.last_exit.isoformat() if eng.last_exit else None}


def restore(eng, snap: dict, executor=None) -> int:
    """Put a same-day snapshot back into a fresh engine. Returns how many positions came back."""
    eng.pnl, eng.trades, eng.losses = snap.get("pnl", 0.0), snap.get("trades", 0), snap.get("losses", 0)
    eng.halted = snap.get("halted", "")
    eng.last_exit = dt.datetime.fromisoformat(snap["last_exit"]) if snap.get("last_exit") else None
    for h in snap.get("positions", []):
        p = pos_from_dict(h)
        eng.positions.append(p)
        if h.get("sl_order") and executor is not None and hasattr(executor, "restore_sl"):
            executor.restore_sl(p.trade_id, h["sl_order"])
    return len(snap.get("positions", []))


def session_events_path(market: str, und: str, day: dt.date):
    from .config import DATA_DIR
    d = DATA_DIR / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{market}-{und}-{day.isoformat()}.events.jsonl"


def heartbeat(events_path) -> None:
    """Proof of life for the dashboard: touched every loop (about every 20 s)."""
    try:
        events_path.with_suffix(".alive").write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def session_status(market: str, und: str, day: dt.date, now: float | None = None) -> str:
    """not started / running / day done / stopped (no heartbeat for 2 minutes, day not finished)."""
    ev = read_events(market, und, day)
    if not ev:
        return "not started"
    if any(e["msg"].startswith(f"{und}:") and "day P&L" in e["msg"] for e in ev):
        return "day done"
    alive = session_events_path(market, und, day).with_suffix(".alive")
    try:
        last = float(alive.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = ev[-1]["t"]
    return "running" if (now or time.time()) - last < 120 else "stopped"


def read_events(market: str, und: str, day: dt.date) -> list[dict]:
    """Decisions logged by today's session, each tagged buy / sell / signal / skip / info."""
    p = session_events_path(market, und, day)
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = e.get("msg", "")
        e["kind"] = ("buy" if m.startswith("BUY ") else "sell" if m.startswith("SELL ") else
                     "signal" if m.startswith("SIGNAL ") else
                     "skip" if m.startswith("no trade") or " skip" in m else "info")
        out.append(e)
    return out


def run_session(force_paper: bool = False, underlying: str | None = None) -> None:
    import yfinance as yf
    from .angelone import scrip_master
    from .data import get_news
    from .llm import news_sentiment
    from .markets import global_context

    cfg = autopilot_cfg(underlying)
    und = cfg["underlying"]
    market = market_for(und)
    prof = MARKETS[market]
    TZ, OPEN, CLOSE = prof["tz"], hm(prof["open"]), hm(prof["close"])
    cur = prof["currency"]
    live = live_wanted(cfg, force_paper)
    if cfg.get("no_edge"):
        print(f"WARNING: {und}: {cfg.get('verdict')}. Running on PAPER only.")
        live = False
    use_ibkr = market == "US" and cfg.get("broker") == "ibkr"
    if live and market == "US" and not use_ibkr:
        print("US live options run through Interactive Brokers: set autotrader_us.broker: ibkr. Running paper.")
        live = False
    ibkr_paper = use_ibkr and not live and bool(cfg.get("use_ibkr_paper"))
    events = session_events_path(market, und, dt.datetime.now(TZ).date())

    def say(t, m):
        print(f"[{t.astimezone(TZ):%H:%M:%S}] {m}", flush=True)
        try:                                   # for the dashboard's live Autopilot panel; never breaks trading
            with open(events, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": int(t.timestamp()), "msg": m}) + "\n")
        except OSError:
            pass
    now = dt.datetime.now(TZ)
    if now.weekday() >= 5 or now.time() >= CLOSE:
        print(f"{'US' if market == 'US' else 'Indian'} market is closed for the day. "
              f"Try:  kavach autotrade --replay YYYY-MM-DD")
        return
    master = scrip_master() if market == "IN" else []
    if live:
        ok, msg = edge_ok(cfg, master)
        say(now, ("EDGE OK - " if ok else "NO PROVEN EDGE - ") + msg)
        if cfg.get("require_edge_for_live", True) and not ok:
            notify("AUTOPILOT: switched to PAPER", f"Live trading refused - {msg}")
            live = False
    from .universe import account_capital
    balance, balance_src = account_capital(market, live or ibkr_paper, cfg)
    cfg = {**cfg, "capital": balance}          # size every trade from the account as it is TODAY
    say(now, f"account: {cur}{balance:,.0f} ({balance_src}) - risk per trade "
             f"{cur}{balance * cfg['risk_per_trade_pct'] / 100:,.0f}, daily loss limit "
             f"{cur}{balance * cfg['daily_loss_pct'] / 100:,.0f}")
    mode = (("LIVE (Interactive Brokers - REAL MONEY)" if use_ibkr else "LIVE (Angel One - REAL MONEY)") if live
            else "IBKR PAPER ACCOUNT (real IBKR order handling, no money)" if ibkr_paper
            else "PAPER (simulated, live prices)")
    keep_awake(True)
    notify("AUTOPILOT STARTED", f"{und} options · {mode} · capital {cur}{cfg['capital']:,.0f}")

    # world markets + news: bias/veto, refreshed hourly (cached, few tokens)
    macro = global_context(market)["score"]
    news = news_sentiment(und, get_news(und))
    iv_holder = {"iv": 0.15, "t": 0.0}
    stock_closes = []
    if und not in INDEX_LIKE:                  # single stock: its own volatility, not the index VIX
        try:
            stock_closes = [float(x) for x in yf.Ticker(yahoo_symbol(und)).history(period="3mo")["Close"]]
        except Exception:
            pass

    def iv_now():
        if time.time() - iv_holder["t"] > 300:
            try:
                v = float(yf.Ticker(prof["vix"]).fast_info["last_price"])
                iv_holder["iv"] = (hv_iv(stock_closes, v) if stock_closes else v) / 100
                iv_holder["t"] = time.time()
            except Exception:
                pass
        return iv_holder["iv"]

    if use_ibkr and (live or ibkr_paper):
        from .ibkr_exec import IBKRExecutor
        executor = IBKRExecutor(cfg)
    else:
        executor = AngelExecutor(cfg) if live else JournalPaperExecutor()
    pricer = (lambda c, s, t: executor.ltp(c)) if (live or ibkr_paper) else (lambda c, s, t: model_premium(c, s, t, iv_now(), cfg["risk_free"]))
    chooser = None
    if market == "US":       # US contracts are built from the exchange's rules (daily expiries, $1 strikes)
        rules = contract_rules([], und)
        chain = listed_chain(und, cfg.get("max_spread_pct", 25.0))
        if not getattr(executor, "verify", None):            # paper: same pre-buy check, from Yahoo's chain
            executor.verify = chain["verify"]

        def chooser(spot, kind, d):
            """Real listed contract: the nearest near-the-money strike that is quoting a tight market; if none
            is, the nearest listed one (the pre-buy check then skips it and says why)."""
            raw = synthetic_contract(rules, und, spot, kind, d, cfg["min_days_to_expiry"], cfg["strike_offset"])
            c = snap_to_listed(raw, und, chain["expiries"], lambda e: chain["strikes"](e, kind))
            listed = chain["strikes"](c.expiry, kind, liquid=False)
            if listed and c.strike not in listed:
                c = snap_to_listed(raw, und, chain["expiries"], lambda e: chain["strikes"](e, kind, liquid=False))
            return c
    eng = DayEngine(cfg, master, pricer, executor, say, chooser=chooser, macro=macro,
                    news=news.get("score", 0), news_conf=news.get("confidence", 0))
    members = group_members(market)
    if und in members and len(members) > 1:
        eng.group = shared_group(members, und, dt.datetime.now(TZ).date())
        say(now, f"trading together with {', '.join(m for m in members if m != und)}: ONE shared daily loss "
                 f"limit ({cfg['daily_loss_pct']}%) and open-risk cap ({cfg['max_open_risk_pct']}%) across all")
    say(now, f"{mode} | world markets {macro:+.2f} | news {eng.news:+.2f} ({news.get('source')})")
    say(now, f"{und} research verdict: {cfg.get('verdict', '-')}")

    # resume a position held overnight
    state_key = f"{STATE_KEY}:{und}"
    today_key = intraday_key(market, und, dt.datetime.now(TZ).date())
    snap = journal.state_get(today_key)
    if snap:            # restarted the same day (crash, PC restart, window closed): carry on exactly
        n = restore(eng, snap, executor)
        say(now, f"RESTARTED mid-day: {n} open position(s) restored, today's P&L {cur}{eng.pnl:,.0f}, "
                 f"{eng.trades} trade(s) so far" + (f", halted: {eng.halted}" if eng.halted else ""))
        if n or eng.trades:
            notify("AUTOPILOT RESTARTED", f"{und}: {n} open position(s) restored, day P&L {cur}{eng.pnl:,.0f}")
    else:
        for h in journal.state_get(state_key) or []:
            p = pos_from_dict(h)
            eng.positions.append(p)
            if h.get("sl_order") and hasattr(executor, "restore_sl"):
                executor.restore_sl(p.trade_id, h["sl_order"])
            say(now, f"resumed overnight position {p.contract.symbol} - stop {p.stop}, target {p.target}")
    journal.state_set(state_key, None)
    last_snap = json.dumps(snapshot(eng, executor), default=str)

    # warm-up with the previous sessions' candles
    hist = yf.Ticker(yahoo_symbol(und)).history(period="5d", interval="5m").dropna()
    to_bar = lambda ts, r: {"time": ts.to_pydatetime().astimezone(TZ), "open": float(r.Open),
                            "high": float(r.High), "low": float(r.Low), "close": float(r.Close)}
    eng.bars = [to_bar(ts, r) for ts, r in hist.iterrows() if ts.date() < now.date()][-cfg.get("warmup_bars", 80):]
    eng.vols = proxy_volumes(und, "5d", TZ)       # same volume source as the backtests
    seen = set()
    started = dt.datetime.now(TZ)
    fails, last_news = 0, time.time()
    sq = hm(cfg["square_off"])
    while True:
        now = dt.datetime.now(TZ)
        if now.time() < OPEN:
            time.sleep(20)
            continue
        try:
            if journal.state_get("halted"):
                say(now, "SAFETY HALT active - Autopilot will not trade. Run: kavach resume")
                break
            df = yf.Ticker(yahoo_symbol(und)).history(period="1d", interval="5m").dropna()
            fresh = [to_bar(ts, r) for ts, r in df.iterrows()]
            if any(b["time"] not in seen and b["time"].date() == now.date()
                   and b["time"] + dt.timedelta(minutes=5) <= now for b in fresh):
                eng.vols.update(proxy_volumes(und, "1d", TZ))   # refresh only when a new candle closed
            for ts, r in df.iterrows():
                b = to_bar(ts, r)
                if b["time"].date() != now.date():
                    continue          # before the open, Yahoo's "1d" still returns yesterday's candles
                if b["time"] in seen or b["time"] + dt.timedelta(minutes=5) > now:
                    continue          # skip the candle that is still forming
                seen.add(b["time"])
                if b["time"] + dt.timedelta(minutes=5) <= started:
                    eng.bars.append(b)    # closed before we started: context only, never a stale trade
                    continue
                eng.on_bar_close(b)
            spot = underlying_price(und, eng.bars, now=now)
            if hasattr(executor, "poll"):
                for p in list(eng.positions):
                    broker_fill = executor.poll(p)
                    if broker_fill:      # the broker already sold it: book only, never sell again
                        eng.record_exit(p, broker_fill, "stop-loss executed at broker", now)
            eng.on_prices(spot, spot, spot, now)
            if time.time() - last_news > 3600:
                n = news_sentiment(und, get_news(und))
                eng.news, eng.news_conf, last_news = n.get("score", 0), n.get("confidence", 0), time.time()
            cur_snap = json.dumps(snapshot(eng, executor), default=str)
            if cur_snap != last_snap:            # save on every change (entry, exit, stop moved)
                journal.state_set(today_key, json.loads(cur_snap))
                last_snap = cur_snap
            fails = 0
            heartbeat(events)
        except Exception as e:
            fails += 1
            say(now, f"data/broker problem ({fails}): {str(e)[:120]}")
            if fails == 3:
                notify("AUTOPILOT: connection problem",
                       f"{e}\n" + ("Your position is still protected by the stop-loss at Angel One." if live
                                   else "Paper mode - nothing at risk."))
        if now.time() >= sq:
            try:
                eod_px = underlying_price(und, eng.bars, now=now, max_age_min=60)
            except Exception:                      # never skip the square-off: use the last candle
                eod_px = eng.bars[-1]["close"]
            if eng.end_of_day(eod_px, now) and eng.positions:
                journal.state_set(state_key, [pos_to_dict(p, executor) for p in eng.positions])
            journal.state_set(today_key, {**snapshot(eng, executor), "positions": [], "done": True})
            break
        time.sleep(20)
    keep_awake(False)
    summary = (f"{und}: {eng.trades} trade(s), day P&L {cur}{eng.pnl:,.0f}"
               + (f" · stopped early: {eng.halted}" if eng.halted else "")
               + (f" · {len(eng.positions)} position(s) held overnight" if eng.positions else ""))
    notify("AUTOPILOT DAY DONE", summary)
    say(dt.datetime.now(TZ), summary)
