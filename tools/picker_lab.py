"""Compare ways of PICKING which names to trade (paper, modelled premiums, current trade rules).

usage:
  python tools/picker_lab.py build US|IN [--refresh]   replay every name every day once, store
                                                       features (known at the end of the opening
                                                       range, no look-ahead) + the day's R
  python tools/picker_lab.py rank  US|IN TOP_N         compare ranking rules on the stored table

Candles: data/cache/strategy_lab_<market>.pkl (shared with strategy_lab.py).
Table:   data/cache/picker_<market>.json
"""
import json
import os
import pickle
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import kavach  # noqa: E402,F401  (fixes long sys.path entries on Windows)
from kavach.autotrader import load_history, replay_day  # noqa: E402
from kavach.indicators import adx  # noqa: E402
from kavach.universe import MIN_RVOL, in_play_score, research_cfg, tradable  # noqa: E402

INDEX = {"US": "QQQ", "IN": "NIFTY", "CA": "QQQ"}


def load(market, refresh):
    cache = os.path.join(ROOT, "data", "cache", f"strategy_lab_{market}.pkl")
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    if os.path.exists(cache) and not refresh:
        return pickle.load(open(cache, "rb"))
    H = {}
    for u in tradable(market):
        try:
            H[u] = load_history(u)
        except Exception as e:
            print("skip", u, e)
    pickle.dump(H, open(cache, "wb"))
    return H


def features(bars, day, n, idx_ret):
    """Extra facts known at the end of the opening range (n bars)."""
    days = sorted({b["time"].date() for b in bars if b["time"].date() < day})[-10:]
    by = {d: [b for b in bars if b["time"].date() == d] for d in days + [day]}
    today = by[day][:n]
    prev = by[days[-1]]
    adr = st.mean(max(b["high"] for b in by[d]) - min(b["low"] for b in by[d]) for d in days)
    pc = prev[-1]["close"]
    o, c = today[0]["open"], today[-1]["close"]
    gap_s = (o - pc) / adr                       # signed gap
    or_s = (c - o) / adr                         # signed move inside the opening range
    path = sum(abs(b["close"] - b["open"]) for b in today) or 1e-9
    eff = abs(c - o) / path                      # 1 = straight line in the opening range
    closes10 = [by[d][-1]["close"] for d in days]
    trend10 = (pc - closes10[0]) / adr           # last 10 days drift, in daily ranges
    prev_rng = (max(b["high"] for b in prev) - min(b["low"] for b in prev)) / adr
    hist = [b for b in bars if b["time"].date() < day][-80:] + today
    a = adx([b["high"] for b in hist], [b["low"] for b in hist], [b["close"] for b in hist])
    ret = (c - pc) / pc * 100
    return {"gap_s": round(gap_s, 3), "or_s": round(or_s, 3), "eff": round(eff, 3),
            "trend10": round(trend10, 3), "prev_rng": round(prev_rng, 3), "adx": round(a or 0, 1),
            "ret": round(ret, 3), "rs": round(ret - idx_ret, 3)}


