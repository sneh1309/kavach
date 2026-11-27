# Risk management

| Rule | Default | Setting |
|---|---|---|
| Max loss per trade | 1% of account | `risk.risk_per_trade_pct` |
| Max single position | 10% of account | `risk.max_position_pct` |
| **Daily kill switch** | no new trades after −3% today | `risk.max_daily_loss_pct` |
| Max open positions | 5 | `risk.max_open_positions` |
| Max new trades per day | 4 | `risk.max_trades_per_day` |
| Minimum reward : risk | 2 : 1 | `risk.min_reward_risk` |
| Stop distance | 1.5 × ATR(14) | `risk.atr_stop_multiple` |
| Cash always kept | 20% | `risk.min_cash_buffer_pct` |
| Options risk per trade | 2% of account | `options.max_premium_risk_pct` |
| Volatility regime | size × 1 / 0.6 / 0.3 / 0 | automatic ([global markets](global-markets.md)) |
| Symbols | watchlist only | `watchlist` |

## Stock position size

```
shares = min( risk budget ÷ (entry − stop),
              10% of account ÷ entry,
              (cash − 20% buffer) ÷ entry )
```

**Example:** a ₹5,00,000 account and a stock at ₹2,950 with its stop at ₹2,890.
The risk budget is ₹5,000 and the risk per share is ₹60, so the risk rule allows 83 shares.
The 10% position cap allows 16 shares, so Kavach buys **16 shares**. The maximum loss is ₹960.

## Why 1%?

After 10 losses in a row, which does happen, a 1% risk leaves you down about 9.6%.
At 5% per trade, you would be down about 40% and need +67% just to get back to even.
