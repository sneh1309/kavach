"""Daily lab: after each market closes, replay the day for EVERY tradable name (paper, modelled
premiums, real candles) and record how the market moved. Over a week this shows:
  - whether today's auto-pick chose well (picked names vs the best and the average name),
  - which kinds of days the setups make or lose money on (trend vs choppy, gap vs no gap),
  - calls vs puts.
Nothing here places orders.
"""
from __future__ import annotations

import datetime as dt
import json
import statistics as st

from .autotrader import MARKETS, replay_day


def day_character(today: list[dict], prev_days: list[list[dict]]) -> dict | None:
    """How the day moved, in units of the normal daily range (ADR of the previous days).
    trend_eff: 1 = one straight line, ~0 = choppy, went nowhere."""
    if len(today) < 6 or len(prev_days) < 5:
        return None
    adr = st.mean(max(b["high"] for b in d) - min(b["low"] for b in d) for d in prev_days)
    if adr <= 0:
        return None
    prev_close = prev_days[-1][-1]["close"]
    o, c = today[0]["open"], today[-1]["close"]
    path = sum(abs(b["close"] - b["open"]) for b in today) or 1e-9
    hi, lo = max(b["high"] for b in today), min(b["low"] for b in today)
    eff = abs(c - o) / path
    return {"gap_adr": round((o - prev_close) / adr, 2), "range_adr": round((hi - lo) / adr, 2),
            "move_adr": round((c - o) / adr, 2), "trend_eff": round(eff, 2),
            "type": "trend" if eff >= 0.35 and abs(c - o) >= 0.5 * adr else "choppy" if eff < 0.15 else "normal"}


def side_of(symbol: str) -> str:
    """CE/PE for India symbols (...CE/...PE) and OCC US symbols (...C00152500 / ...P00152500)."""
    if symbol.endswith(("CE", "PE")):
        return symbol[-2:]
    return "CE" if symbol[-9] == "C" else "PE"


def summarise(rows: list[dict], picks: list[str]) -> dict:
    """Pure: per-name day results -> picker check, calls vs puts, results by day type."""
    traded = [r for r in rows if r["trades"]]
    out = {"names": len(rows), "names_traded": len(traded),
           "total_R": round(sum(r["R"] for r in rows), 2),
           "avg_R_per_name": round(st.mean(r["R"] for r in rows), 3) if rows else 0}
    pk = [r for r in rows if r["und"] in picks]
    out["picks"] = {r["und"]: round(r["R"], 2) for r in pk}
    out["picks_R"] = round(sum(r["R"] for r in pk), 2)
    best = sorted(rows, key=lambda r: r["R"], reverse=True)
    out["best"] = [(r["und"], round(r["R"], 2)) for r in best[:5]]
    out["worst"] = [(r["und"], round(r["R"], 2)) for r in best[-5:]]
    sides = {"CE": [], "PE": []}
    for r in rows:
        for t in r["trade_list"]:
            sides[t["side"]].append(t["R"])
    out["calls"] = {"trades": len(sides["CE"]), "R": round(sum(sides["CE"]), 2)}
    out["puts"] = {"trades": len(sides["PE"]), "R": round(sum(sides["PE"]), 2)}
    by_type: dict = {}
    for r in traded:
        k = (r.get("character") or {}).get("type", "?")
        by_type.setdefault(k, []).append(r["R"])
    out["by_day_type"] = {k: {"names": len(v), "R": round(sum(v), 2)} for k, v in by_type.items()}
    return out


def mode_stats(per_mode: dict) -> dict:
    """Pure: {mode: [R of each trade]} -> trades, win rate, total R per mode."""
    return {m: {"trades": len(rs), "win_pct": round(100 * sum(r > 0 for r in rs) / len(rs)) if rs else 0,
                "R": round(sum(rs), 2)} for m, rs in per_mode.items()}


