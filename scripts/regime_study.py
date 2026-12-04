"""Market-behaviour study: every backtest trade of the tested names, tagged with what was knowable
at entry (gap, opening-range width, VIX, time, prior trend) plus how the day actually moved."""
import json, pickle, sys, os, statistics as st
sys.path.insert(0, os.getcwd())
from kavach import autotrader as at, universe as uv
from kavach.angelone import scrip_master

master = scrip_master()
names = uv.qualified("IN") + uv.qualified("US")
cache = "data/lab/hist-cache.pkl"
os.makedirs("data/lab", exist_ok=True)
hist = pickle.load(open(cache, "rb")) if os.path.exists(cache) else {}
rows, days_out = [], []
for und in names:
    try:
        if und not in hist:
            hist[und] = at.load_history(und)
            pickle.dump(hist, open(cache, "wb"))
        bars, vols, vix = hist[und]
        cfg = uv.research_cfg(und)
        cfg["allow_overnight"] = False
        days = sorted({b["time"].date() for b in bars})
        byd = {d: [b for b in bars if b["time"].date() == d] for d in days}
        for i, d in enumerate(days[11:], start=11):
            prev = days[i - 10:i]
            adr = st.mean(max(b["high"] for b in byd[p]) - min(b["low"] for b in byd[p]) for p in prev)
            t = byd[d]
            if len(t) < 20 or adr <= 0:
                continue
            pc = byd[days[i - 1]][-1]["close"]
            n = cfg["opening_range_min"] // 5
            orh, orl = max(b["high"] for b in t[:n]), min(b["low"] for b in t[:n])
            moves = sum(abs(b["close"] - b["open"]) for b in t)
            day = {"und": und, "mkt": at.market_for(und), "day": str(d), "wd": d.weekday(),
                   "gap": (t[0]["open"] - pc) / adr, "orw": (orh - orl) / adr,
                   "eff": abs(t[-1]["close"] - t[0]["open"]) / moves if moves else 0,
                   "dir": 1 if t[-1]["close"] > t[0]["open"] else -1,
                   "rng": (max(b["high"] for b in t) - min(b["low"] for b in t)) / adr,
                   "trend5": (pc - byd[days[i - 5]][-1]["close"]) / adr,
                   "vix": vix.get(d) or vix.get(max([x for x in vix if x < d], default=d)) or 0}
            days_out.append(day)
            eng = at.replay_day(d, bars, vols, vix, master, cfg)
            for r in eng.results:
                s_ = r["symbol"]
                side = "CE" if (s_.endswith("CE") or (not s_.endswith("PE") and s_[-9] == "C")) else "PE"
                rows.append({**day, "side": side, "R": r["pnl"] / r["risk"] if r["risk"] else 0,
                             "hour": r["entry_time"].hour + r["entry_time"].minute / 60,
                             "reason": r["reason"]})
        print(und, "done", len(rows), flush=True)
    except Exception as e:
        print(und, "ERROR", e, flush=True)
json.dump({"trades": rows, "days": days_out}, open("data/lab/regime-study.json", "w"), default=str)
print("saved", len(rows), "trades", len(days_out), "name-days")
