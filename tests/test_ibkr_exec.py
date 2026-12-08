"""IBKR Autopilot executor against a fake IB connection: entry, broker stop, trailing, exits."""
import datetime as dt
from types import SimpleNamespace as NS

import pytest

from kavach import ibkr_exec, journal, safety
from kavach.autotrader import Contract, Position


class Order:
    _next = 100

    def __init__(self, kind, action, qty, lmt=None, aux=None):
        Order._next += 1
        self.orderId, self.orderType, self.action, self.totalQuantity = Order._next, kind, action, qty
        self.lmtPrice, self.auxPrice, self.tif = lmt, aux, ""


ORDERS = {"limit": lambda a, q, p: Order("LMT", a, q, lmt=p),
          "stop_limit": lambda a, q, l, s: Order("STP LMT", a, q, lmt=l, aux=s),
          "market": lambda a, q: Order("MKT", a, q)}


class FakeIB:
    """Fills BUY/SELL limits at their limit unless told not to; stops stay working."""
    def __init__(self, price=2.0, fill_limits=True):
        self.price, self.fill_limits = price, fill_limits
        self.placed, self.cancelled, self.trades = [], [], {}

    def qualifyContracts(self, *c):
        for x in c:                       # like ib_async: a found contract gets IBKR's id filled in
            x.conId = 1
        return c

    def reqTickers(self, c):
        return [NS(marketPrice=lambda: self.price, close=self.price, bid=self.price * 0.97, ask=self.price * 1.03)]

    def placeOrder(self, contract, order):
        if order.orderId in self.trades:                       # modify
            self.placed.append(("modify", order.orderType, order.auxPrice))
            return self.trades[order.orderId]
        filled = order.orderType == "MKT" or (order.orderType == "LMT" and self.fill_limits)
        st = NS(status="Filled" if filled else "Submitted",
                avgFillPrice=order.lmtPrice if order.orderType == "LMT" else self.price)
        tr = NS(order=order, orderStatus=st, log=[])
        self.trades[order.orderId] = tr
        self.placed.append((order.action, order.orderType, order.lmtPrice, order.auxPrice, order.tif))
        return tr

    def cancelOrder(self, order):
        self.cancelled.append(order.orderId)
        self.trades[order.orderId].orderStatus.status = "Cancelled"

    def sleep(self, s=0):
        pass

    def openTrades(self):
        return [t for t in self.trades.values() if t.orderStatus.status == "Submitted"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    rows = {}
    monkeypatch.setattr(journal, "log_trade", lambda *a, **k: rows.setdefault("n", 0) or 7)
    monkeypatch.setattr(journal, "update_detail", lambda *a, **k: None)
    monkeypatch.setattr(journal, "mark_closed", lambda *a, **k: None)
    monkeypatch.setattr(safety, "check_can_trade", lambda: None)
    monkeypatch.setattr(safety, "record_order", lambda *a, **k: None)


CFG = {"underlying": "SPY", "stop_loss_pct": 25, "allow_overnight": False}
C = Contract("SPY261207C00731000", "", dt.date(2026, 12, 7), 731.0, "CE", 100, "OPRA", "US")


def make(price=2.0, fill=True, wait=0):
    ib = FakeIB(price, fill)
    return ibkr_exec.IBKRExecutor(CFG, ib=ib, orders=ORDERS, make_option=lambda c: c, wait_s=wait, exit_wait_s=0), ib


def test_tick_rounding_is_always_a_valid_option_price():
    assert ibkr_exec.tick(2.137) == 2.10 and ibkr_exec.tick(2.101, up=True) == 2.15
    assert ibkr_exec.tick(0.01) == 0.05                       # never zero


def test_entry_places_a_protective_stop_at_the_broker():
    ex, ib = make(price=2.00)
    fill, tid = ex.open(C, 2, 1.98, "test")
    assert fill == 2.05                                       # limit 2.00 * 1.005 rounded up to a tick
    buy, stop = ib.placed
    assert buy[:3] == ("BUY", "LMT", 2.05) and buy[4] == "DAY"
    assert stop[:2] == ("SELL", "STP LMT") and stop[3] == 1.50 and stop[2] == 1.35   # 25% stop, limit 10% below
    assert stop[4] == "DAY" and ex.sl_ref(tid) is not None


def test_unfilled_entry_is_cancelled_and_nothing_is_bought():
    ex, ib = make(fill=False)
    with pytest.raises(RuntimeError, match="not filled"):
        ex.open(C, 1, 2.0, "test")
    assert ib.cancelled and len(ib.placed) == 1               # no stop placed for a position we don't hold


def test_trailing_stop_modifies_the_same_broker_order():
    ex, ib = make()
    fill, tid = ex.open(C, 1, 2.0, "test")
    p = Position(C, 1, fill, 1.5, 3.0, None, fill, trade_id=tid)
    p.stop = 2.33
    ex.move_stop(p)
    assert ib.placed[-1] == ("modify", "STP LMT", 2.30)


def test_broker_stop_fill_is_reported_and_close_never_sells_twice():
    ex, ib = make()
    fill, tid = ex.open(C, 1, 2.0, "test")
    p = Position(C, 1, fill, 1.5, 3.0, None, fill, trade_id=tid)
    assert ex.poll(p) is None                                 # stop still working
    stop_tr = ex.sl_orders[tid]
    stop_tr.orderStatus.status, stop_tr.orderStatus.avgFillPrice = "Filled", 1.48
    assert ex.poll(p) == 1.48
    n = len(ib.placed)
    ex.sl_orders[tid] = stop_tr                               # even if asked to close afterwards...
    assert ex.close(p, 1.4, "square-off") == 1.48 and len(ib.placed) == n   # ...no second SELL


def test_close_cancels_the_stop_then_sells_and_falls_back_to_market():
    ex, ib = make()
    fill, tid = ex.open(C, 1, 2.0, "test")
    p = Position(C, 1, fill, 1.5, 3.0, None, fill, trade_id=tid)
    ib.fill_limits = False                                    # the limit sell doesn't fill
    out = ex.close(p, 2.6, "target")
    assert ex.sl_orders == {} and len(ib.cancelled) == 2      # the stop, then the unfilled limit
    assert ib.placed[-1][:2] == ("SELL", "MKT") and out == 2.0


def test_overnight_stop_is_found_again_next_morning():
    ex, ib = make()
    ex.tif = "GTC"
    fill, tid = ex.open(C, 1, 2.0, "test")
    ref = ex.sl_ref(tid)
    ex2 = ibkr_exec.IBKRExecutor(CFG, ib=ib, orders=ORDERS, make_option=lambda c: c)
    ex2.restore_sl(tid, ref)
    assert ex2.sl_orders[tid].order.orderId == ref and ib.placed[1][4] == "GTC"


def test_verify_passes_a_listed_quoting_contract_and_rejects_a_dead_one():
    ex, ib = make()
    c = C
    ok, why = ex.verify(c)
    assert ok, why
    ib.price = 0                                    # no market: bid/ask 0
    ex._contracts.clear()
    assert not ex.verify(c)[0]
