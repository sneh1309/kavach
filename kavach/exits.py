"""Automatic exit manager - runs every 15 minutes during market hours (`kavach manage`).

Options spreads close when ANY of these is true:
  * profit >= close_at_profit_pct of max profit (default 50%)
  * loss   >= close_at_loss_pct of max loss     (default 60%)
  * days to expiry <= close_at_dte              (default 7, avoids expiry-week gamma risk)
  * the underlying breaks the stop level from the original analysis
Stocks without a broker-side bracket (Angel One delivery, manual mode) close at stop or target.
Exits reduce risk, so they run without asking (set exits.auto_close: false to get tickets instead).
"""
from __future__ import annotations

import datetime as dt

from . import journal, safety
from .config import settings
from .notify import notify


def exit_reason_option(plan: dict, pnl: float | None, underlying: float | None, today: dt.date,
                       cfg: dict) -> str | None:
    qty = plan["qty"]
    dte = (dt.date.fromisoformat(plan["expiry"]) - today).days
    if pnl is not None:
        if pnl >= plan["max_profit_per_contract"] * qty * cfg["close_at_profit_pct"] / 100:
            return f"profit target ({pnl:,.0f})"
        if pnl <= -plan["max_loss_per_contract"] * qty * cfg.get("close_at_loss_pct", 60) / 100:
            return f"loss limit ({pnl:,.0f})"
    if dte <= cfg["close_at_dte"]:
        return f"{dte} days to expiry"
    stop = plan.get("underlying_stop")
    if underlying is not None and stop:
        bullish = plan["strategy"].startswith("bull")
        if (bullish and underlying <= stop) or (not bullish and underlying >= stop):
            return f"underlying {underlying} broke stop {stop}"
    return None


def exit_reason_stock(plan: dict, price: float) -> str | None:
    if plan["side"] == "buy":
        if price <= plan["stop"]:
            return f"stop-loss hit ({price} <= {plan['stop']})"
        if price >= plan["target"]:
            return f"target hit ({price} >= {plan['target']})"
    return None


def spread_pnl(plan: dict, positions: dict) -> tuple[float | None, float | None]:
    """(unrealised P&L, value per share to close). None if legs are not all at the broker."""
    pnl, close_value = 0.0, 0.0
    for leg in plan["legs"]:
        p = positions.get(leg["symbol"])
        if not p:
            return None, None
        pnl += p["pnl"]
        close_value += p["price"] if leg["side"] == "buy" else -p["price"]
    return pnl, round(close_value, 2)


def manage(broker, market: str | None = None) -> list[str]:
    """Check open trades. With `market`, only that market's trades (each broker manages its own)."""
    from .markets import market_of
    cfg = settings()
    ocfg = cfg["options"]
    from .brokers import is_manual
    auto_cfg = cfg.get("exits", {}).get("auto_close", True)
    log: list[str] = []
    try:
        positions = broker.positions()
    except Exception as e:
        positions = {}
        log.append(f"positions unavailable: {e}")
    today = dt.date.today()

    for tid, symbol, kind, qty, plan in journal.open_trades():
        if market and market_of(symbol) != market:
            continue
        plan = {**plan, "qty": int(qty)}
        manual = is_manual(market_of(symbol))          # ticket market (e.g. Wealthsimple): send EXIT NOW
        auto = auto_cfg and not manual
        try:
            price = broker.last_price(symbol)
        except Exception:
            price = None

        # Paper orders that have not filled yet: try to fill, or expire at day end (DAY order)
        if plan.get("paper") and kind == "stock" and not plan.get("filled"):
            from .brokers import paper_try_fill
            if paper_try_fill(plan, price):
                journal.update_detail(tid, {k: v for k, v in plan.items() if k != "qty"})
                log.append(f"#{tid} {symbol}: paper BUY filled at {plan['fill_price']}")
            elif plan.get("placed_date", today.isoformat()) < today.isoformat():
                journal.mark_closed(tid, "expired unfilled (DAY order - price never reached the limit)")
                log.append(f"#{tid} {symbol}: expired unfilled")
            else:
                log.append(f"#{tid} {symbol}: waiting to fill (price {price} > limit {plan['entry']})")
            continue

        if kind == "stock":
            if plan.get("bracket") or price is None:
                continue  # broker-side stop/target already protects it
            why = exit_reason_stock(plan, price)
            if why:
                plan["exit_price"] = round(price, 2)
                journal.update_detail(tid, {k: v for k, v in plan.items() if k != "qty"})
                log.append(_close(broker, tid, symbol, why, auto,
                                  lambda: broker.close_stock(symbol, plan["qty"], price),
                                  f"SELL {plan['qty']} {symbol} LIMIT ~{price}"))
            continue

        pnl, close_value = spread_pnl(plan, positions) if positions else (None, None)
        if positions and pnl is None and not manual:
            journal.mark_closed(tid, "legs no longer at broker (closed, expired or assigned)")
            log.append(f"#{tid} {symbol}: legs gone at broker - marked closed")
            continue
        why = exit_reason_option(plan, pnl, price, today, ocfg)
        if why:
            legs = ", ".join(f"{'SELL' if l['side'] == 'buy' else 'BUY'} {l['symbol']}" for l in plan["legs"])
            log.append(_close(broker, tid, symbol, why, auto,
                              lambda: broker.close_spread(plan["legs"], plan["qty"], close_value),
                              f"CLOSE {plan['strategy']} x{plan['qty']}: {legs}"))
    return log or ["nothing to close"]


def _close(broker, tid, symbol, why, auto, action, ticket) -> str:
    if not auto:
        notify(f"EXIT NOW {symbol}", f"{why}\n{ticket}")
        return f"#{tid} {symbol}: exit ticket sent ({why})"
    try:
        safety.check_can_trade()
        ref = action()
        safety.record_order(True)
        journal.mark_closed(tid, f"{why} ref {ref}")
        notify(f"CLOSED {symbol}", f"{why}\n{ticket}\nref {ref}")
        return f"#{tid} {symbol}: closed ({why})"
    except safety.TradingHalted as e:
        notify(f"EXIT BLOCKED {symbol}", f"{why}\n{e}\nClose it manually:\n{ticket}")
        return f"#{tid} {symbol}: {e}"
    except Exception as e:
        safety.record_result(False, str(e))
        notify(f"EXIT FAILED {symbol}", f"{why}\n{e}\nClose it manually:\n{ticket}")
        return f"#{tid} {symbol}: exit failed {e}"
