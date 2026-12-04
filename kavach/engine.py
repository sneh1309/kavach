"""Glue: analyse a symbol -> plan -> risk check -> (confirm) -> broker."""
from __future__ import annotations

from . import journal, safety
from .brokers import Broker, format_ticket
from .config import settings
from .data import get_bars, get_news, get_option_chain
from .llm import news_sentiment
from .markets import describe, global_context, is_index, market_of
from .notify import notify
from .risk import Account, account_gates, size_options_trade, size_stock_trade
from .strategy import apply_news, options_plan, stock_plan, technical_signal


def analyze(symbol: str, acct: Account, with_news: bool = True) -> dict:
    cfg = settings()
    symbol = symbol.upper()
    market = market_of(symbol)
    sig = technical_signal(get_bars(symbol))
    st = cfg["strategy"]
    sentiment, macro = None, {"score": 0.0, "risk_multiplier": 1.0, "regime": "off", "drivers": []}
    if st.get("use_global_markets", True):
        macro = global_context(market)
        sig = apply_macro(sig, macro, st.get("global_weight", 0.25))
    # Token saver: only spend an LLM call when the chart already looks tradeable.
    if with_news and sig.direction != "none" and sig.score >= st["min_score_to_trade"] * 0.7:
        sentiment = news_sentiment(symbol, get_news(symbol))
        sig = apply_news(sig, sentiment, st["news_weight"])

    # Global volatility regime scales risk (calm 1.0 ... panic 0 = no new trades)
    mult = macro["risk_multiplier"]
    risk_cfg = {**cfg["risk"], "risk_per_trade_pct": cfg["risk"]["risk_per_trade_pct"] * mult}
    opt_cfg = {**cfg["options"], **cfg.get("options_by_market", {}).get(market, {})}
    opt_cfg["max_premium_risk_pct"] = opt_cfg["max_premium_risk_pct"] * mult

    report = {"symbol": symbol, "market": market, "direction": sig.direction, "score": sig.score,
              "global": describe(macro) if st.get("use_global_markets", True) else "",
              "price": round(sig.price, 2), "atr": round(sig.atr, 2),
              "hv20": round(sig.hv20, 3) if sig.hv20 else None, "notes": sig.notes, "plans": []}
    gates = account_gates(acct, cfg["risk"], symbol)
    if mult == 0:
        gates.append(macro["regime"])
    if st.get("require_confluence", True):
        gates += confluence_problems(sig.direction, sentiment, macro)
    # Edge gate: only trade a symbol+direction whose own history shows positive expectancy.
    # Run only when the trade would otherwise go ahead (keeps scans fast; cached weekly).
    if (st.get("require_backtest_edge", True) and not gates and sig.direction in ("long", "short")
            and sig.score >= st["min_score_to_trade"]):
        from .backtest import edge_check
        edge = edge_check(symbol, sig.direction, cfg)
        report["edge"] = edge["reason"]
        if not edge["ok"]:
            gates.append(edge["reason"])
    if gates:
        report["blocked"] = gates

    # Stock plans: long only (no short-selling stock - unlimited risk) and never for an index,
    # which can't be bought like a share. Bearish signals and indices -> options only.
    if sig.direction == "long" and not is_index(symbol):
        p = stock_plan(sig, cfg["risk"]["atr_stop_multiple"], cfg["risk"]["min_reward_risk"])
        p["market"] = market
        d = size_stock_trade(acct, risk_cfg, p["entry"], p["stop"], p["target"])
        report["plans"].append({**p, "qty": d.qty, "ok": d.ok, "reasons": d.reasons, "risk": d.stats})

    oc = opt_cfg
    if oc["enabled"] and sig.direction in ("long", "short") and market in ("US", "IN"):
        try:
            if market == "IN":
                from .angelone import india_option_chain
                calls, puts = india_option_chain(symbol, sig.price, oc["min_dte"], oc["max_dte"])
            else:
                calls = get_option_chain(symbol, "call", oc["min_dte"], oc["max_dte"])
                puts = get_option_chain(symbol, "put", oc["min_dte"], oc["max_dte"])
            p = options_plan(sig, calls, puts, oc)
        except Exception as e:  # options data is optional
            p, report["options_error"] = None, str(e)[:200]
        if p:
            p["market"] = market
            d = size_options_trade(acct, risk_cfg, oc, p["max_loss_per_contract"],
                                   p["max_profit_per_contract"])
            report["plans"].append({**p, "qty": d.qty, "ok": d.ok, "reasons": d.reasons, "risk": d.stats})

    report["tradeable"] = sig.score >= st["min_score_to_trade"] and not gates
    return report


