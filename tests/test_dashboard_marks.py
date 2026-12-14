import datetime as dt

from kavach import dashboard, journal


def test_open_autopilot_trade_shows_live_value_and_pnl(monkeypatch):
    # expiry relative to today: the mark is priced with the real clock, so a fixed date
    # turns into an expired option (worth only intrinsic) once that date passes
    exp = dt.date.today() + dt.timedelta(days=5)
    held = {"positions": [{"contract": {"symbol": f"UBER{exp:%y%m%d}P00063000", "token": "", "expiry": exp.isoformat(),
                                        "strike": 63.0, "kind": "PE", "lot": 100, "exchange": "OPRA", "market": "US"},
                           "lots": 3, "entry": 1.27, "stop": 0.95, "target": 1.91,
                           "entry_time": "2026-12-08T12:50:00-05:00", "peak": 1.27, "trade_id": 6}]}
    monkeypatch.setattr(journal, "state_get", lambda k, d=None: held if "UBER" in k else d)
    monkeypatch.setattr(dashboard, "live_price", lambda s: 62.0)
    monkeypatch.setattr(dashboard, "cached", lambda key, ttl, fn: 0.40 if key.startswith("iv:") else fn())
    m = dashboard._live_marks("UBER", "US", dt.date(2026, 12, 8))[6]
    assert m["stop"] == 0.95 and m["target"] == 1.91 and m["spot"] == 62.0
    assert m["mark"] > 1.0                                   # in-the-money put keeps value
    assert m["unrealized"] == round((m["mark"] - 1.27) * 300, 2)
    assert dashboard._live_marks("CP", "US", dt.date(2026, 12, 8)) == {}     # nothing open -> nothing shown
