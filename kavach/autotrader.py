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
UNDERLYING_YAHOO = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "FINNIFTY": "NIFTY_FIN_SERVICE.NS"}
VOLUME_PROXY = {"NIFTY": "NIFTYBEES.NS", "BANKNIFTY": "BANKBEES.NS"}   # index has no volume of its own

DEFAULTS = {
    "underlying": "NIFTY", "capital": 500000, "risk_per_trade_pct": 1.0, "max_premium_pct": 20.0,
    "max_trades_per_day": 3, "max_losses_per_day": 2, "daily_loss_pct": 2.0, "cooldown_min": 15,
    "opening_range_min": 30, "entry_start": "09:30", "entry_end": "14:30", "square_off": "15:15",
    "min_confirmations": 2, "strike_offset": -1, "min_days_to_expiry": 1,      # -1 = one strike in the money
    "stop_loss_pct": 25, "target_pct": 50, "trail_trigger_pct": 30, "trail_gap_pct": 20,
    "allow_overnight": True, "overnight_min_profit_pct": 20, "overnight_min_news": 0.5,
    "overnight_min_confidence": 0.6, "overnight_min_dte": 2,
    "slippage_pct": 1.0, "risk_free": 0.065, "require_edge_for_live": True, "min_backtest_trades": 30, "min_backtest_expectancy_r": 0.10,
}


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
    """Read expiry pattern, strike step and lot size from the REAL instrument list."""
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


def synthetic_contract(rules: dict, underlying: str, spot: float, kind: str, day: dt.date,
                       min_days: int = 1, strike_offset: int = 0) -> Contract:
    """For REPLAY of past days only: the contract that existed then (exchange holidays ignored)."""
    step = rules["step"]
    k = round(spot / step) * step + (-1 if kind == "CE" else 1) * (-strike_offset) * step
    exp = historical_expiry(day, rules, min_days)
    return Contract(f"{underlying}{exp:%d%b%y}{int(k)}{kind}".upper(), "", exp, float(k), kind, rules["lot"])


def model_premium(c: Contract, spot: float, now: dt.datetime, iv: float, r: float = 0.065) -> float:
    """Black-Scholes premium (paper trading and replay). Expiry at 15:30 exchange time."""
    exp = dt.datetime.combine(c.expiry, dt.time(15, 30), tzinfo=IST)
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


def score_setup(bars: list[dict], or_high: float, or_low: float, vol_ratio: float | None,
                macro: float, news: float, news_conf: float, min_conf: int) -> Setup:
    """Deep analysis of the just-closed 5-min candle. Trigger + trend are required, then at least
    `min_conf` confirmations (momentum, pattern, volume, world markets). Strong news or world
    markets AGAINST the trade veto it. Pure function (tested)."""
    if len(bars) < 22:
        return Setup(None, 0, ["warming up"])
    closes = [b["close"] for b in bars]
    c, prev = closes[-1], closes[-2]
    e9, e21 = ind.ema(closes, 9)[-1], ind.ema(closes, 21)[-1]
    rsi = ind.rsi(closes, 14) or 50
    pats = candle_patterns(bars)
    for side, trig, trend, mom, pset, msign in (
        ("CE", prev <= or_high < c, e9 > e21 and c > e21, 55 <= rsi <= 78, BULL_PATTERNS, 1),
        ("PE", prev >= or_low > c, e9 < e21 and c < e21, 22 <= rsi <= 45, BEAR_PATTERNS, -1),
    ):
        if not trig:
            continue
        reasons = [f"broke opening range {'high' if side == 'CE' else 'low'} "
                   f"{or_high if side == 'CE' else or_low:.1f}"]
        if not trend:
            return Setup(None, 20, reasons + ["trend (EMA 9/21) does not agree - skip"])
        reasons.append(f"trend EMA9 {e9:.1f} {'>' if side == 'CE' else '<'} EMA21 {e21:.1f}")
        conf = 0
        if mom:
            conf += 1; reasons.append(f"momentum RSI {rsi:.0f}")
        hits = [p for p in pats if p in pset]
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
        score = 50 + 12 * conf + (5 if rsi and 60 <= rsi <= 70 or 30 <= rsi <= 40 else 0)
        if conf < min_conf:
            return Setup(None, score, reasons + [f"only {conf} confirmation(s), need {min_conf} - skip"])
        return Setup(side, min(score, 100), reasons)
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


