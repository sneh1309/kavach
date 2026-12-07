"""After the close: replay today's AUTO-PICK session exactly as the live engine would have run it
(same picker at the opening range, same affordability limit, same shared caps), on real 5-minute
candles with modelled option premiums. PAPER ONLY - needs no broker keys and places no orders.

    python scripts/day_replay.py IN|US [YYYY-MM-DD] [--balance N]

US covers Canada too (Canadian names are traded through their New York listings, tagged CA).
"""
from __future__ import annotations

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kavach import autotrader as at, universe as uv  # noqa: E402
from kavach.angelone import scrip_master  # noqa: E402

PAPER_BALANCE = {"IN": 500_000.0, "US": 10_000.0}      # the paper accounts the live runs use
MAX_OPEN, DAY_STOP_R = 2, -2.0                          # shared caps: 2% open risk, 2% daily loss


def main(argv: list[str]) -> int:
    market = (argv[0] if argv else "US").upper()
    rest = [a for a in argv[1:] if not a.startswith("--")]
    day = dt.date.fromisoformat(rest[0]) if rest else dt.datetime.now(at.MARKETS[market]["tz"]).date()
    bal = float(argv[argv.index("--balance") + 1]) if "--balance" in argv else PAPER_BALANCE[market]
    cur, tz = at.MARKETS[market]["currency"], at.MARKETS[market]["tz"]
    names = uv.tradable(market)
    if not names:
        print(f"NO UNIVERSE for {market}: data/universe-{market}.json missing - run `kavach universe --refresh`")
        return 2
    good, n = set(uv.qualified(market)), uv.max_names(market)
    hist = uv.batch_histories(names, market, period="20d")
    if not hist:
        print("NO PRICE DATA: Yahoo Finance returned nothing (network blocked?)")
        return 3
    master = scrip_master() if market == "IN" else []
    oh, om = map(int, at.MARKETS[market]["open"].split(":"))
    pick_at = dt.datetime.combine(day, dt.time(oh, om), tz) + dt.timedelta(minutes=30)
    cut = {u: ([b for b in bars if b["time"] <= pick_at], v, iv) for u, (bars, v, iv) in hist.items()}
    ranked = uv.rank_movers(market, bal, pick_at, log=lambda *a: None, master=master, histories=cut)
    cand, errors = [], []
    for r in ranked:
        und = r["underlying"]
        if not r["affordable"] or und not in hist:
            continue
        bars, vols, ivs = hist[und]
        if day not in {b["time"].date() for b in bars}:
            continue
        cfg = {**uv.research_cfg(und), "capital": bal, "allow_overnight": False}
        try:
            res = at.replay_day(day, bars, vols, ivs, master, cfg).results
        except Exception as e:                           # report, never stop the whole replay
            errors.append(f"{und}: {type(e).__name__}: {e}")
            continue
        cand.append((r["score"], und, res))
    if not cand:
        print(f"{market} {day}: no candles for that day (market closed or holiday)")
        return 0
    ca = getattr(at, "CANADA_DUAL", set())
    print(f"{market} {day}: balance {cur}{bal:,.0f} (paper), {len(cand)} affordable names. Top movers at "
          f"{pick_at:%H:%M}:")
    for sc, und, _ in cand[:8]:
        tag = "CA" if und in ca else market
        print(f"  {und:10} {tag} {'EDGE ' if und in good else 'paper'} score {sc:.2f}")
    picks = cand[:n]
    print(f"TRADING TODAY (top {n}): {', '.join(u for _, u, _ in picks)}")
    trades = sorted(((r, u) for _, u, res in picks for r in res), key=lambda t: t[0]["entry_time"])
    opened, real, tot_r, tot_pnl = [], 0.0, 0.0, 0.0
    for r, u in trades:
        for o in [o for o in opened if o[0]["exit_time"] <= r["entry_time"]]:
            real += o[0]["pnl"] / o[0]["risk"] if o[0]["risk"] else 0
            opened.remove(o)
        R = r["pnl"] / r["risk"] if r["risk"] else 0
        if real <= DAY_STOP_R or len(opened) >= MAX_OPEN:
            print(f"  BLOCKED by shared caps: {u} {r['symbol']} at {r['entry_time']:%H:%M}")
            continue
        opened.append((r, u))
        tot_r += R
        tot_pnl += r["pnl"]
        print(f"  {u:10} {r['symbol']}  BUY {r['entry_time']:%H:%M} @ {r.get('entry', '?')}  SELL "
              f"{r['exit_time']:%H:%M} @ {r.get('exit', '?')}  ({r['reason']})  P&L {cur}{r['pnl']:+,.2f}  {R:+.2f}R")
    if not trades:
        print("  no setups fired on the picked names")
    print(f"DAY TOTAL: {tot_r:+.2f}R, P&L {cur}{tot_pnl:+,.2f} (paper, modelled option prices)")
    best = sorted(((sum(x["pnl"] / x["risk"] for x in res if x["risk"]), u) for _, u, res in cand), reverse=True)
    print("Best names today (R):", [(u, round(r, 2)) for r, u in best[:5]])
    for e in errors:
        print("ERROR", e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
