# Your first week

| Day | Do this | Why |
|---|---|---|
| 1 | `kavach status`, `kavach markets` | Check the connections and see the world-market view |
| 1 | `kavach backtest RELIANCE.NS` (and the others on your list) | See how the signal did in past years: win rate, average profit per trade, worst drawdown |
| 2 | `kavach scan` each morning | Learn what Kavach looks for and why it skips most days |
| 2–5 | Approve 1–2 **paper** trades | Practise reading tickets and approvals |
| 3 | Install the phone alerts (ntfy) | Approvals and exits reach you anywhere |
| 5 | `kavach journal` | Review what happened |
| Weeks 2–8 | Keep paper trading | You want **20+ trades** before judging it |

## Before real money

- [ ] 4–8 weeks of paper trading, and the journal shows a **positive average result per trade**
- [ ] `backtest` shows positive expectancy on your watchlist
- [ ] You understand every options ticket (max loss, breakeven)
- [ ] Angel One API access is set up (static IP if required, see [Angel One](brokers/angelone.md))
- [ ] Start live with `risk_per_trade_pct: 0.5` and keep `require_confirmation: true`
- [ ] Set `mode: live` and the secret `CONFIRM_LIVE` to `yes`: `kavach set-secret CONFIRM_LIVE`