def apply_macro(sig, macro: dict, weight: float):
    """Global markets agreeing with the trade raise the score; disagreeing lower it."""
    sign = 1 if sig.direction == "long" else -1 if sig.direction == "short" else 0
    s = macro["score"] * sign
    # additive: agreeing markets add up to 100*weight points, disagreeing subtract, neutral = no change
    sig.score = round(max(0, min(100, sig.score + 100 * weight * s)), 1)
    sig.notes.append(f"global markets {macro['score']:+.2f}: {macro['regime']}")
    return sig


def confluence_problems(direction: str, sentiment: dict | None, macro: dict) -> list[str]:
    """Trade only when chart, news and global markets do not clearly disagree.
    Fewer trades, higher hit rate."""
    sign = 1 if direction == "long" else -1 if direction == "short" else 0
    out = []
    if sentiment and sentiment.get("confidence", 0) >= 0.5 and sentiment.get("score", 0) * sign <= -0.2:
        out.append("news disagrees with the chart")
    if macro.get("score", 0) * sign <= -0.3:
        out.append("global markets disagree with the chart")
    return out


def print_report(r: dict) -> None:
    print(f"\n{r['symbol']}  {'₹' if r.get('market') == 'IN' else '$'}{r['price']}  {r['direction'].upper()}  score {r['score']}/100"
          f"  ATR {r['atr']}  HV20 {r['hv20']}")
    for n in r["notes"]:
        print("   -", n)
    if r.get("global"):
        print("   " + r["global"].replace("\n", "\n   "))
    if r.get("edge") and r["edge"] not in r.get("blocked", []):
        print("   EDGE:", r["edge"])
    for b in r.get("blocked", []):
        print("   BLOCKED:", b)
    for i, p in enumerate(r["plans"]):
        tag = "OK " if p["ok"] else "NO "
        print(f"  [{i}] {tag} {p['kind']}  qty={p['qty']}  risk={p['risk']}  {'; '.join(p['reasons'])}")
        if p["ok"]:
            print("      " + format_ticket(p, p["qty"]).replace("\n", "\n      "))
    if "options_error" in r:
        print("   options data unavailable:", r["options_error"])
    if r["tradeable"] and any(p["ok"] for p in r["plans"]):
        print("  => TRADEABLE")
    elif r["tradeable"]:
        why = "an index trades through options; option prices need your Angel One login"             if not r["plans"] else "no plan passed the risk engine"
        print(f"  => signal is good, but no trade can be placed ({why})")
    else:
        print("  => no trade")


def execute(broker: Broker, report: dict, plan_index: int, interactive: bool) -> str:
    cfg = settings()
    plan = report["plans"][plan_index]
    if not report["tradeable"] or not plan["ok"]:
        return "rejected by risk engine"
    if report["symbol"] not in cfg["watchlist"]:
        return f"{report['symbol']} is not in watchlist - refusing"
    ticket = format_ticket(plan, plan["qty"])
    from .brokers import is_manual
    if cfg["require_confirmation"] and not is_manual(market_of(report["symbol"])):
        if not interactive:
            pid = journal.add_pending({"report": report, "plan_index": plan_index})
            notify(f"APPROVAL NEEDED #{pid} {report['symbol']}",
                   ticket + f"\nApprove: python -m kavach approve {pid}")
            return f"queued for approval #{pid}"
        print("\n" + ticket)
        if input(f"\nPlace this {cfg['mode'].upper()} order? type 'yes': ").strip().lower() != "yes":
            return "cancelled by you"
    try:
        safety.check_can_trade()
    except safety.TradingHalted as e:
        return str(e)
    try:
        ref = broker.place(plan, plan["qty"])
        status = "manual" if ref == "manual" else "submitted"
        safety.record_order(True)
    except Exception as e:
        ref, status = str(e)[:200], "error"
        safety.record_order(False, str(e))
    journal.log_trade(cfg["mode"], report["symbol"], plan.get("side", plan.get("strategy")), plan["qty"],
                      plan["kind"], plan, status, ref)
    if status != "manual":
        notify(f"{status.upper()} {report['symbol']}", ticket + f"\nref: {ref}")
    return f"{status}: {ref}"
