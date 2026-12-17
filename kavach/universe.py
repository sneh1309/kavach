"""Auto-pick what to trade: your account balance, a tested universe, and today's movers.

    kavach universe [IN|US] [--refresh]     which stocks/indices have a tested edge (weekly, cached)
    kavach autotrade --auto [--market IN|US|ALL]
        1. reads your account balance (broker in live mode, the paper account otherwise)
        2. keeps only underlyings with a TESTED edge that your balance can afford at 1% risk
        3. after the opening range, ranks them by how much they are moving TODAY
           (gap, opening-range width, relative volume) and trades the top few side by side,
           sharing one daily loss limit and one open-risk cap

Why only a tested universe: "whatever is moving" alone is not an edge. Movers are where the
breakout setups work best, but a stock that has never shown an edge in backtests is not traded.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from .autotrader import (CANADA_DUAL, CLASSIC, INDEX_LIKE, MARKETS, PROFILES, US_ETFS, US_STOCKS, backtest, contract_rules,
                         defaults_for, hm, hv_iv, load_history, market_for, model_premium, synthetic_contract,
                         volume_symbol, yahoo_symbol)

IN_INDICES = ["NIFTY", "BANKNIFTY", "FINNIFTY"]


def candidates(market: str, master: list[dict] | None = None) -> list[str]:
    """Everything that can be traded with options: India = the indices + EVERY F&O stock on NSE
    (read from Angel One's instrument list, so it stays current; includes all Nifty 50 names).
    US = index ETFs + liquid US stocks + Canadian companies listed in New York."""
    if market == "US":
        return sorted(US_ETFS) + sorted(US_STOCKS)
    if master is None:
        from .angelone import scrip_master
        master = scrip_master()
    stocks = sorted({r["name"] for r in master if r.get("exch_seg") == "NFO" and r.get("instrumenttype") == "OPTSTK"})
    return IN_INDICES + stocks
# Single stocks: one clean breakout trade a day (what held up best on the US ETFs).
# Dec 2026 strategy study (paper, modelled premiums, the picker's real choices, US 53 days / IN 26 days,
# top-2 and top-5 movers, both halves): adding 30-min swing breakouts, an ADX >= 20 trend-strength gate
# (skips slow, choppy tape) and an 80% target beat the plain opening-range breakout in all four tests.
# VWAP, EMA50, strong-close, stricter volume and earlier cut-offs did not help. Re-check with the lab.
STOCK_PROFILE = {**CLASSIC, "triggers": ["orb", "swing"], "min_adx": 20, "target_pct": 80}
# PAPER-ONLY comparison mode (never traded): small 15% target + ADX >= 25. Wins more often but each
# win is small; in the Dec 2026 study it made far less than the stock profile. The daily lab replays
# every pick with both so the real-day numbers can be compared.
HIGH_WINRATE = {"min_adx": 25, "target_pct": 15}
# PAPER-ONLY comparison (never traded): TA-Lib's 61 candle patterns + bull/bear flags and cup-and-handle
# count as the pattern confirmation. Dec 2026 study: more total R in all four tests but WORSE in the
# first half of 3 of 4 and a bigger drawdown (US top-5: 20R vs 10R) - not adopted until real days agree.
# Not adopted at all (each cut profit in both markets): blocking entries > 1.5-2.5 ATR from EMA21,
# vetoing on reversal candles (hammer, morning star...), vetoing puts into a double bottom.
COMPARE_MODES = {"high_winrate": HIGH_WINRATE, "patterns": {"rich_patterns": True}}
QUALIFY = {"min_trades": 15, "min_r": 0.15, "max_age_days": 7}
# The edge test sizes from a large notional account, so it measures the SETUP (in R) and never
# skips a signal for being too big. Whether YOUR balance can afford a name is checked live.
RESEARCH_CAPITAL = 10_000_000
AFFORD_HEADROOM = 0.9      # pick a name only if 1 lot risks <= 90% of the per-trade limit


# ------------------------------------------------------------------------------ account balance
def paper_balance(market: str, base: float) -> float:
    """The paper account: starting capital plus every closed paper Autopilot trade in this market."""
    from . import journal
    pnl = 0.0
    for r in journal.all_trades(100000):
        p = r["plan"]
        if (r["mode"] == "paper" and r["kind"] == "option_intraday" and r["status"] == "closed"
                and p.get("exit_price") is not None
                and (p.get("contract") or {}).get("market", "IN") == market):
            pnl += (p["exit_price"] - p["entry"]) * r["qty"]
    return base + pnl


def account_capital(market: str, live: bool, cfg: dict) -> tuple[float, str]:
    """How much the Autopilot may size from: the REAL broker balance when live, the paper account
    otherwise. `max_capital` in config caps it (never size from more than that)."""
    base = float(cfg["capital"])
    try:
        if live and market == "IN":
            from .angelone import AngelOneBroker
            bal, src = float(AngelOneBroker().account().cash), "Angel One available cash"
        elif live and market == "US":     # live, or the IBKR paper account (its own balance)
            if cfg.get("broker") == "ibkr":
                from .brokers import IBKRBroker
                b = IBKRBroker(client_offset=99)
                try:
                    bal, src = float(b.account().equity), "Interactive Brokers net liquidation"
                finally:
                    b.ib.disconnect()
            else:
                from .brokers import get_broker
                bal, src = float(get_broker("SPY").account().equity), "US broker equity"
        else:
            bal, src = paper_balance(market, base), "paper account"
    except Exception as e:       # never trade on a guess: fall back to the smaller configured amount
        bal, src = base, f"configured amount (broker balance unavailable: {str(e)[:60]})"
    if cfg.get("max_capital"):
        bal = min(bal, float(cfg["max_capital"]))
    return max(bal, 0.0), src


# ------------------------------------------------------------------------------ tested universe
def _cache_path(market: str):
    from .config import DATA_DIR
    return DATA_DIR / f"universe-{market}.json"


def _read_path(market: str):
    """This PC's own weekly test if it has one, else the starting copy shipped in kavach/seed/
    (a fresh install can pick names straight away instead of waiting hours for the first test).
    The seed is only ever read; the weekly refresh writes to data/, which git never tracks."""
    from pathlib import Path
    p = _cache_path(market)
    return p if p.exists() else Path(__file__).parent / "seed" / f"universe-{market}.json"


def scan_universe(market: str, refresh: bool = False, log=print) -> dict:
    """Backtest every candidate (~60 days). Qualified = enough trades, a real edge, positive on the
    most recent third of the days AND still positive with 3x slippage. Cached for a week."""
    p = _cache_path(market)
    if _read_path(market).exists() and not refresh:
        d = json.loads(_read_path(market).read_text(encoding="utf-8"))
        if time.time() - d.get("ts", 0) < QUALIFY["max_age_days"] * 86400:
            return d
    from .angelone import scrip_master
    master = scrip_master() if market == "IN" else []
    out = {"ts": time.time(), "date": dt.date.today().isoformat(), "market": market, "symbols": {}}
    names = candidates(market, master)
    log(f"  testing {len(names)} names - this takes a while")
    for und in names:
        try:
            cfg = research_cfg(und)
            hist = load_history(und)
            days = sorted({b["time"].date() for b in hist[0]})
            if len(days) < 20:
                raise ValueError("not enough history")
            cut = days[int(len(days) * 0.67)]
            late = ([b for b in hist[0] if b["time"].date() >= days[days.index(cut) - 1]], hist[1], hist[2])
            full, recent = backtest(cfg, master, hist), backtest(cfg, master, late)
            stress = backtest({**cfg, "slippage_pct": 3.0}, master, hist)
            ok = (full["trades"] >= QUALIFY["min_trades"] and full["expectancy_r"] >= QUALIFY["min_r"]
                  and recent["expectancy_r"] > 0 and stress["expectancy_r"] > 0)
            row = {"qualified": ok, "trades": full["trades"], "win_rate": full["win_rate"],
                   "expectancy_r": full["expectancy_r"], "return_pct": full["return_pct"],
                   "recent_r": recent["expectancy_r"], "stress_r": stress["expectancy_r"],
                   "max_drawdown_pct": full["max_drawdown_pct"]}
        except Exception as e:
            row = {"qualified": False, "error": str(e)[:120]}
        out["symbols"][und] = row
        log(f"  {und:<11} {'EDGE ' if row['qualified'] else 'no   '} " + (
            f"{row['trades']:>3} trades, win {row['win_rate']:.0%}, {row['expectancy_r']:+.2f}R per trade | "
            f"recent third {row['recent_r']:+.2f}R | 3x slippage {row['stress_r']:+.2f}R"
            if "trades" in row else row.get("error", "")))
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    if len(qualified(market)) > max_names(market):
        pk = picker_backtest(market, max_names(market), log=lambda m: None)
        out["rank_mode"], out["picker"] = pk["best_mode"], pk
        log(f"  ranking for {market}: '{pk['best_mode']}' - top {pk['top_n']} biggest movers {pk['movers_R']:+.1f}R, "
            f"calmest {pk['calmest_R']:+.1f}R, picked blindly {pk['blind_R']:+.1f}R over {pk['days']} days")
        p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def rank_mode(market: str) -> str:
    """'movers' (biggest movers first) or 'calmest', whichever the weekly test found better here.
    The weekly test only replays the edge-passing names, so its answer is used only when auto-pick
    also chooses from just those names (auto.universe: tested). With universe 'all' the ranking runs
    over every name, where the Dec 2026 picker study (54 days, all names) found biggest movers far
    better (US top 2 +21.3R vs -0.2R calmest; IN top 3 +19.9R vs +7.6R). On 15 Dec 2026 the US test
    on 10 edge names said 'calmest' and the live picker flipped to the calm end of all 65 names."""
    if str(auto_settings().get("universe", "all")) != "tested":
        return "movers"
    p = _read_path(market)
    return json.loads(p.read_text(encoding="utf-8")).get("rank_mode", "movers") if p.exists() else "movers"


def best_rank_mode(movers_halves: tuple[float, float], calm_halves: tuple[float, float]) -> str:
    """Pure: switch to 'calmest' only if it beat the movers in BOTH halves of the test days -
    one lucky stretch must not flip the picker for a week."""
    return "calmest" if all(c > m for m, c in zip(movers_halves, calm_halves)) else "movers"


def research_cfg(und: str) -> dict:
    """Settings used to test an underlying: its researched profile, or the stock profile."""
    cfg = defaults_for(und)
    if und.upper() not in PROFILES:
        cfg = {**cfg, **STOCK_PROFILE}
    return {**cfg, "no_edge": False, "capital": RESEARCH_CAPITAL}


def tradable(market: str) -> list[str]:
    """What auto-pick may choose from. auto.universe: all (default) = every scanned name with data;
    names without a tested edge still trade, but on PAPER only. tested = only edge-passing names."""
    if str(auto_settings().get("universe", "all")) == "tested":
        return qualified(market)
    p = _read_path(market)
    if not p.exists():
        return qualified(market)
    d = json.loads(p.read_text(encoding="utf-8"))
    return [u for u, r in d["symbols"].items() if "error" not in r]


def qualified(market: str) -> list[str]:
    p = _read_path(market)
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    return [u for u, r in d["symbols"].items() if r.get("qualified")]


# ------------------------------------------------------------------------------ today's movers
def in_play_score(bars: list[dict], vols: dict, day: dt.date, or_minutes: int) -> dict | None:
    """How much an underlying is moving TODAY, measured at the end of the opening range.
    gap and range are in units of its normal daily range, so a stock and an index compare fairly."""
    days = sorted({b["time"].date() for b in bars if b["time"].date() < day})[-10:]
    if len(days) < 5:
        return None
    by_day = {d: [b for b in bars if b["time"].date() == d] for d in days + [day]}
    today = by_day[day]
    n = max(1, or_minutes // 5)
    if len(today) < n:
        return None
    adr = sum(max(b["high"] for b in by_day[d]) - min(b["low"] for b in by_day[d]) for d in days) / len(days)
    if adr <= 0:
        return None
    prev_close = by_day[days[-1]][-1]["close"]
    orw = today[:n]
    gap = abs(today[0]["open"] - prev_close) / adr
    width = (max(b["high"] for b in orw) - min(b["low"] for b in orw)) / adr
    v_today = sum(vols.get(b["time"], 0) for b in orw)
    v_hist = [sum(vols.get(b["time"], 0) for b in by_day[d][:n]) for d in days]
    v_hist = [v for v in v_hist if v > 0]
    rvol = v_today / (sum(v_hist) / len(v_hist)) if v_hist and v_today else 1.0
    score = gap + width + 0.5 * min(rvol, 4.0)
    return {"score": round(score, 3), "gap_adr": round(gap, 2), "range_adr": round(width, 2),
            "rvol": round(rvol, 2)}


def trend_alignment(bars: list[dict], day: dt.date, or_minutes: int) -> int:
    """+1 if today's opening-range move points the same way as the last 10 days' drift, -1 if
    against, 0 if either is flat or there is not enough history. Pure (tested)."""
    days = sorted({b["time"].date() for b in bars if b["time"].date() < day})[-10:]
    today = [b for b in bars if b["time"].date() == day][:max(1, or_minutes // 5)]
    if len(days) < 5 or not today:
        return 0
    first = [b for b in bars if b["time"].date() == days[0]][-1]["close"]
    last = [b for b in bars if b["time"].date() == days[-1]][-1]["close"]
    drift, move = last - first, today[-1]["close"] - today[0]["open"]
    return 0 if drift == 0 or move == 0 else (1 if (drift > 0) == (move > 0) else -1)


# PAPER-ONLY picker comparison (never used to choose live trades). Dec 2026 picker study: adding
# +1/-1 for "opening range moves with the 10-day trend" beat the current picker in India (top 3
# +30.4R vs +19.9R, top 5 +48.2R vs +39.6R over 54 days) but lost in the US (+12.6R vs +21.3R).
# After 90 combinations that could be luck, so the daily lab tracks it on new days first.
PICKERS = {"current": lambda r: r["score"],
           "trend10": lambda r: r["score"] + r.get("trend_align", 0)}


def lab_picks(rows: list[dict], n: int, key) -> list[str]:
    """Top `n` names by `key` among rows with normal volume (>= MIN_RVOL) that the balance can afford,
    like the live pick. Pure (tested). rows: {"underlying", "score", "rvol", "trend_align", "affordable"}."""
    ok = [r for r in rows if r.get("rvol", 1.0) >= MIN_RVOL and r.get("affordable", True)]
    return [r["underlying"] for r in sorted(ok, key=key, reverse=True)[:n]]


def affordable_at_open(und: str, bars: list[dict], ivs: dict, day: dt.date, cfg: dict, master: list[dict],
                       balance: float, market: str) -> bool:
    """Would the live pick have afforded `und` on `day`? Same check as rank_movers, priced at the end
    of the opening range (17 Dec: the lab re-picked SIEMENS/CGPOWER/PATANJALI, all too big live)."""
    tz = MARKETS[market]["tz"]
    at = dt.datetime.combine(day, hm(MARKETS[market]["open"]), tzinfo=tz) + dt.timedelta(minutes=cfg["opening_range_min"])
    today = [b for b in bars if b["time"].date() == day and b["time"] <= at] or [b for b in bars if b["time"].date() == day]
    if not today:
        return True
    iv = ivs.get(day) or ivs.get(max([d for d in ivs if d <= day], default=day)) or 20.0
    risk, _ = one_lot_risk(und, today[-1]["close"], iv, cfg, master, at)
    return risk <= AFFORD_HEADROOM * balance * cfg["risk_per_trade_pct"] / 100


def one_lot_risk(und: str, spot: float, iv_pct: float, capital_cfg: dict, master: list[dict],
                 now: dt.datetime) -> tuple[float, str]:
    """Money one lot would risk at the stop, for the contract the Autopilot would buy now."""
    rules = contract_rules(master, und)
    c = synthetic_contract(rules, und, spot, "CE", now.date(), capital_cfg["min_days_to_expiry"],
                           capital_cfg["strike_offset"])
    prem = model_premium(c, spot, now, iv_pct / 100, capital_cfg["risk_free"]) * (1 + capital_cfg["slippage_pct"] / 100)
    return prem * capital_cfg["stop_loss_pct"] / 100 * c.lot, c.symbol


def rank_movers(market: str, balance: float, now: dt.datetime, log=print, master=None,
                histories: dict | None = None) -> list[dict]:
    """Score every qualified underlying the balance can afford; best movers first."""
    rows = []
    names = tradable(market)
    good = set(qualified(market))
    if histories is None:
        histories = batch_histories(names, market)
    for und in names:
        try:
            cfg = research_cfg(und)
            if und not in histories:
                continue
            bars, vols, ivs = histories[und]
            day = now.date()
            s = in_play_score(bars, vols, day, cfg["opening_range_min"])
            if not s:
                continue
            spot = [b for b in bars if b["time"].date() == day][-1]["close"]
            iv = ivs.get(day) or ivs.get(max([d for d in ivs if d <= day], default=day)) or 20.0
            risk, sym = one_lot_risk(und, spot, iv, cfg, master or [], now)
            limit = balance * cfg["risk_per_trade_pct"] / 100
            # 10% headroom: premiums move after the opening range; a name that only just fits gets
            # skipped all day (7 Dec: INFY/OFSS at 100-105% of the limit took 2 of 3 slots, 0 trades)
            s.update({"underlying": und, "one_lot_risk": round(risk, 2), "affordable": risk <= AFFORD_HEADROOM * limit,
                      "contract": sym, "tested_edge": und in good})
            rows.append(s)
        except Exception as e:
            log(f"  {und}: skipped ({str(e)[:80]})")
    sign = -1 if rank_mode(market) == "movers" else 1
    rows.sort(key=lambda r: (not r["affordable"], sign * r["score"]))
    return rows


def batch_histories(names: list[str], market: str, period: str = "15d") -> dict:
    """5-min candles, volume and an IV proxy for MANY names in two downloads (fast enough to rank
    hundreds of names right after the opening range)."""
    import pandas as pd
    import yfinance as yf
    tz = MARKETS[market]["tz"]
    vix_sym = MARKETS[market]["vix"]
    sym = {u: yahoo_symbol(u) for u in names}
    vsym = {u: volume_symbol(u) for u in names}
    intr = yf.download(sorted(set(sym.values()) | set(vsym.values())), period=period, interval="5m",
                       group_by="ticker", progress=False, threads=True, auto_adjust=False)
    daily = yf.download(sorted(set(sym.values()) | {vix_sym}), period="3mo", interval="1d",
                        group_by="ticker", progress=False, threads=True, auto_adjust=False)

    def frame(df, t):
        try:
            f = df[t] if isinstance(df.columns, pd.MultiIndex) else df
            return f.dropna(subset=["Close"])
        except KeyError:
            return None
    vf = frame(daily, vix_sym)
    vix = {ts.date(): float(x) for ts, x in vf["Close"].items()} if vf is not None else {}
    out = {}
    for u in names:
        f = frame(intr, sym[u])
        if f is None or f.empty:
            continue
        bars = [{"time": ts.to_pydatetime().astimezone(tz), "open": float(r.Open), "high": float(r.High),
                 "low": float(r.Low), "close": float(r.Close)} for ts, r in f.iterrows()]
        v = frame(intr, vsym[u])
        vols = ({ts.to_pydatetime().astimezone(tz): float(x) for ts, x in v["Volume"].items() if x}
                if v is not None else {})
        if u in INDEX_LIKE:
            ivs = vix
        else:
            d = frame(daily, sym[u])
            closes = [float(x) for x in d["Close"]] if d is not None else []
            days = [ts.date() for ts in d.index] if d is not None else []
            ivs = {day: hv_iv(closes[:i + 1], vix.get(day, 20.0)) for i, day in enumerate(days)}
        out[u] = (bars, vols, ivs)
    return out


# A name trading below 0.8x its usual opening volume is skipped. Tested 8 Dec 2026 on 59 days (top 2 movers):
# US +16.8R -> +18.7R, India 19.0R -> 18.7R (no real change); stricter floors (1.0x, 1.2x) did WORSE.
MIN_RVOL = 0.8


def options_liquid(und: str, min_days: int = 1, max_spread_pct: float = 25.0) -> tuple[bool, str]:
    """US/Canada: are this name's near-the-money options really trading? Both the call and the put
    nearest the stock price (first expiry at least `min_days` out) must quote a live bid and ask
    within `max_spread_pct`. 8 Dec: CP's put was bid 0.30 / ask 2.05 - it was picked anyway and hit
    its stop. If the chain can't be read, the name is allowed (the pre-buy check still guards entries)."""
    from .autopilot import listed_chain
    from .autotrader import quote_ok
    from .data import live_price
    try:
        spot = float(live_price(und))
    except Exception:
        return True, "price unavailable - options unchecked"
    ch = listed_chain(und, max_spread_pct)
    soon = [e for e in ch["expiries"] if (e - dt.date.today()).days >= min_days]
    if not soon:
        return True, "option chain unavailable - unchecked"
    exp = soon[0]
    for kind in ("CE", "PE"):
        ks = ch["strikes"](exp, kind, liquid=False)
        if not ks:
            return True, "option chain unavailable - unchecked"
        k = min(ks, key=lambda x: abs(x - spot))
        from .autotrader import Contract
        ok, why = ch["verify"](Contract(f"{und}", "", exp, float(k), kind, 100, "OPRA", "US"))
        if not ok:
            return False, f"{'call' if kind == 'CE' else 'put'} {k:g} {exp:%d %b}: {why}"
    return True, "options trading"


def choose_picks(ranked: list[dict], n: int, liquid, log=print) -> list[str]:
    """Top `n` affordable names whose volume is at least MIN_RVOL of normal and whose options really trade.
    `liquid(und) -> (ok, why)`. Pure apart from `liquid` (tested)."""
    picks = []
    for r in ranked:
        if len(picks) >= n:
            break
        if not r["affordable"]:
            continue
        if r.get("rvol", 1.0) < MIN_RVOL:
            log(f"  skip {r['underlying']}: volume {r['rvol']}x of normal (need {MIN_RVOL}x)")
            continue
        ok, why = liquid(r["underlying"])
        if not ok:
            log(f"  skip {r['underlying']}: options too thin to trade ({why})")
            continue
        picks.append(r["underlying"])
    return picks


# ------------------------------------------------------------------------------ honest check of the picker
def picker_backtest(market: str, top_n: int = 2, log=print) -> dict:
    """Does picking today's biggest movers beat trading the same tested names blindly?
    For every past day: score each qualified underlying at the end of its opening range (no
    look-ahead), take the top N, and add up what the Autopilot made on them that day."""
    from .angelone import scrip_master
    from .autotrader import replay_day
    master = scrip_master() if market == "IN" else []
    names = qualified(market)
    per = {}
    for und in names:
        cfg = {**research_cfg(und), "allow_overnight": False}
        hist = load_history(und)
        days = sorted({b["time"].date() for b in hist[0]})[1:]
        risk_unit = cfg["capital"] * cfg["risk_per_trade_pct"] / 100
        per[und] = {}
        for d in days:
            s = in_play_score(hist[0], hist[1], d, cfg["opening_range_min"])
            e = replay_day(d, *hist, master, cfg)
            per[und][d] = (s["score"] if s else None, e.pnl / risk_unit, e.trades)
    days = sorted(set.intersection(*(set(v) for v in per.values()))) if per else []
    movers_r = calm_r = blind_r = 0.0
    movers_t = calm_t = 0
    half = days[len(days) // 2] if days else None
    mh, ch = [0.0, 0.0], [0.0, 0.0]
    for d in days:
        scored = [(per[u][d][0], u) for u in names if per[u][d][0] is not None]
        top = [u for _, u in sorted(scored, reverse=True)[:top_n]]
        bottom = [u for _, u in sorted(scored)[:top_n]]
        movers_r += sum(per[u][d][1] for u in top)
        calm_r += sum(per[u][d][1] for u in bottom)
        mh[d >= half] += sum(per[u][d][1] for u in top)
        ch[d >= half] += sum(per[u][d][1] for u in bottom)
        blind_r += sum(per[u][d][1] for u in names) / max(len(names), 1) * min(top_n, len(names))
        movers_t += sum(per[u][d][2] for u in top)
        calm_t += sum(per[u][d][2] for u in bottom)
    res = {"market": market, "universe": names, "days": len(days), "top_n": top_n,
           "movers_R": round(movers_r, 2), "movers_trades": movers_t,
           "calmest_R": round(calm_r, 2), "calmest_trades": calm_t, "blind_R": round(blind_r, 2),
           "movers_halves": [round(x, 2) for x in mh], "calmest_halves": [round(x, 2) for x in ch],
           "best_mode": best_rank_mode(tuple(mh), tuple(ch))}
    log(json.dumps(res, indent=1))
    return res


# ------------------------------------------------------------------------------ the unattended runner
def auto_settings() -> dict:
    from .config import settings
    return {"max_underlyings": 2, **(settings().get("auto") or {})}


# ------------------------------------------------------------------------------ recent form (sit out losing streaks)
# Dec 2026 study (54 days, the picker's real choices, paper, modelled premiums): trading only when the
# picks made money over the previous 5 trading days kept the profit and cut the worst losing stretch
# (US top 2: +13.3R vs +12.1R, drawdown 2.5R vs 4.9R; India top 3: +22.7R vs +21.9R, 1.4R vs 4.4R) on
# ~40% fewer days. The daily lab keeps replaying the picks on sat-out days, so trading resumes by itself.
FORM_MIN_DAYS = 3          # fewer lab days than this (fresh install, holidays) -> trade as normal


def form_from_lab(summaries: list[dict], before: dt.date, days: int) -> tuple[float, int]:
    """Pure (tested): total R of the picker over the last `days` lab days before `before`.
    Uses what the live picks made on days the agent picked names (the paper re-pick can differ: it can't
    see live option liquidity), else the lab's paper re-pick of the current picker (sat-out days)."""
    rows = sorted((s for s in summaries if dt.date.fromisoformat(s["day"]) < before), key=lambda s: s["day"])
    rows = rows[-days:]

    def day_r(s):
        if s.get("picked"):
            return s.get("picks_R", 0.0)
        return ((s.get("pickers") or {}).get("current") or {}).get("R", s.get("picks_R", 0.0))
    r = sum(day_r(s) for s in rows)
    return round(r, 2), len(rows)


def should_trade(form_r: float, n_days: int) -> bool:
    """Pure (tested): sit out while the picks lost (or broke even) over the recent days."""
    return n_days < FORM_MIN_DAYS or form_r > 0


def recent_form(market: str, today: dt.date) -> tuple[float, int]:
    from .config import DATA_DIR
    d = DATA_DIR / "lab"
    out = []
    for p in sorted(d.glob(f"{market}-20*.json")) if d.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8"))["summary"])
        except Exception:
            continue
    return form_from_lab(out, today, int(auto_settings().get("form_days", 5)))


def rank_with_retry(rank, say, tries: int = 15, wait_s: float = 180, sleep=time.sleep) -> list[dict]:
    """The data feed is sometimes late (10 Dec: no India candles at all at 09:46, so the whole day was
    skipped). An empty ranking means "no data yet", not "nothing moving": wait and fetch again.
    This retries a DATA download only - never a broker login."""
    for i in range(tries):
        ranked = rank()
        if ranked:
            return ranked
        if i < tries - 1:
            say(f"no candles for today from the data feed yet - trying again in {wait_s / 60:.0f} min "
                f"({i + 1}/{tries})")
            sleep(wait_s)
    return []


def max_names(market: str) -> int:
    """How many names trade side by side. A number, or one per market ({IN: 3, US: 2}).
    They always share ONE daily loss limit and ONE open-risk cap, so more names = more chances,
    never more risk."""
    v = auto_settings()["max_underlyings"]
    return int(v.get(market, 2) if isinstance(v, dict) else v)


def run_auto(market: str, force_paper: bool = False) -> None:
    """Pick today's underlyings from your balance and the movers, then trade them side by side."""
    import subprocess
    import sys

    from . import journal
    from .autopilot import autopilot_cfg, live_wanted
    from .config import DATA_DIR
    prof = MARKETS[market]
    tz = prof["tz"]
    now = dt.datetime.now(tz)
    if now.weekday() >= 5 or now.time() >= hm(prof["close"]):
        print(f"{market} market is closed for the day.")
        return
    say = lambda m: print(f"[{dt.datetime.now(tz):%H:%M:%S}] {m}", flush=True)
    base_cfg = autopilot_cfg("NIFTY" if market == "IN" else "SPY")
    live = live_wanted(base_cfg, force_paper) and market == "IN"
    balance, src = account_capital(market, live, base_cfg)
    cur = prof["currency"]
    say(f"AUTO-PICK {market}: balance {cur}{balance:,.0f} ({src}); risk per trade "
        f"{cur}{balance * base_cfg['risk_per_trade_pct'] / 100:,.0f}")
    uni = scan_universe(market, log=lambda m: say(m))
    names = tradable(market)
    good = qualified(market)
    if not names:
        say("no tradable names (run: kavach universe --refresh)")
        return
    say(f"universe: {len(names)} names; tested edge (real money allowed): {', '.join(good) or 'none'}; "
        f"the rest trade on PAPER until they pass the weekly test")
    earlier = journal.state_get(f"autopilot_group:{market}:{now.date().isoformat()}")
    if earlier:          # restarted mid-day: keep today's names, so their positions and P&L carry on
        say(f"RESTARTED: keeping today's picks {', '.join(earlier)} (open positions and day P&L are restored)")
        return _trade_picks(market, list(earlier), force_paper, now, say)
    if int(auto_settings().get("form_days", 5)):
        form_r, n = recent_form(market, now.date())
        if not should_trade(form_r, n):
            say(f"SITTING OUT {market} today: the picks made {form_r:+.2f}R over the last {n} trading days. "
                f"The lab keeps replaying them after each close; trading resumes once that turns positive.")
            return
        say(f"recent form: picks {form_r:+.2f}R over the last {n} lab days - trading")
    wait_until = max(research_cfg(u)["opening_range_min"] for u in names[:50] + good)
    start = dt.datetime.combine(now.date(), hm(prof["open"]), tzinfo=tz) + dt.timedelta(minutes=wait_until + 1)
    if dt.datetime.now(tz) < start:
        say(f"waiting for the opening range (until {start:%H:%M}) to see what is moving")
        time.sleep(max(0, (start - dt.datetime.now(tz)).total_seconds()))
    from .angelone import scrip_master
    master = scrip_master() if market == "IN" else []
    ranked = rank_with_retry(lambda: rank_movers(market, balance, dt.datetime.now(tz), log=say, master=master), say)
    say(f"ranking: {'biggest movers first' if rank_mode(market) == 'movers' else 'calmest first'} "
        f"(what worked better in this market in the weekly test)")
    for r in ranked[:15]:
        say(f"  {r['underlying']:<6}{' CA ' if r['underlying'] in CANADA_DUAL else '    '}{'EDGE ' if r['tested_edge'] else 'paper'} move score {r['score']:.2f} (gap {r['gap_adr']} / range {r['range_adr']}"
            f" daily ranges, volume {r['rvol']}x) - 1 lot risks {cur}{r['one_lot_risk']:,.0f}"
            + ("" if r["affordable"] else " - TOO BIG for your balance"))
    liquid = (lambda u: options_liquid(u)) if market == "US" else (lambda u: (True, "checked at entry"))
    picks = choose_picks(ranked, max_names(market), liquid, log=say)
    if not picks:
        say("nothing affordable is moving enough - no trades today")
        return
    say(f"TRADING TODAY: {', '.join(picks)} (shared daily loss limit and open-risk cap)")
    journal.state_set(f"autopilot_group:{market}:{now.date().isoformat()}", picks)
    return _trade_picks(market, picks, force_paper, now, say)


def _trade_picks(market: str, picks: list[str], force_paper: bool, now: dt.datetime, say) -> None:
    """One paper/live session per picked name, side by side, until the close."""
    import subprocess
    import sys
    from .config import DATA_DIR
    procs = []
    for u in picks:
        log = DATA_DIR / "sessions" / f"{market}-{u}-{now.date().isoformat()}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        f = open(log, "a", encoding="utf-8")
        cmd = [sys.executable, "-m", "kavach", "autotrade", "--underlying", u] + (["--paper"] if force_paper else [])
        procs.append((u, subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT,
                                          env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
                                          creationflags=0x08000000 if sys.platform == "win32" else 0), f))
    for u, p, f in procs:
        p.wait()
        f.close()
        say(f"{u}: session finished")
