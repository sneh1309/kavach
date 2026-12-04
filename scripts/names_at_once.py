"""How many names to trade at once, with the SHARED risk caps enforced:
open risk <= 2% (two full 1% trades at a time) and a 2% daily loss stop across all names."""
import collections, os, pickle, sys
sys.path.insert(0, os.getcwd())
from kavach import autotrader as at, universe as uv
from kavach.angelone import scrip_master

master = scrip_master()
hist = pickle.load(open("data/lab/hist-cache.pkl", "rb"))
per = {}                                   # (mkt, day) -> list of (score, und, trades)
for und, (bars, vols, vix) in hist.items():
    cfg = {**uv.research_cfg(und), "allow_overnight": False}
    mkt = at.market_for(und)
    for d in sorted({b["time"].date() for b in bars})[11:]:
        s = uv.in_play_score(bars, vols, d, cfg["opening_range_min"])
        if not s:
            continue
        tr = [(r["entry_time"], r["exit_time"], r["pnl"] / r["risk"] if r["risk"] else 0)
              for r in at.replay_day(d, bars, vols, vix, master, cfg).results]
        per.setdefault((mkt, d), []).append((s["score"], und, tr))
    print(und, flush=True)


def run(mkt, n, max_open=2, loss_r=-2.0):
    days = sorted(d for (m, d) in per if m == mkt)
    out = {}
    for d in days:
        top = sorted(per[(mkt, d)], reverse=True)[:n]
        trades = sorted((t for _, _, ts in top for t in ts), key=lambda t: t[0])
        opened, real, total, blocked = [], 0.0, 0.0, 0
        for e, x, r in trades:
            closed = [o for o in opened if o[1] <= e]
            for o in closed:
                real += o[2]
                opened.remove(o)
            if real <= loss_r or len(opened) >= max_open:
                blocked += 1
                continue
            opened.append((e, x, r))
            total += r
        out[d] = (total, blocked)
    return out


for mkt in ("IN", "US"):
    days = sorted(d for (m, d) in per if m == mkt)
    mid = days[len(days) // 2]
    for n in (1, 2, 3, 4):
        res = run(mkt, n)
        h1 = sum(v[0] for d, v in res.items() if d < mid)
        h2 = sum(v[0] for d, v in res.items() if d >= mid)
        eq = peak = mdd = 0.0
        for d in days:
            eq += res[d][0]; peak = max(peak, eq); mdd = max(mdd, peak - eq)
        print(f"{mkt} top {n}: total {h1 + h2:+6.1f}R (H1 {h1:+.1f} / H2 {h2:+.1f})  worst day "
              f"{min(v[0] for v in res.values()):+.1f}R  max drawdown {mdd:.1f}R  trades blocked by caps "
              f"{sum(v[1] for v in res.values())}")