@dataclass
class DayEngine:
    """Shared by live, paper and replay. `pricer(contract, spot, now)` -> premium;
    `executor` has open(contract, lots, price, reason) -> (fill, trade_id) and
    close(position, price, reason) -> fill."""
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
    pos: Position | None = None
    trades: int = 0
    losses: int = 0
    pnl: float = 0.0
    last_exit: dt.datetime | None = None
    halted: str = ""
    results: list[dict] = field(default_factory=list)

    # ---------------------------------------------------------------- helpers
    def _todays(self):
        today = self.bars[-1]["time"].date()
        return [b for b in self.bars if b["time"].date() == today]

    def _vol_ratio(self, t):
        v = self.vols.get(t)
        hist = [self.vols[b["time"]] for b in self.bars[-21:-1] if self.vols.get(b["time"])]
        if not v or len(hist) < 10:
            return None
        return v / (sum(hist) / len(hist))

    # ---------------------------------------------------------------- per candle
    def on_bar_close(self, bar: dict):
        self.bars.append(bar)
        now = bar["time"] + dt.timedelta(minutes=5)
        n_or = max(1, self.cfg["opening_range_min"] // 5)
        n_today = len(self._todays())
        if n_today == n_or:
            hi, lo = self._opening_range_today()
            self.log(now, f"opening range set: high {hi:.1f} / low {lo:.1f}")
        if self.pos or self.halted or n_today <= n_or:
            return
        if not (hm(self.cfg["entry_start"]) <= now.time() <= hm(self.cfg["entry_end"])):
            return
        if self.last_exit and now - self.last_exit < dt.timedelta(minutes=self.cfg["cooldown_min"]):
            return
        hi, lo = self._opening_range_today()
        s = score_setup(self.bars, hi, lo, self._vol_ratio(bar["time"]), self.macro, self.news,
                        self.news_conf, self.cfg["min_confirmations"])
        if s.reasons and s.reasons != ["warming up"]:
            self.log(now, f"{'SIGNAL ' + s.side if s.side else 'no trade'} (score {s.score}): " + "; ".join(s.reasons))
        if s.side:
            self._enter(s, bar["close"], now)

    def _opening_range_today(self):
        n = max(1, self.cfg["opening_range_min"] // 5)
        first = self._todays()[:n]
        return max(b["high"] for b in first), min(b["low"] for b in first)

    def _enter(self, s: Setup, spot: float, now: dt.datetime):
        c = (self.chooser(spot, s.side, now.date()) if self.chooser else
             choose_contract(self.master, self.cfg["underlying"], spot, s.side, now.date(),
                             self.cfg["min_days_to_expiry"], self.cfg["strike_offset"]))
        if not c:
            self.log(now, "no suitable option contract found - skip")
            return
        prem = self.pricer(c, spot, now) * (1 + self.cfg["slippage_pct"] / 100)
        lots = lots_for(self.cfg["capital"], prem, c.lot, self.cfg)
        if lots < 1:
            self.log(now, f"{c.symbol} premium {prem:.2f} x lot {c.lot} is too large for the risk budget - skip")
            return
        fill, tid = self.executor.open(c, lots, prem, "; ".join(s.reasons))
        self.pos = Position(c, lots, fill, round(fill * (1 - self.cfg["stop_loss_pct"] / 100), 2),
                            round(fill * (1 + self.cfg["target_pct"] / 100), 2), now, peak=fill, trade_id=tid)
        self.trades += 1
        self.log(now, f"BUY {lots} lot(s) {c.symbol} ({self.pos.qty} qty) @ {fill:.2f} | "
                      f"SL {self.pos.stop:.2f} | target {self.pos.target:.2f} | max loss "
                      f"₹{(fill - self.pos.stop) * self.pos.qty:,.0f}")

    # ---------------------------------------------------------------- per tick / intrabar
    def on_prices(self, spot_worst: float, spot_best: float, spot_now: float, now: dt.datetime):
        """Manage the open position. For replay, worst/best are the candle's extremes (stop is
        assumed to hit first - pessimistic). Live: all three are the same live price."""
        p = self.pos
        if not p:
            return
        worst = self.pricer(p.contract, spot_worst, now)
        best = self.pricer(p.contract, spot_best, now)
        if worst <= p.stop:
            return self._exit(p.stop, "stop-loss" if p.stop < p.entry else "trailing stop", now)
        if best >= p.target:
            return self._exit(p.target, "target", now)
        p.peak = max(p.peak, best)
        gain = (p.peak - p.entry) / p.entry * 100
        if gain >= self.cfg["trail_trigger_pct"]:
            new_stop = round(max(p.entry, p.peak * (1 - self.cfg["trail_gap_pct"] / 100)), 2)
            if new_stop > p.stop:          # both rounded, so an unchanged stop isn't re-announced
                p.stop = new_stop
                self.log(now, f"trailing stop raised to {p.stop:.2f} (peak {p.peak:.2f})")
                getattr(self.executor, "move_stop", lambda *a: None)(p)

    def _exit(self, price: float, reason: str, now: dt.datetime):
        """Sell through the executor, then book it."""
        fill = self.executor.close(self.pos, price * (1 - self.cfg["slippage_pct"] / 100), reason)
        self.record_exit(fill, reason, now)

    def record_exit(self, fill: float, reason: str, now: dt.datetime):
        """Book an exit that ALREADY happened (e.g. the broker's stop-loss order executed).
        Never sends an order - selling again would leave a naked short."""
        p = self.pos
        pnl = (fill - p.entry) * p.qty
        self.pnl += pnl
        self.losses += pnl < 0
        self.last_exit = now
        self.results.append({"symbol": p.contract.symbol, "entry_time": p.entry_time, "exit_time": now,
                             "entry": p.entry, "exit": fill, "qty": p.qty, "pnl": pnl, "reason": reason,
                             "risk": (p.entry - p.entry * (1 - self.cfg["stop_loss_pct"] / 100)) * p.qty})
        self.log(now, f"SELL {p.contract.symbol} @ {fill:.2f} ({reason}) P&L ₹{pnl:,.0f} | day ₹{self.pnl:,.0f}")
        self.pos = None
        cap = self.cfg["capital"]
        if self.trades >= self.cfg["max_trades_per_day"]:
            self.halted = f"max {self.cfg['max_trades_per_day']} trades reached"
        elif self.losses >= self.cfg["max_losses_per_day"]:
            self.halted = f"{self.losses} losing trades - done for today"
        elif self.pnl <= -cap * self.cfg["daily_loss_pct"] / 100:
            self.halted = f"daily loss limit {self.cfg['daily_loss_pct']}% reached"
        if self.halted:
            self.log(now, "STOP for the day: " + self.halted)

    # ---------------------------------------------------------------- end of day
    def end_of_day(self, spot: float, now: dt.datetime) -> bool:
        """Returns True if a position is being held overnight."""
        p = self.pos
        if not p:
            return False
        px = self.pricer(p.contract, spot, now)
        profit = (px - p.entry) / p.entry * 100
        dte = (p.contract.expiry - now.date()).days
        hold, why = should_hold_overnight(profit, dte, self.news, self.news_conf, self.macro,
                                          p.contract.kind, self.cfg)
        self.log(now, why)
        if hold:
            p.stop = max(p.stop, p.entry)
            getattr(self.executor, "move_stop", lambda *a: None)(p)
            return True
        self._exit(px, "end-of-day square-off", now)
        return False


# =============================================================================== data for replay/backtest
def load_history(underlying: str, days: str = "60d"):
    """5-min candles (exchange time) for the underlying + volume proxy + daily India VIX."""
    import yfinance as yf
    df = yf.Ticker(UNDERLYING_YAHOO.get(underlying, underlying)).history(period=days, interval="5m")
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    bars = [{"time": ts.to_pydatetime().astimezone(IST), "open": float(r.Open), "high": float(r.High),
             "low": float(r.Low), "close": float(r.Close)} for ts, r in df.iterrows()]
    vols = {}
    proxy = VOLUME_PROXY.get(underlying)
    if proxy:
        try:
            v = yf.Ticker(proxy).history(period=days, interval="5m")
            vols = {ts.to_pydatetime().astimezone(IST): float(x) for ts, x in v["Volume"].items() if x}
        except Exception:
            pass
    vix = {}
    try:
        vd = yf.Ticker("^INDIAVIX").history(period="1y", interval="1d")
        vix = {ts.date(): float(x) for ts, x in vd["Close"].items()}
    except Exception:
        pass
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
    history = [b for b in bars if b["time"].date() < day][-30:]       # indicator warm-up
    eng.bars = list(history)
    eng.vols = vols
    sq = hm(cfg["square_off"])
    for b in [b for b in bars if b["time"].date() == day]:
        close_t = b["time"] + dt.timedelta(minutes=5)
        if eng.pos:
            ce = eng.pos.contract.kind == "CE"
            eng.on_prices(b["low"] if ce else b["high"], b["high"] if ce else b["low"], b["close"], close_t)
        if close_t.time() >= sq:
            eng.end_of_day(b["close"], close_t)
            break
        eng.on_bar_close(b)
    else:
        if eng.pos:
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
