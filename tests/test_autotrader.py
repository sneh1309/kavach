

def test_live_us_contract_snaps_to_listed_expiry_and_strike():
    import datetime as dt
    from kavach.autotrader import Contract, snap_to_listed
    want = Contract("CP261211P00093000", "", dt.date(2026, 12, 11), 93.0, "PE", 100, "OPRA", "US")
    got = snap_to_listed(want, "CP", [dt.date(2026, 12, 18), dt.date(2027, 1, 15)],
                         lambda e: [87.5, 90.0, 92.5, 95.0])
    assert got.expiry == dt.date(2026, 12, 18)          # CP only lists monthlies: no 11 Dec weekly
    assert got.strike == 92.5                           # $2.50 strikes: 93 doesn't exist
    assert got.symbol == "CP261218P00092500"
    assert snap_to_listed(want, "CP", [], lambda e: []) == want     # chain unknown -> unchanged