def picker_compare(rows: list[dict], n: int, pickers: dict, skip=()) -> dict:
    """Pure: re-pick the day's top `n` names with each picker and add up what they made.
    Same filters for every picker (normal volume; `skip` = names that never pass the live options
    check, e.g. most Canadian names), so the pickers compare fairly with each other."""
    from .universe import lab_picks
    cand = [{"underlying": r["und"], "trend_align": r.get("trend_align", 0), **r["in_play"]}
            for r in rows if r.get("in_play") and r["und"] not in skip]
    R = {r["und"]: r["R"] for r in rows}
    trades = {r["und"]: r["trade_list"] for r in rows}
    out = {}
    for name, key in pickers.items():
        names = lab_picks(cand, n, key)
        tl = [t for u in names for t in trades[u]]
        out[name] = {"names": names, "trades": len(tl), "wins": sum(t["R"] > 0 for t in tl),
                     "R": round(sum(R[u] for u in names), 2)}
    return out


def run_lab(market: str, day: dt.date | None = None, names: list[str] | None = None, log=print) -> dict:
    from . import journal
    from .angelone import scrip_master
    from .config import DATA_DIR
    from .autotrader import CANADA_DUAL
    from .universe import (COMPARE_MODES, PICKERS, affordable_at_open, batch_histories, in_play_score, lab_picks,
                           max_names, paper_balance, qualified, research_cfg, tradable, trend_alignment)

    tz = MARKETS[market]["tz"]
    day = day or dt.datetime.now(tz).date()
    names = names or tradable(market)
    good = set(qualified(market))
    picks = journal.state_get(f"autopilot_group:{market}:{day.isoformat()}", []) or []
    log(f"LAB {market} {day}: replaying {len(names)} names (paper, modelled premiums)")
    hist = batch_histories(names, market, period="20d")
    master = scrip_master()
    from .autopilot import autopilot_cfg
    balance = paper_balance(market, autopilot_cfg("NIFTY" if market == "IN" else "SPY")["capital"])
    rows = []
    modes = {"current": [], **{m: [] for m in COMPARE_MODES}}      # the day's picks under both rule sets
    for und in names:
        if und not in hist:
            continue
        bars, vols, ivs = hist[und]
        days = sorted({b["time"].date() for b in bars})
        if day not in days:
            continue
        i = days.index(day)
        byd = {d: [b for b in bars if b["time"].date() == d] for d in days[max(0, i - 10):i + 1]}
        try:
            cfg = {**research_cfg(und), "allow_overnight": False}
            eng = replay_day(day, bars, vols, ivs, master, cfg)
        except Exception as e:                       # one bad name must not stop the lab
            log(f"  {und}: skipped ({e})")
            continue
        tl = [{"side": side_of(r["symbol"]), "R": round(r["pnl"] / r["risk"], 2) if r["risk"] else 0,
               "reason": r["reason"], "time": r["entry_time"].strftime("%H:%M")} for r in eng.results]
        if und in picks:
            unit = cfg["capital"] * cfg["risk_per_trade_pct"] / 100
            modes["current"] += [r["pnl"] / unit for r in eng.results]
            for mode, over in COMPARE_MODES.items():
                try:
                    alt = replay_day(day, bars, vols, ivs, master, {**cfg, **over})
                    modes[mode] += [r["pnl"] / unit for r in alt.results]
                except Exception as e:
                    log(f"  {und}: {mode} replay skipped ({e})")
        ip = in_play_score(bars, vols, day, cfg["opening_range_min"])
        if ip:
            try:
                ip = {**ip, "affordable": affordable_at_open(und, bars, ivs, day, cfg, master,
                                                             balance, market)}
            except Exception as e:
                log(f"  {und}: affordability check skipped ({str(e)[:60]})")
        rows.append({"und": und, "edge": und in good, "trades": len(tl), "R": sum(t["R"] for t in tl),
                     "trade_list": tl, "in_play": ip,
                     "trend_align": trend_alignment(bars, day, cfg["opening_range_min"]),
                     "character": day_character(byd[day], [byd[d] for d in days[max(0, i - 10):i]])})
    if not rows:                                  # weekend / holiday: nothing traded, write nothing
        log(f"LAB {market} {day}: no candles for that day (market closed)")
        return {}
    s = summarise(rows, picks)
    s.update({"market": market, "day": day.isoformat(), "picked": picks})
    s["modes"] = mode_stats(modes)
    s["pickers"] = picker_compare(rows, max_names(market), PICKERS,
                                  skip=CANADA_DUAL if market == "US" else ())
    d = DATA_DIR / "lab"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{market}-{day.isoformat()}.json").write_text(json.dumps({"summary": s, "rows": rows}, indent=1,
                                                                   default=str), encoding="utf-8")
    with open(d / "lab-journal.md", "a", encoding="utf-8") as f:
        f.write(f"\n## {market} {day}\n"
                f"- names replayed {s['names']}, traded {s['names_traded']}, total {s['total_R']}R "
                f"(avg {s['avg_R_per_name']}R per name)\n"
                f"- auto-pick {picks or 'none'} -> {s['picks_R']}R {s['picks']}\n"
                f"- best {s['best']}\n- worst {s['worst']}\n"
                f"- calls {s['calls']}, puts {s['puts']}\n- by day type {s['by_day_type']}\n"
                f"- picks by rule set {s.get('modes')}\n- pickers (paper re-pick) {s.get('pickers')}\n")
    log(json.dumps(s, default=str))
    return s


