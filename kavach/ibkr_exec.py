"""Autopilot orders on Interactive Brokers (official TWS / IB Gateway API via ib_async).

Same contract as the Angel One executor:
  open   LIMIT BUY of the option -> once filled, a STOP-LIMIT SELL sits AT IBKR immediately,
         so a PC, power or internet failure still leaves every position protected
  move_stop  modifies that broker stop as the trailing stop rises
  poll   if IBKR's stop already sold it, report the fill (the engine books it, never sells twice)
  close  cancels the broker stop, then sells (limit first, market if it doesn't fill)

Works with the IBKR PAPER account (TWS/Gateway paper port 7497/4002), which uses real IBKR order
handling with no money at risk: run that first. Live needs mode: live + CONFIRM_LIVE=yes +
autotrader_us.live: true + a proven edge, like India.
US option prices need IBKR's "US Options (OPRA)" market-data subscription; without it delayed
prices are used for decisions, and the order limits still protect each fill.
"""
from __future__ import annotations

import math
import time
import zlib

from . import journal, safety

TICK = 0.05          # a multiple of every US option tick size, so prices are always valid


def tick(price: float, up: bool = False) -> float:
    f = math.ceil if up else math.floor
    return round(max(TICK, f(round(price / TICK, 6)) * TICK), 2)


def _orders():
    from ib_async import LimitOrder, MarketOrder, StopLimitOrder
    return {"limit": LimitOrder, "stop_limit": StopLimitOrder, "market": MarketOrder}


def _option(c):
    from ib_async import Option
    return Option(c.symbol[:-15], c.expiry.strftime("%Y%m%d"), float(c.strike),
                  "C" if c.kind == "CE" else "P", "SMART", "100", "USD")


