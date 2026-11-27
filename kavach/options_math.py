"""Options pricing and risk math (Black-Scholes, Greeks, spreads). No LLM."""
from __future__ import annotations

import math
from dataclasses import dataclass

SQRT2 = math.sqrt(2.0)


def norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / SQRT2))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _d1_d2(S, K, T, r, sigma):
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    return d1, d1 - sigma * math.sqrt(T)


def bs_price(S: float, K: float, T: float, r: float, sigma: float, kind: str) -> float:
    if T <= 0 or sigma <= 0:
        return max(S - K, 0) if kind == "call" else max(K - S, 0)
    d1, d2 = _d1_d2(S, K, T, r, sigma)
    if kind == "call":
        return S * norm_cdf(d1) - K * math.exp(-r * T) * norm_cdf(d2)
    return K * math.exp(-r * T) * norm_cdf(-d2) - S * norm_cdf(-d1)


@dataclass
class Greeks:
    price: float
    delta: float
    gamma: float
    theta_per_day: float
    vega_per_1pct: float
    prob_itm: float


def greeks(S: float, K: float, T: float, r: float, sigma: float, kind: str) -> Greeks:
    T = max(T, 1e-6)
    d1, d2 = _d1_d2(S, K, T, r, sigma)
    price = bs_price(S, K, T, r, sigma, kind)
    gamma = norm_pdf(d1) / (S * sigma * math.sqrt(T))
    vega = S * norm_pdf(d1) * math.sqrt(T) / 100
    if kind == "call":
        delta = norm_cdf(d1)
        theta = (-S * norm_pdf(d1) * sigma / (2 * math.sqrt(T)) - r * K * math.exp(-r * T) * norm_cdf(d2)) / 365
        p_itm = norm_cdf(d2)
    else:
        delta = norm_cdf(d1) - 1
        theta = (-S * norm_pdf(d1) * sigma / (2 * math.sqrt(T)) + r * K * math.exp(-r * T) * norm_cdf(-d2)) / 365
        p_itm = norm_cdf(-d2)
    return Greeks(price, delta, gamma, theta, vega, p_itm)


def implied_vol(price: float, S: float, K: float, T: float, r: float, kind: str) -> float | None:
    """Bisection - robust, always converges if a solution exists."""
    intrinsic = max(S - K, 0) if kind == "call" else max(K - S, 0)
    if price <= intrinsic or T <= 0:
        return None
    lo, hi = 1e-4, 5.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, r, mid, kind) > price:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-6:
            break
    return (lo + hi) / 2


def expected_move(S: float, sigma: float, days: int) -> float:
    """1 standard-deviation move (~68% of outcomes stay inside)."""
    return S * sigma * math.sqrt(days / 365)


@dataclass
class SpreadRisk:
    name: str
    net_price: float          # + debit paid / - credit received, per share
    max_loss: float           # per contract ($, x100)
    max_profit: float         # per contract ($, x100)
    breakeven: float
    prob_profit: float        # risk-neutral estimate at expiry
    reward_risk: float


def vertical_spread(S: float, T: float, r: float, sigma: float, kind: str,
                    long_strike: float, long_price: float,
                    short_strike: float, short_price: float, multiplier: int = 100) -> SpreadRisk:
    """Any 2-leg vertical (debit or credit). Prices are per-share; money is per contract/lot."""
    m = multiplier
    width = abs(long_strike - short_strike)
    net = long_price - short_price            # >0 debit, <0 credit
    if net > 0:
        max_loss, max_profit = net * m, (width - net) * m
    else:
        max_loss, max_profit = (width + net) * m, -net * m
    if kind == "call":
        breakeven = long_strike + net if net > 0 else short_strike - net
        bullish = long_strike < short_strike
    else:
        breakeven = long_strike - net if net > 0 else short_strike + net
        bullish = long_strike < short_strike
    # probability S_T ends beyond breakeven in the profitable direction
    T = max(T, 1e-6)
    _, d2 = _d1_d2(S, breakeven, T, r, sigma)
    pop = norm_cdf(d2) if bullish else norm_cdf(-d2)
    is_debit = net > 0
    name = f"{'bull' if bullish else 'bear'} {kind} {'debit' if is_debit else 'credit'} spread"
    return SpreadRisk(name, round(net, 2), round(max_loss, 2), round(max_profit, 2),
                      round(breakeven, 2), round(pop, 3),
                      round(max_profit / max_loss, 2) if max_loss > 0 else 0.0)


def long_option(S: float, T: float, r: float, sigma: float, kind: str, strike: float, price: float) -> SpreadRisk:
    breakeven = strike + price if kind == "call" else strike - price
    _, d2 = _d1_d2(S, breakeven, max(T, 1e-6), r, sigma)
    pop = norm_cdf(d2) if kind == "call" else norm_cdf(-d2)
    return SpreadRisk(f"long {kind}", price, price * 100, math.inf if kind == "call" else (strike - price) * 100,
                      round(breakeven, 2), round(pop, 3), 0.0)
