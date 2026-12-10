"""Compare strategy variants on the auto-pick's real daily choices (paper, modelled premiums).

usage: python tools/strategy_lab.py US|IN TOP_N variants.json [--refresh]
variants.json: {"name": {cfg overrides}, ...}   ({} = the current rules)
Prints R, trades, win %, average R, max drawdown (R) and both halves for each variant.
Candles are cached in data/cache/strategy_lab_<market>.pkl (refresh with --refresh).
"""
import json
import os
import pickle
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import kavach  # noqa: E402,F401  (fixes long sys.path entries on Windows)
from kavach.autotrader import replay_day  # noqa: E402
from kavach.universe import MIN_RVOL, in_play_score, load_history, research_cfg, tradable  # noqa: E402


def main():
    market, topk, vfile = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    variants = json.loads(open(vfile, encoding="utf-8").read())
    cache = os.path.join(ROOT, "data", "cache", f"strategy_lab_{market}.pkl")
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    master = []
    if market == "IN":
        from kavach.angelone import scrip_master
        master = scrip_master()
    if os.path.exists(cache) and "--refresh" not in sys.argv:
        H = pickle.load(open(cache, "rb"))
    else:
        H = {}
        for u in tradable(market):
            try:
                H[u] = load_history(u)
            except Exception as e:
                print("skip", u, e)
        pickle.dump(H, open(cache, "wb"))
    names = list(H)
    base = {u: {**research_cfg(u), "allow_overnight": False} for u in names}
    alld = {}
    for u in names:
        for b in H[u][0]:
            alld.setdefault(b["time"].date(), set()).add(u)
    days = sorted(d for d, us in alld.items() if len(us) >= 0.8 * len(names))[6:]
    picks = {}
    for d in days:
        sc = []
        for u in names:
            s = in_play_score(H[u][0], H[u][1], d, base[u]["opening_range_min"])
            if s and s["rvol"] >= MIN_RVOL:
                sc.append((s["score"], u))
        picks[d] = [u for _, u in sorted(sc, reverse=True)[:topk]]
    half = days[len(days) // 2]
    for name, over in variants.items():
        trades, daily = [], {}
        for d in days:
            for u in picks[d]:
                cfg = {**base[u], **over}
                unit = cfg["capital"] * cfg["risk_per_trade_pct"] / 100
                e = replay_day(d, *H[u], master, cfg)
                for r in e.results:
                    R = r["pnl"] / unit
                    trades.append((d, R))
                    daily[d] = daily.get(d, 0) + R
        Rs = [r for _, r in trades]
        eq = pk = dd = 0
        for d in days:
            eq += daily.get(d, 0)
            pk = max(pk, eq)
            dd = max(dd, pk - eq)
        res = {"R": round(sum(Rs), 2), "trades": len(Rs),
               "win%": round(100 * sum(r > 0 for r in Rs) / max(1, len(Rs))),
               "avgR": round(st.mean(Rs), 3) if Rs else 0, "maxDD_R": round(dd, 2),
               "1st_half": round(sum(r for d, r in trades if d < half), 2),
               "2nd_half": round(sum(r for d, r in trades if d >= half), 2)}
        print(f"{name:28} " + json.dumps(res), flush=True)
    print(market, len(days), "days, top", topk, f"({days[0]} .. {days[-1]})")


if __name__ == "__main__":
    main()
