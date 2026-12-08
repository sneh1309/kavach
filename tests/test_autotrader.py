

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


def test_quote_check_before_buying():
    from kavach.autotrader import quote_ok
    assert quote_ok(1.20, 1.30)[0]                               # live, tight market
    assert not quote_ok(0, 1.30)[0]                              # no bid
    assert not quote_ok(float("nan"), 1.3)[0]                    # missing data
    assert not quote_ok(1.40, 1.30)[0]                           # crossed
    ok, why = quote_ok(0.50, 1.00)                               # 67% spread
    assert not ok and "spread" in why


def test_snap_stays_near_the_money():
    import datetime as dt
    from kavach.autotrader import Contract, snap_to_listed
    want = Contract("X261218P00093000", "", dt.date(2026, 12, 18), 93.0, "PE", 100, "OPRA", "US")
    far_only = snap_to_listed(want, "X", [dt.date(2026, 12, 18)], lambda e: [60.0, 120.0])
    assert far_only.strike == 93.0          # no liquid strike nearby -> keep it; the pre-buy check then skips it


def test_engine_skips_when_contract_check_fails():
    import datetime as dt
    from kavach.autotrader import Contract, DayEngine, PaperExecutor, Setup, DEFAULTS
    c = Contract("CP261211P00093000", "", dt.date(2026, 12, 11), 93.0, "PE", 100, "OPRA", "US")
    ex = PaperExecutor()
    ex.verify = lambda c: (False, "not listed")
    logs = []
    eng = DayEngine({**DEFAULTS, "underlying": "CP", "capital": 10000}, [], lambda c, s, t: 1.3, ex,
                    lambda t, m: logs.append(m), chooser=lambda spot, kind, d: c)
    eng._enter(Setup("PE", 80, ["test"]), 92.0, dt.datetime(2026, 12, 8, 11, 25))
    assert not eng.positions and any("contract check failed" in m for m in logs)


def test_ibkr_refuses_unlisted_contract():
    import datetime as dt
    import pytest
    from kavach.autotrader import Contract
    from kavach.ibkr_exec import IBKRExecutor

    class FakeIB:
        def qualifyContracts(self, oc):           # IBKR found nothing: conId stays 0
            return []

    class Opt:
        conId = 0
    ex = IBKRExecutor({"underlying": "CP"}, ib=FakeIB(), orders={}, make_option=lambda c: Opt())
    c = Contract("CP261211P00093000", "", dt.date(2026, 12, 11), 93.0, "PE", 100, "OPRA", "US")
    ok, why = ex.verify(c)
    assert not ok and "not a listed" in why
    with pytest.raises(RuntimeError):
        ex._contract(c)


def _angel(resp, ltp=5.0, raise_depth=False):
    import types
    from kavach.autopilot import AngelExecutor

    def md(mode, tokens):
        if raise_depth:
            raise RuntimeError("depth down")
        return resp
    ex = AngelExecutor.__new__(AngelExecutor)
    ex.cfg = {}
    ex.api = types.SimpleNamespace(getMarketData=md,
                                   ltpData=lambda e, s, t: {"status": True, "data": {"ltp": ltp}})
    return ex


def _depth(bid, ask):
    return {"status": True, "data": {"fetched": [{"symbolToken": "123", "depth": {
        "buy": [{"price": bid, "quantity": 75}], "sell": [{"price": ask, "quantity": 75}]}}]}}


def test_angel_verify_checks_the_real_spread(monkeypatch):
    import datetime as dt
    import kavach.angelone as ao
    from kavach.autotrader import Contract
    monkeypatch.setattr(ao, "_call", lambda f, *a, **k: f(*a, **k))
    c = Contract("NIFTY09DEC2625800CE", "123", dt.date(2026, 12, 9), 25800.0, "CE", 75)
    assert _angel(_depth(101.0, 102.5)).verify(c)[0]                     # tight NIFTY option: buy
    ok, why = _angel(_depth(3.0, 9.0)).verify(c)                          # 100% spread: skip
    assert not ok and "spread" in why
    assert not _angel(_depth(0, 9.0)).verify(c)[0]                        # nobody bidding: skip
    ok, why = _angel(None, raise_depth=True).verify(c)                    # depth call failed: last price fallback
    assert ok and "spread unchecked" in why
    assert not _angel(None, ltp=0, raise_depth=True).verify(c)[0]        # and no price at all: skip
    assert not _angel(_depth(1, 2)).verify(Contract("X", "", dt.date(2026, 12, 9), 1.0, "CE", 1))[0]  # no token
