"""A/B test of model changes on the cached 60-day histories of every tested name.
A change is kept only if it helps in BOTH halves of the period, in each market."""
import json, os, pickle, sys
sys.path.insert(0, os.getcwd())
from kavach import autotrader as at, universe as uv
from kavach.angelone import scrip_master

master = scrip_master()
hist = pickle.load(open("data/lab/hist-cache.pkl", "rb"))
VARIANTS = {
    "baseline": {},
    "entry_end 13:00": {"entry_end": "13:00"},
    "time stop 90m <10%": {"stale_exit_min": 90, "stale_min_gain_pct": 10},
    "time stop 120m <0%": {"stale_exit_min": 120, "stale_min_gain_pct": 0},
    "time stop 120m <10%": {"stale_exit_min": 120, "stale_min_gain_pct": 10},
    "end 13:00 + stop 120m <10%": {"entry_end": "13:00", "stale_exit_min": 120, "stale_min_gain_pct": 10},
}
out = {}
for name, ch in VARIANTS.items():
    res = []
    for und, (bars, vols, vix) in hist.items():
        cfg = {**uv.research_cfg(und), "allow_overnight": False, **ch}
        for d in sorted({b["time"].date() for b in bars})[11:]:
            for r in at.replay_day(d, bars, vols, vix, master, cfg).results:
                res.append({"mkt": at.market_for(und), "day": str(d), "R": r["pnl"] / r["risk"] if r["risk"] else 0,
                            "reason": r["reason"]})
    out[name] = res
    print(name, len(res), flush=True)
json.dump(out, open("data/lab/variants.json", "w"))
