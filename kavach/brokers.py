"""Broker adapters. Only brokers with an OFFICIAL trading API are automated.

Wealthsimple and Questrade (retail) have no public order API -> ManualBroker sends you a ticket.
"""
from __future__ import annotations

import time

import requests

from . import safety
from .config import get_secret, live_trading_allowed, settings
from .risk import Account


class Broker:
    name = "base"

    def account(self) -> Account: ...
    def place(self, plan: dict, qty: int) -> str: ...

    # --- used by the exit manager (exits.py)
    def positions(self) -> dict[str, dict]:
        """{symbol: {"qty": float, "price": float, "pnl": float}}"""
        return {}

    def last_price(self, symbol: str) -> float:
        from .data import get_bars
        return get_bars(symbol, days=10).closes[-1]

    def close_stock(self, symbol: str, qty: int, price: float) -> str:
        raise NotImplementedError(f"{self.name}: close {symbol} manually")

    def close_spread(self, legs: list[dict], qty: int, close_value: float | None) -> str:
        raise NotImplementedError(f"{self.name}: close spread manually")


# --------------------------------------------------------------------------- Alpaca
class AlpacaBroker(Broker):
    name = "alpaca"

    def __init__(self):
        paper = get_secret("ALPACA_PAPER", "true").lower() != "false"
        if settings()["mode"] == "live":
            if not live_trading_allowed():
                raise RuntimeError("mode: live but CONFIRM_LIVE is not 'yes' - refusing to trade")
            paper = False
        elif not paper:
            raise RuntimeError("mode is paper but ALPACA_PAPER=false - refusing to use live keys")
        self.base = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"
        self.h = {"APCA-API-KEY-ID": get_secret("ALPACA_API_KEY"),
                  "APCA-API-SECRET-KEY": get_secret("ALPACA_SECRET_KEY")}

    def _req(self, method, path, **kw):
        safety.throttle("alpaca", 3)
        r = requests.request(method, self.base + path, headers=self.h, timeout=20, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Alpaca {r.status_code}: {r.text[:300]}")
        return r.json() if r.text else {}

    def market_open(self) -> bool:
        return bool(self._req("GET", "/v2/clock").get("is_open"))

    def account(self) -> Account:
        a = self._req("GET", "/v2/account")
        pos = self._req("GET", "/v2/positions")
        eq, last = float(a["equity"]), float(a.get("last_equity") or a["equity"])
        from .journal import trades_today
        values: dict[str, float] = {}
        for p in pos:
            und = p["symbol"] if p.get("asset_class") == "us_equity" else p["symbol"][:-15]
            values[und] = values.get(und, 0) + abs(float(p["market_value"]))
        return Account(equity=eq, cash=float(a["cash"]), day_pnl=eq - last,
                       open_positions=len(values), trades_today=trades_today(), position_values=values)

    def place(self, plan: dict, qty: int) -> str:
        if plan["kind"] == "stock":
            body = {"symbol": plan["symbol"], "qty": str(qty), "side": plan["side"], "type": "limit",
                    "limit_price": str(plan["entry"]), "time_in_force": "day", "order_class": "bracket",
                    "take_profit": {"limit_price": str(plan["target"])},
                    "stop_loss": {"stop_price": str(plan["stop"])}}
        else:
            body = {"order_class": "mleg", "qty": str(qty), "type": "limit", "time_in_force": "day",
                    "limit_price": str(plan["limit_price"]),
                    "legs": [{"symbol": l["symbol"], "side": l["side"], "ratio_qty": "1",
                              "position_intent": "buy_to_open" if l["side"] == "buy" else "sell_to_open"}
                             for l in plan["legs"]]}
        plan["bracket"] = plan["kind"] == "stock"
        return self._req("POST", "/v2/orders", json=body).get("id", "")

    def positions(self) -> dict[str, dict]:
        return {p["symbol"]: {"qty": float(p["qty"]), "price": float(p["current_price"] or 0),
                              "pnl": float(p["unrealized_pl"] or 0)}
                for p in self._req("GET", "/v2/positions")}

    def close_stock(self, symbol: str, qty: int, price: float) -> str:
        body = {"symbol": symbol, "qty": str(qty), "side": "sell", "type": "limit",
                "limit_price": str(round(price * 0.998, 2)), "time_in_force": "day"}
        return self._req("POST", "/v2/orders", json=body).get("id", "")

    def close_spread(self, legs: list[dict], qty: int, close_value: float | None) -> str:
        # Alpaca mleg: positive limit = net debit, negative = net credit. Closing a spread worth
        # `close_value` per share means we RECEIVE it (credit) -> negative limit. Give up 5%
        # (min 0.05) so the exit actually fills. Verify sign behaviour in PAPER first.
        cv = close_value or 0.0
        limit = round(-(cv - max(0.05, abs(cv) * 0.05)), 2)
        body = {"order_class": "mleg", "qty": str(qty), "type": "limit", "time_in_force": "day",
                "limit_price": str(limit),
                "legs": [{"symbol": l["symbol"], "ratio_qty": "1",
                          "side": "sell" if l["side"] == "buy" else "buy",
                          "position_intent": "sell_to_close" if l["side"] == "buy" else "buy_to_close"}
                         for l in legs]}
        return self._req("POST", "/v2/orders", json=body).get("id", "")


# --------------------------------------------------------------------------- Interactive Brokers
class IBKRBroker(Broker):
    """Canada + US stocks/options. Needs TWS or IB Gateway running with API enabled."""
    name = "ibkr"

    def __init__(self, client_offset: int = 0):
        from ib_async import IB
        port = int(get_secret("IBKR_PORT", "7497"))
        if settings()["mode"] == "live" and not live_trading_allowed():
            raise RuntimeError("mode: live but CONFIRM_LIVE is not 'yes' - refusing to trade")
        if settings()["mode"] != "live" and port in (7496, 4001):
            raise RuntimeError("mode is paper but IBKR_PORT points at a LIVE session - refusing")
        self.ib = IB()
        self.ib.connect(get_secret("IBKR_HOST", "127.0.0.1"), port,
                        clientId=int(get_secret("IBKR_CLIENT_ID", "17")) + client_offset, timeout=15)

    @staticmethod
    def _stock(symbol: str):
        from ib_async import Stock
        if symbol.endswith(".TO"):
            return Stock(symbol[:-3].replace(".", " "), "SMART", "CAD", primaryExchange="TSE")
        return Stock(symbol, "SMART", "USD")

    def account(self) -> Account:
        from .journal import trades_today
        vals = {v.tag: float(v.value) for v in self.ib.accountSummary()
                if v.tag in ("NetLiquidation", "TotalCashValue") and v.value}
        pnl = self.ib.reqPnL(self.ib.managedAccounts()[0])
        self.ib.sleep(1)
        positions = {p.contract.symbol: abs(p.position * p.avgCost) for p in self.ib.positions()}
        return Account(equity=vals.get("NetLiquidation", 0), cash=vals.get("TotalCashValue", 0),
                       day_pnl=float(pnl.dailyPnL or 0), open_positions=len(positions),
                       trades_today=trades_today(), position_values=positions)

    def place(self, plan: dict, qty: int) -> str:
        from ib_async import Bag, ComboLeg, LimitOrder, Option
        from .data import parse_occ
        if plan["kind"] == "stock":
            c = self._stock(plan["symbol"])
            self.ib.qualifyContracts(c)
            action = "BUY" if plan["side"] == "buy" else "SELL"
            orders = self.ib.bracketOrder(action, qty, plan["entry"], plan["target"], plan["stop"])
            trades = [self.ib.placeOrder(c, o) for o in orders]
            return str(trades[0].order.orderId)
        legs = []
        for l in plan["legs"]:
            root, exp, kind, strike = parse_occ(l["symbol"])
            o = Option(root, exp.strftime("%Y%m%d"), strike, "C" if kind == "call" else "P", "SMART", currency="USD")
            self.ib.qualifyContracts(o)
            legs.append(ComboLeg(conId=o.conId, ratio=1, action=l["side"].upper(), exchange="SMART"))
        bag = Bag(symbol=plan["symbol"], exchange="SMART", currency="USD", comboLegs=legs)
        t = self.ib.placeOrder(bag, LimitOrder("BUY", qty, plan["limit_price"]))
        plan["bracket"] = plan["kind"] == "stock"
        return str(t.order.orderId)

    def positions(self) -> dict[str, dict]:
        out = {}
        for p in self.ib.portfolio():
            c = p.contract
            if c.secType == "OPT":
                sym = (f"{c.symbol}{c.lastTradeDateOrContractMonth[2:]}{c.right}"
                       f"{int(round(c.strike * 1000)):08d}")
            else:
                sym = c.symbol
            out[sym] = {"qty": p.position, "price": p.marketPrice, "pnl": p.unrealizedPNL}
        return out

    def close_stock(self, symbol: str, qty: int, price: float) -> str:
        from ib_async import LimitOrder
        c = self._stock(symbol)
        self.ib.qualifyContracts(c)
        return str(self.ib.placeOrder(c, LimitOrder("SELL", qty, round(price * 0.998, 2))).order.orderId)

    def close_spread(self, legs: list[dict], qty: int, close_value: float | None) -> str:
        reversed_legs = [{**l, "side": "sell" if l["side"] == "buy" else "buy"} for l in legs]
        cv = close_value or 0.0
        plan = {"kind": "option_spread", "symbol": "", "legs": reversed_legs,
                "limit_price": round(-(cv - max(0.05, abs(cv) * 0.05)), 2)}
        from .data import parse_occ
        plan["symbol"] = parse_occ(legs[0]["symbol"])[0]
        return self.place(plan, qty)


# --------------------------------------------------------------------------- Manual (Wealthsimple etc.)
# Brokers with no official order API for personal accounts in their country -> tickets.
# Webull: the official OpenAPI serves US accounts only (Dec 2026); Webull Canada has none.
TICKET_APPS = {"manual": "your app", "wealthsimple": "Wealthsimple", "webull": "Webull", "questrade": "Questrade"}


FX_FALLBACK = {("CAD", "USD"): 0.70, ("USD", "CAD"): 1.35}   # conservative if the live rate fails


def convert(amount: float, frm: str, to: str, fx=None) -> float:
    """Money from one currency to another at the live rate (Yahoo, read-only)."""
    if not frm or not to or frm == to:
        return amount
    try:
        if fx is None:
            import yfinance as yf
            fx = lambda a, b: float(yf.Ticker(f"{a}{b}=X").fast_info["last_price"])
        rate = fx(frm, to)
        if not rate or rate <= 0:
            raise ValueError("no rate")
    except Exception:
        rate = FX_FALLBACK.get((frm, to))
        if rate is None:
            raise
    return round(amount * rate, 2)


class ManualBroker(Broker):
    """Never touches your brokerage. Sends you an order ticket to enter yourself."""
    name = "manual"

    def __init__(self, equity: float | None = None, app: str = "manual", market: str | None = None, fx=None):
        self.app = TICKET_APPS.get(app, "your app")
        self.name = app if app in TICKET_APPS else "manual"
        # ticket account balance: config manual_account_equity (e.g. a small live test), else the
        # secret set in `kavach setup`, else 10,000
        base = equity or float(settings().get("manual_account_equity")
                               or get_secret("MANUAL_ACCOUNT_EQUITY", "") or 10000)
        # The ticket account's balance is in its own currency (Webull/Wealthsimple Canada: CAD);
        # a US stock is sized in USD, so convert - otherwise CAD 500 would be treated as USD 500.
        acct_cur = str(settings().get("manual_account_currency", "") or "").upper()
        trade_cur = {"US": "USD", "CA": "CAD", "IN": "INR"}.get(market or "", "")
        self.equity = convert(base, acct_cur, trade_cur, fx) if acct_cur and trade_cur else base

    def account(self) -> Account:
        from .journal import trades_today
        return Account(equity=self.equity, cash=self.equity, trades_today=trades_today())

    def place(self, plan: dict, qty: int) -> str:
        from .notify import notify
        notify(f"ORDER TICKET {plan['symbol']} - place it in {self.app}", format_ticket(plan, qty))
        return "manual"


def format_ticket(plan: dict, qty: int) -> str:
    if plan["kind"] == "stock":
        return (f"{plan['side'].upper()} {qty} {plan['symbol']} LIMIT {plan['entry']}\n"
                f"Stop-loss: {plan['stop']}   Take-profit: {plan['target']}")
    legs = "\n".join(f"  {l['side'].upper()} {qty}x {l['symbol']} (strike {l['strike']})" for l in plan["legs"])
    net = plan["limit_price"]
    cur = money(plan)
    lots = f" (lot {plan['multiplier']})" if plan.get("multiplier", 100) != 100 else ""
    return (f"{plan['strategy']} on {plan['symbol']} exp {plan['expiry']} ({plan['dte']} DTE)\n{legs}\n"
            f"Net limit: {'DEBIT' if net > 0 else 'CREDIT'} {abs(net):.2f}\n"
            f"Max loss {cur}{plan['max_loss_per_contract'] * qty:,.0f} | max profit "
            f"{cur}{plan['max_profit_per_contract'] * qty:,.0f}{lots} | breakeven {plan['breakeven']} | "
            f"P(profit) ~{plan['prob_profit']:.0%}\nExit: {plan['exit_rules']}")


class PaperBroker(Broker):
    """Local simulator for markets whose broker has no paper account (Angel One / India).
    Touches no real account. Fills like a real exchange would:
      * stock BUY LIMIT fills only when a FRESH price is at or below the limit (at that price);
        otherwise it waits, is re-checked by the exit manager, and expires at day end (DAY order)
      * option spreads fill at the worst-case net price (pay the ask, receive the bid)"""
    name = "paper-sim"

    def __init__(self, market: str):
        self.market = market
        default = "500000" if market == "IN" else "10000"
        self.equity = float(get_secret(f"PAPER_EQUITY_{market}", default))

    def account(self) -> Account:
        from .journal import open_trades, trades_today
        opens = {s for _, s, _, _, _ in open_trades() if (s.endswith((".NS", ".BO")) or self.market != "IN")}
        return Account(equity=self.equity, cash=self.equity, open_positions=len(opens),
                       trades_today=trades_today(), position_values={s: 1.0 for s in opens})

    def last_price(self, symbol: str) -> float:
        from .data import live_price
        return live_price(symbol)

    def place(self, plan: dict, qty: int) -> str:
        import datetime as dt
        plan["bracket"] = False
        plan["paper"] = True
        plan["placed_date"] = dt.date.today().isoformat()
        if plan["kind"] == "stock":
            try:
                px = self.last_price(plan["symbol"])
            except Exception:
                px = None
            paper_try_fill(plan, px)
        else:
            plan["filled"] = True
            plan["fill_net"] = plan.get("worst_fill_net", plan.get("limit_price"))
        return f"paper-{int(time.time())}"

    def close_stock(self, symbol, qty, price) -> str:
        return "paper-close"

    def close_spread(self, legs, qty, close_value) -> str:
        return "paper-close"


def paper_try_fill(plan: dict, price: float | None) -> bool:
    """Pure fill rule (tested). A BUY LIMIT fills only if the price is at or below the limit."""
    if plan.get("filled"):
        return True
    if price is not None and plan["side"] == "buy" and price <= plan["entry"]:
        plan["filled"] = True
        plan["fill_price"] = round(price, 2)
        return True
    plan["filled"] = False
    return False


def money(plan: dict) -> str:
    return "₹" if plan.get("symbol", "").endswith((".NS", ".BO")) or plan.get("market") == "IN" else "$"


_cache: dict[str, Broker] = {}


def is_manual(market: str | None) -> bool:
    """Tickets only for this market: everything (mode: manual), or one market set to
    `manual` in broker_by_market (e.g. CA: manual for Wealthsimple while Angel One stays automatic)."""
    cfg = settings()
    if cfg["mode"] == "manual":
        return True
    return bool(market) and cfg.get("broker_by_market", {}).get(market, cfg["broker"]) in TICKET_APPS


def get_broker(symbol: str | None = None) -> Broker:
    """Pick the broker for a symbol's market (config: broker_by_market), else the default."""
    from .markets import market_of
    cfg = settings()
    market = market_of(symbol)
    if is_manual(market if symbol else None) or (not symbol and cfg["broker"] in TICKET_APPS):
        app = "manual" if cfg["mode"] == "manual" else (
            cfg.get("broker_by_market", {}).get(market, cfg["broker"]) if symbol else cfg["broker"])
        return ManualBroker(app=app, market=market if symbol else None)   # tickets only, never logs in
    name = cfg.get("broker_by_market", {}).get(market, cfg["broker"]) if symbol else cfg["broker"]
    no_alpaca_keys = not (get_secret("ALPACA_API_KEY") and get_secret("ALPACA_SECRET_KEY"))
    if cfg["mode"] == "paper" and (name == "angelone" or (name == "alpaca" and no_alpaca_keys)):
        # No paper account available (Angel One has none; Alpaca keys not set up yet):
        # use Kavach's own simulator with live prices. Never touches a real account.
        name = f"paper-{market}"
        _cache.setdefault(name, PaperBroker(market))
    if name not in _cache:  # one session per broker per run (never log in repeatedly)
        if name == "ibkr":
            _cache[name] = IBKRBroker()
        elif name == "angelone":
            from .angelone import AngelOneBroker
            _cache[name] = AngelOneBroker()
        else:
            _cache[name] = AlpacaBroker()
    return _cache[name]
