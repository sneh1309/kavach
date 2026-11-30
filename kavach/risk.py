"""Risk engine. Every order passes through check_* before it can reach a broker.

All functions are deterministic and unit-tested; they never call an LLM.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class Account:
    equity: float
    cash: float
    day_pnl: float = 0.0          # realised + unrealised P&L today
    open_positions: int = 0
    trades_today: int = 0
    position_values: dict[str, float] = field(default_factory=dict)


@dataclass
class Decision:
    ok: bool
    qty: int = 0
    reasons: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def reject(self, why: str) -> "Decision":
        self.ok = False
        self.qty = 0
        self.reasons.append(why)
        return self


def account_gates(acct: Account, risk: dict, symbol: str | None = None) -> list[str]:
    """Portfolio-level rules that block ANY new trade."""
    problems = []
    if acct.equity <= 0:
        problems.append("account equity unavailable")
        return problems
    if acct.day_pnl <= -acct.equity * risk["max_daily_loss_pct"] / 100:
        problems.append(f"KILL SWITCH: daily loss limit {risk['max_daily_loss_pct']}% hit")
    if acct.open_positions >= risk["max_open_positions"]:
        problems.append(f"max open positions ({risk['max_open_positions']}) reached")
    if acct.trades_today >= risk["max_trades_per_day"]:
        problems.append(f"max trades per day ({risk['max_trades_per_day']}) reached")
    if symbol and symbol in acct.position_values:
        problems.append(f"already holding {symbol}")
    return problems


def size_stock_trade(acct: Account, risk: dict, entry: float, stop: float, target: float) -> Decision:
    """Fixed-fractional sizing: lose at most risk_per_trade_pct if the stop hits."""
    d = Decision(ok=True)
    for p in account_gates(acct, risk):
        d.reject(p)
    if not d.ok:
        return d

    per_share_risk = abs(entry - stop)
    if per_share_risk <= 0:
        return d.reject("stop equals entry")
    reward = abs(target - entry)
    rr = reward / per_share_risk
    if rr < risk["min_reward_risk"] - 0.01:   # tolerance: prices are rounded to the tick
        return d.reject(f"reward/risk {rr:.2f} < minimum {risk['min_reward_risk']}")

    risk_budget = acct.equity * risk["risk_per_trade_pct"] / 100
    qty_by_risk = math.floor(risk_budget / per_share_risk)
    qty_by_size = math.floor(acct.equity * risk["max_position_pct"] / 100 / entry)
    spendable = acct.cash - acct.equity * risk["min_cash_buffer_pct"] / 100
    qty_by_cash = math.floor(max(spendable, 0) / entry)
    qty = min(qty_by_risk, qty_by_size, qty_by_cash)
    if qty < 1:
        return d.reject("position size rounds to 0 shares (account too small or stop too wide)")

    d.qty = qty
    d.stats = {
        "max_loss": round(qty * per_share_risk, 2),
        "max_loss_pct": round(qty * per_share_risk / acct.equity * 100, 2),
        "target_profit": round(qty * reward, 2),
        "reward_risk": round(rr, 2),
        "position_value": round(qty * entry, 2),
        "limited_by": min(
            (("risk", qty_by_risk), ("max_position", qty_by_size), ("cash_buffer", qty_by_cash)),
            key=lambda t: t[1],
        )[0],
    }
    return d


def size_options_trade(acct: Account, risk: dict, opt_cfg: dict,
                       max_loss_per_contract: float, max_profit_per_contract: float | None,
                       undefined_risk: bool = False) -> Decision:
    """Size by worst-case loss per contract (already x100 multiplier)."""
    d = Decision(ok=True)
    for p in account_gates(acct, risk):
        d.reject(p)
    if not d.ok:
        return d
    if undefined_risk and opt_cfg.get("defined_risk_only", True):
        return d.reject("undefined-risk option strategy blocked (defined_risk_only)")
    if max_loss_per_contract <= 0:
        return d.reject("invalid max loss")

    budget = acct.equity * opt_cfg["max_premium_risk_pct"] / 100
    qty = math.floor(budget / max_loss_per_contract)
    if qty < 1:
        return d.reject(
            f"one contract risks ${max_loss_per_contract:.0f} > budget ${budget:.0f} "
            f"({opt_cfg['max_premium_risk_pct']}% of account)"
        )
    d.qty = qty
    d.stats = {
        "max_loss": round(qty * max_loss_per_contract, 2),
        "max_loss_pct": round(qty * max_loss_per_contract / acct.equity * 100, 2),
        "max_profit": None if max_profit_per_contract is None else round(qty * max_profit_per_contract, 2),
    }
    if max_profit_per_contract:
        d.stats["reward_risk"] = round(max_profit_per_contract / max_loss_per_contract, 2)
    return d


def expectancy(win_rate: float, avg_win: float, avg_loss: float) -> float:
    """Average $ per trade. Positive = edge (before costs)."""
    return win_rate * avg_win - (1 - win_rate) * abs(avg_loss)


def max_drawdown(equity_curve: list[float]) -> float:
    peak, mdd = -math.inf, 0.0
    for v in equity_curve:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak)
    return mdd