class IBKRExecutor:
    """`ib` / `orders` / `make_option` can be injected (tests); by default a real IB connection."""

    def __init__(self, cfg: dict, ib=None, orders=None, make_option=None, wait_s: int = 45, exit_wait_s: int = 30):
        self.cfg = cfg
        if ib is None:
            from .brokers import IBKRBroker
            # each underlying's session runs in its own process: give each its own API client id
            ib = IBKRBroker(client_offset=1 + zlib.crc32(cfg["underlying"].encode()) % 80).ib
            ib.reqMarketDataType(3)            # live data if subscribed, else IBKR's delayed data
        self.ib = ib
        self.o = orders or _orders()
        self.make_option = make_option or _option
        self.wait_s, self.exit_wait_s = wait_s, exit_wait_s
        self.tif = "GTC" if cfg.get("allow_overnight") else "DAY"
        self.sl_orders: dict = {}          # trade_id -> IBKR Trade of the protective stop
        self._contracts: dict = {}

    # ---------------------------------------------------------------- helpers
    def _contract(self, c):
        if c.symbol not in self._contracts:
            oc = self.make_option(c)
            self.ib.qualifyContracts(oc)
            if not getattr(oc, "conId", 0):            # IBKR doesn't list it: never send an order for it
                raise RuntimeError(f"{c.symbol} is not a listed IBKR contract")
            self._contracts[c.symbol] = oc
        return self._contracts[c.symbol]

    def verify(self, c) -> tuple[bool, str]:
        """Before every buy: the exact contract must exist at IBKR and be quoting a live, tight market."""
        from .autotrader import quote_ok
        try:
            oc = self._contract(c)
            t = self.ib.reqTickers(oc)[0]
        except Exception as e:
            return False, str(e)
        return quote_ok(getattr(t, "bid", 0), getattr(t, "ask", 0), self.cfg.get("max_spread_pct", 25.0))

    def ltp(self, c) -> float:
        t = self.ib.reqTickers(self._contract(c))[0]
        px = t.marketPrice()
        if px is None or px != px or px <= 0:           # NaN / missing: fall back to last close
            px = getattr(t, "close", 0) or 0
        return float(px)

    def _place(self, c, order):
        safety.check_can_trade()
        try:
            tr = self.ib.placeOrder(self._contract(c), order)
        except Exception as e:
            safety.record_order(False, str(e))
            raise
        safety.record_order(True)
        return tr

    def _wait(self, tr, seconds: int) -> float | None:
        end = time.time() + seconds
        while True:                                  # always look at least once (instant fills)
            st = tr.orderStatus.status
            if st == "Filled":
                return float(tr.orderStatus.avgFillPrice)
            if st in ("Cancelled", "ApiCancelled", "Inactive"):
                raise RuntimeError(f"IBKR {st}: " + "; ".join(getattr(e, "message", "") for e in tr.log[-2:]))
            if time.time() >= end:
                return None
            self.ib.sleep(1)

    # ---------------------------------------------------------------- overnight hand-over
    def sl_ref(self, trade_id):
        tr = self.sl_orders.get(trade_id)
        return tr.order.orderId if tr else None

    def restore_sl(self, trade_id, ref) -> None:
        """Next morning: find yesterday's GTC stop at IBKR again (same API client id per underlying)."""
        for tr in self.ib.openTrades():
            if tr.order.orderId == ref:
                self.sl_orders[trade_id] = tr
                return

    # ---------------------------------------------------------------- the executor contract
    def open(self, c, lots, price, reason):
        limit = tick(max(self.ltp(c), price) * 1.005, up=True)
        o = self.o["limit"]("BUY", lots, limit)
        o.tif = "DAY"
        tr = self._place(c, o)
        fill = self._wait(tr, self.wait_s)
        if fill is None:
            self.ib.cancelOrder(o)
            raise RuntimeError(f"entry not filled within {self.wait_s} s at {limit} - cancelled, nothing bought")
        stop = tick(fill * (1 - self.cfg["stop_loss_pct"] / 100))
        sl = self.o["stop_limit"]("SELL", lots, tick(stop * 0.9), stop)
        sl.tif = self.tif
        sl_tr = self._place(c, sl)
        qty = lots * c.lot
        tid = journal.log_trade("live", c.symbol, "buy", qty, "option_intraday",
                                {"contract": {**c.__dict__, "expiry": c.expiry.isoformat()}, "entry": fill,
                                 "reason": reason, "broker": "ibkr", "sl_order": sl.orderId},
                                "submitted", str(o.orderId))
        self.sl_orders[tid] = sl_tr
        return fill, tid

    def poll(self, p) -> float | None:
        tr = self.sl_orders.get(p.trade_id)
        if not tr:
            return None
        self.ib.sleep(0.2)                           # let ib_async process pending order updates
        if tr.orderStatus.status != "Filled":
            return None
        self.sl_orders.pop(p.trade_id, None)
        fill = float(tr.orderStatus.avgFillPrice or p.stop)
        if p.trade_id:
            journal.update_detail(p.trade_id, {"contract": {**p.contract.__dict__, "expiry": p.contract.expiry.isoformat()},
                                               "entry": p.entry, "exit_price": fill, "reason": "stop-loss at broker"})
            journal.mark_closed(p.trade_id, f"stop-loss executed at IBKR @ {fill:.2f}")
        return fill

    def move_stop(self, p) -> None:
        tr = self.sl_orders.get(p.trade_id)
        if not tr or tr.orderStatus.status == "Filled":
            return
        tr.order.auxPrice = tick(p.stop)
        tr.order.lmtPrice = tick(p.stop * 0.9)
        self.ib.placeOrder(self._contract(p.contract), tr.order)      # same orderId = modify

    def close(self, p, price, reason):
        tr = self.sl_orders.pop(p.trade_id, None)
        if tr and tr.orderStatus.status != "Filled":
            self.ib.cancelOrder(tr.order)
        elif tr:                                     # the broker stop already sold it: never sell twice
            return float(tr.orderStatus.avgFillPrice)
        lots = p.qty // p.contract.lot
        o = self.o["limit"]("SELL", lots, tick(min(self.ltp(p.contract) or price, price) * 0.99))
        o.tif = "DAY"
        sell = self._place(p.contract, o)
        fill = self._wait(sell, self.exit_wait_s)
        if fill is None:                             # an exit must happen: cancel and sell at market
            self.ib.cancelOrder(o)
            sell = self._place(p.contract, self.o["market"]("SELL", lots))
            fill = self._wait(sell, self.exit_wait_s) or price
        if p.trade_id:
            journal.update_detail(p.trade_id, {"contract": {**p.contract.__dict__, "expiry": p.contract.expiry.isoformat()},
                                               "entry": p.entry, "exit_price": fill, "reason": reason})
            journal.mark_closed(p.trade_id, f"{reason} @ {fill:.2f}")
        return fill
