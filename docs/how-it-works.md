# How Kavach decides

Every symbol on the watchlist goes through the same steps.
News and world markets **add or subtract** points from the chart score: neutral information changes nothing. Most stop early, and that is by design.

| Step | What | Cost |
|---|---|---|
| 1. Chart score (0–100) | EMA 20/50 trend, 200-day trend, MACD, RSI, volume spike, ATR | free, local |
| 2. World markets | Last session of the markets that historically lead this one, plus the volatility regime ([details](global-markets.md)) | free (Yahoo data, cached 4 h) |
| 3. News | Claude reads up to 8 recent headlines → sentiment −1…+1 and upcoming risk events. **Only if step 1 scored ≥ 70% of the threshold** | ~1 small call, cached 12 h, max 25/day |
| 4. Confluence gate | Blocks the trade if news or world markets clearly disagree with the chart | free |
| 4b. Edge gate | Blocks the symbol + direction if its own 4–6-year backtest shows no positive edge ([details](accuracy.md#the-edge-gate-only-trade-what-has-worked-before)) | free, cached weekly |
| 5. Plans | Stock: ATR stop and 2:1 target. Options: defined-risk vertical spread ([details](options.md)) | free |
| 6. Risk engine | Position size, daily kill switch, limits, cash buffer, volatility multiplier ([details](risk.md)) | free |
| 7. Safety layer | Halt state, order cap, spacing, throttling ([details](account-safety.md)) | free |
| 8. Approval | You confirm in the menu, CLI or after a phone alert | — |
| 9. Exit manager | Every 15 min: profit target, loss limit, expiry, stop | free |

**Bearish signals** are traded with options only (bear put or bear call spreads). Kavach never
short-sells stock, because the risk is unlimited. **Indices** (NIFTY, BANKNIFTY, FINNIFTY) are traded
with options spreads only, because an index can't be bought like a share.

The news reader's model is updated weekly to the newest Claude model in your chosen family
(`kavach update-model`).
