# Options trading

## Rules Kavach never breaks

* **Defined risk only.** Every trade is a vertical spread with a known maximum loss. No naked selling.
* **Liquidity filter.** The bid/ask spread must be ≤ 10% (US) / ≤ 5% (India), and the premium must be above a minimum.
* **Worst-case pricing.** Max loss is calculated as if you pay the ask and receive the bid.
* **Lot sizes.** India quantities are whole lots (NIFTY, BANKNIFTY and stock lots read daily from Angel One).

## Which spread

| Signal | Options cheap (IV ≤ 1.2 × realised vol) | Options expensive (IV > 1.2 × realised vol) |
|---|---|---|
| Bullish | **Bull call debit** (buy ~0.55Δ call, sell the next strike up) | **Bull put credit** (sell ~0.30Δ put, buy the next strike down) |
| Bearish | **Bear put debit** | **Bear call credit** |

`options.style: credit_only` always sells premium (higher win rate, smaller wins). `debit_only` always buys.

## Every ticket shows

Greeks (delta from the broker, or Black-Scholes for India), implied vs realised volatility, expected move,
**max loss, max profit, breakeven, P(profit)**, and the exit rules.

## Automatic exits (`kavach manage`, every 15 min)

| Exit when | Default |
|---|---|
| Profit ≥ X% of max profit | 50% |
| Loss ≥ X% of max loss | 60% |
| Days to expiry ≤ N | 7 (US), 3 (India) |
| Underlying crosses the stop from the original analysis | 1.5 × ATR |

`exits.auto_close: false` sends you **EXIT NOW** tickets instead of closing automatically.

## Sizing

Contracts (lots) = floor( `max_premium_risk_pct` (2%) × account × volatility multiplier ÷ max loss per contract ).
If one contract is already over budget, there is no trade.