def build(market, refresh):
    H = load(market, refresh)
    master = []
    if market == "IN":
        from kavach.angelone import scrip_master
        master = scrip_master()
    names = list(H)
    base = {u: {**research_cfg(u), "allow_overnight": False} for u in names}
    alld = {}
    for u in names:
        for b in H[u][0]:
            alld.setdefault(b["time"].date(), set()).add(u)
    days = sorted(d for d, us in alld.items() if len(us) >= 0.8 * len(names))[6:]
    ix = INDEX[market]
    rows = []
    for k, d in enumerate(days):
        idx_ret = 0.0
        if ix in H:
            ib = H[ix][0]
            pd_ = [b for b in ib if b["time"].date() < d]
            td = [b for b in ib if b["time"].date() == d][:max(1, base[ix]["opening_range_min"] // 5)]
            if pd_ and td:
                idx_ret = (td[-1]["close"] - pd_[-1]["close"]) / pd_[-1]["close"] * 100
        for u in names:
            cfg = base[u]
            s = in_play_score(H[u][0], H[u][1], d, cfg["opening_range_min"])
            if not s:
                continue
            try:
                f = features(H[u][0], d, max(1, cfg["opening_range_min"] // 5), idx_ret)
                e = replay_day(d, *H[u], master, cfg)
            except Exception as ex:
                print("  ", d, u, str(ex)[:80])
                continue
            unit = cfg["capital"] * cfg["risk_per_trade_pct"] / 100
            rs = [r["pnl"] / unit for r in e.results]
            sides = [r["symbol"] for r in e.results]
            rows.append({"day": str(d), "u": u, **s, **f, "R": round(sum(rs), 3), "trades": len(rs),
                         "wins": sum(r > 0 for r in rs), "sides": sides})
        print(f"{k + 1}/{len(days)} {d}", flush=True)
    out = os.path.join(ROOT, "data", "cache", f"picker_{market}.json")
    json.dump(rows, open(out, "w"), indent=0)
    print("wrote", out, len(rows), "rows")


# ---------------------------------------------------------------- ranking rules to compare
def _cur(r):
    return r["score"]


RULES = {
    "current (gap+range+0.5rvol)": _cur,
    "random-ish (alphabetical)": lambda r: -sum(map(ord, r["u"])) % 97,
    "range only": lambda r: r["range_adr"],
    "gap only": lambda r: r["gap_adr"],
    "rvol only": lambda r: min(r["rvol"], 4),
    "small gap, big range": lambda r: r["range_adr"] - r["gap_adr"] + 0.5 * min(r["rvol"], 4),
    "current x OR efficiency": lambda r: r["score"] * (0.3 + r["eff"]),
    "current, gap+OR agree": lambda r: r["score"] + (1 if r["gap_s"] * r["or_s"] > 0 else -1),
    "current, gap fading": lambda r: r["score"] + (1 if r["gap_s"] * r["or_s"] < 0 else -1),
    "current + ADX/20": lambda r: r["score"] + r["adx"] / 20,
    "ADX only": lambda r: r["adx"],
    "abs rel strength vs index": lambda r: abs(r["rs"]),
    "current + abs rel strength": lambda r: r["score"] + abs(r["rs"]),
    "with 10d trend": lambda r: r["score"] + (1 if r["trend10"] * r["or_s"] > 0 else -1),
    "against 10d trend": lambda r: r["score"] + (1 if r["trend10"] * r["or_s"] < 0 else -1),
    "after narrow day (NR)": lambda r: r["score"] - r["prev_rng"],
    "rvol capped 2": lambda r: r["gap_adr"] + r["range_adr"] + 0.5 * min(r["rvol"], 2),
    "lowest score (control)": lambda r: -r["score"],
}

# Filters applied before ranking (in addition to rvol >= MIN_RVOL)
FILTERS = {
    "none": lambda r: True,
    "gap <= 1 ADR": lambda r: r["gap_adr"] <= 1.0,
    "range <= 1.2 ADR": lambda r: r["range_adr"] <= 1.2,
    "ADX >= 20 at OR end": lambda r: r["adx"] >= 20,
    "OR eff >= 0.3": lambda r: r["eff"] >= 0.3,
}


def evaluate(rows, top, rule, flt, days, hist_R=None):
    byday = {}
    for r in rows:
        if r["rvol"] >= MIN_RVOL and flt(r):
            byday.setdefault(r["day"], []).append(r)
    half = days[len(days) // 2]
    tot = h1 = h2 = 0.0
    tr = wins = 0
    eq = pk = dd = 0.0
    for d in days:
        cand = sorted(byday.get(d, []), key=rule, reverse=True)[:top]
        dr = sum(c["R"] for c in cand)
        tot += dr
        if d < half:
            h1 += dr
        else:
            h2 += dr
        tr += sum(c["trades"] for c in cand)
        wins += sum(c["wins"] for c in cand)
        eq += dr
        pk = max(pk, eq)
        dd = max(dd, pk - eq)
    return {"R": round(tot, 2), "trades": tr, "win%": round(100 * wins / max(1, tr)),
            "maxDD": round(dd, 2), "h1": round(h1, 2), "h2": round(h2, 2)}


def rank(market, top, no_ca=False):
    rows = json.load(open(os.path.join(ROOT, "data", "cache", f"picker_{market}.json")))
    if no_ca:  # live, most Canadian names fail the options-liquidity check, so they are never traded
        from kavach.universe import CANADA_DUAL
        rows = [r for r in rows if r["u"] not in CANADA_DUAL]
    days = sorted({r["day"] for r in rows})
    avg = st.mean(r["R"] for r in rows) * top * len(days)
    print(f"{market} {len(days)} days ({days[0]}..{days[-1]}), {len(rows)} name-days, top {top}")
    print(f"  baseline: {top} average names/day = {avg:+.2f}R")
    for fn, flt in FILTERS.items():
        print(f"-- filter: {fn}")
        for name, rule in RULES.items():
            res = evaluate(rows, top, rule, flt, days)
            print(f"  {name:32} " + json.dumps(res), flush=True)


if __name__ == "__main__":
    cmd, market = sys.argv[1], sys.argv[2]
    if cmd == "build":
        build(market, "--refresh" in sys.argv)
    else:
        rank(market, int(sys.argv[3]), "--no-ca" in sys.argv)