def week_report(market: str | None = None, days: int = 7) -> str:
    """Roll up the lab files of the last `days` days."""
    from .config import DATA_DIR
    d = DATA_DIR / "lab"
    cut = dt.date.today() - dt.timedelta(days=days)
    lines, tot = [], {}
    for p in sorted(d.glob("*-20*.json")) if d.exists() else []:
        m, day = p.stem.split("-", 1)
        if (market and m != market) or dt.date.fromisoformat(day) < cut:
            continue
        s = json.loads(p.read_text(encoding="utf-8"))["summary"]
        t = tot.setdefault(m, {"days": 0, "picks_R": 0.0, "avg_R": 0.0, "calls_R": 0.0, "puts_R": 0.0})
        t["days"] += 1
        t["picks_R"] += s["picks_R"]
        t["avg_R"] += s["avg_R_per_name"] * max(1, len(s["picked"]))
        t["calls_R"] += s["calls"]["R"]
        t["puts_R"] += s["puts"]["R"]
        for mode, v in (s.get("modes") or {}).items():
            mt = t.setdefault("modes", {}).setdefault(mode, {"trades": 0, "wins": 0, "R": 0.0})
            mt["trades"] += v["trades"]
            mt["wins"] += round(v["trades"] * v["win_pct"] / 100)
            mt["R"] += v["R"]
        for pk, v in (s.get("pickers") or {}).items():
            pt = t.setdefault("pickers", {}).setdefault(pk, {"trades": 0, "wins": 0, "R": 0.0})
            pt["trades"] += v["trades"]
            pt["wins"] += v["wins"]
            pt["R"] += v["R"]
        lines.append(f"{m} {day}: picks {s['picks_R']:+.2f}R  avg name {s['avg_R_per_name']:+.2f}R  "
                     f"by type {s['by_day_type']}")
    for m, t in tot.items():
        lines.append(f"{m} TOTAL {t['days']} days: auto-pick {t['picks_R']:+.2f}R vs same number of average "
                     f"names {t['avg_R']:+.2f}R; all-name calls {t['calls_R']:+.2f}R, puts {t['puts_R']:+.2f}R")
        for mode, v in t.get("modes", {}).items():
            wr = round(100 * v["wins"] / v["trades"]) if v["trades"] else 0
            lines.append(f"{m} picks, {mode} rules: {v['trades']} trades, {wr}% won, {v['R']:+.2f}R")
        for pk, v in t.get("pickers", {}).items():
            wr = round(100 * v["wins"] / v["trades"]) if v["trades"] else 0
            lines.append(f"{m} picker {pk} (paper re-pick): {v['trades']} trades, {wr}% won, {v['R']:+.2f}R")
    return "\n".join(lines) or "no lab days yet"


if __name__ == "__main__":                          # pragma: no cover
    import sys
    run_lab(sys.argv[1] if len(sys.argv) > 1 else "US")
