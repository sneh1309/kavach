import datetime as dt
import json

from kavach import lab
from kavach.universe import PICKERS, lab_picks, trend_alignment

ET = dt.timezone(dt.timedelta(hours=-5))


def _bars(day_closes, today_open, today_close, n_today=6):
    """One 5-min bar per past day (its close), then n_today bars drifting open -> close today."""
    out, d = [], dt.date(2026, 12, 1)
    for c in day_closes:
        out.append({"time": dt.datetime.combine(d, dt.time(15, 55), ET), "open": c, "high": c, "low": c, "close": c})
        d += dt.timedelta(days=1)
    step = (today_close - today_open) / n_today
    for i in range(n_today):
        o = today_open + i * step
        out.append({"time": dt.datetime.combine(d, dt.time(9, 30 + 5 * i), ET), "open": o, "high": o + abs(step),
                    "low": o - abs(step), "close": o + step})
    return out, d


def test_trend_alignment_with_against_and_flat():
    up = [100, 101, 102, 103, 104, 105, 106]
    bars, day = _bars(up, 106, 107)
    assert trend_alignment(bars, day, 30) == 1             # 10-day uptrend, opening range up
    bars, day = _bars(up, 106, 105)
    assert trend_alignment(bars, day, 30) == -1            # opening range against the trend
    bars, day = _bars([100] * 7, 100, 101)
    assert trend_alignment(bars, day, 30) == 0             # no drift
    bars, day = _bars([100, 101, 102], 102, 103)
    assert trend_alignment(bars, day, 30) == 0             # not enough history


def test_trend10_picker_reorders_and_skips_low_volume():
    rows = [{"underlying": "A", "score": 3.0, "rvol": 1.2, "trend_align": -1},
            {"underlying": "B", "score": 2.5, "rvol": 1.0, "trend_align": 1},
            {"underlying": "C", "score": 9.0, "rvol": 0.5, "trend_align": 1},     # volume too low
            {"underlying": "D", "score": 1.0, "rvol": 1.0}]
    assert lab_picks(rows, 2, PICKERS["current"]) == ["A", "B"]
    assert lab_picks(rows, 1, PICKERS["trend10"]) == ["B"]                   # 3.5 beats 2.0
    assert lab_picks(rows, 3, PICKERS["trend10"]) == ["B", "A", "D"]


def test_picker_compare_same_filters_and_skip():
    tl = lambda *rs: [{"side": "CE", "R": r} for r in rs]
    rows = [{"und": "A", "R": -1.0, "trade_list": tl(-1.0), "trend_align": -1,
             "in_play": {"score": 3.0, "rvol": 1.2}},
            {"und": "B", "R": 1.5, "trade_list": tl(2.0, -0.5), "trend_align": 1,
             "in_play": {"score": 2.5, "rvol": 1.0}},
            {"und": "CA1", "R": 5.0, "trade_list": tl(5.0), "trend_align": 1,
             "in_play": {"score": 9.0, "rvol": 3.0}},                            # never tradable live
            {"und": "X", "R": 0, "trade_list": [], "in_play": None}]             # no score: ignored
    out = lab.picker_compare(rows, 1, PICKERS, skip=("CA1",))
    assert out["current"] == {"names": ["A"], "trades": 1, "wins": 0, "R": -1.0}
    assert out["trend10"] == {"names": ["B"], "trades": 2, "wins": 1, "R": 1.5}


def test_week_report_rolls_up_pickers(tmp_path, monkeypatch):
    from kavach import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "lab").mkdir()
    for i, (rc, rt) in enumerate([(-1.0, 1.5), (0.5, -1.0)]):
        day = (dt.date.today() - dt.timedelta(days=i)).isoformat()
        summ = {"picks_R": 0, "avg_R_per_name": 0, "picked": [], "calls": {"R": 0}, "puts": {"R": 0},
                "by_day_type": {}, "pickers": {"current": {"names": [], "trades": 1, "wins": int(rc > 0), "R": rc},
                                               "trend10": {"names": [], "trades": 2, "wins": int(rt > 0), "R": rt}}}
        (tmp_path / "lab" / f"IN-{day}.json").write_text(json.dumps({"summary": summ}), encoding="utf-8")
    rep = lab.week_report("IN")
    assert "picker current (paper re-pick): 2 trades, 50% won, -0.50R" in rep
    assert "picker trend10 (paper re-pick): 4 trades, 25% won, +0.50R" in rep


def test_lab_re_pick_skips_names_the_balance_cannot_afford():
    # 17 Dec India: the re-pick chose SIEMENS/CGPOWER/PATANJALI, all too big for the live balance
    rows = [{"underlying": "SIEMENS", "score": 3.0, "rvol": 1.5, "affordable": False},
            {"underlying": "JIOFIN", "score": 2.4, "rvol": 2.3, "affordable": True},
            {"underlying": "ALKEM", "score": 2.3, "rvol": 1.6}]                   # older rows: no flag
    assert lab_picks(rows, 2, PICKERS["current"]) == ["JIOFIN", "ALKEM"]
