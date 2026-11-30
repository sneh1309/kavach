# Commands

Type `kavach` alone for the numbered menu. Every command also works directly:

| Command | What it does | Places orders? |
|---|---|---|
| `kavach setup` | Guided setup. Keys go into Windows Credential Manager | no |
| `kavach status` | Accounts per market, risk limits, safety state | no |
| `kavach markets [IN\|US\|CA]` | World-market score, top drivers, volatility regime | no |
| `kavach analyze SYMBOL` | Full analysis and trade plans | no |
| `kavach trade SYMBOL [n]` | Analyse, show plan *n*, ask "yes", then place it | yes, after you confirm |
| `kavach scan` | Analyse the whole watchlist | no |
| `kavach autoscan [IN\|US]` | Scan; queue the best plans for approval (or place them if `require_confirmation: false`) | queued |
| `kavach pending` | Trades waiting for approval | no |
| `kavach approve ID` | Re-check with fresh prices, then confirm | yes, after you confirm |
| `kavach reject ID` | Discard a queued trade | no |
| `kavach manage [--open-only]` | Check open trades; close at profit / loss / expiry / stop | exits only |
| `kavach journal` | Last 20 trades | no |
| `kavach backtest SYMBOL [long\|short]` | Win rate, expectancy, drawdown on 4–6 years | no |
| `kavach edge [SYMBOL] [--refresh]` | The edge gate: which symbols/directions are allowed and why | no |
| `kavach autotrade [--paper]` | **Autopilot**: trades NIFTY options all day by itself, stops at close ([details](autopilot.md)) | yes (paper by default) |
| `kavach autotrade --replay DATE` / `--backtest` / `--walkforward` | Replay a past day with every decision; 60-day results; honest tuning check | no |
| `kavach dashboard` | Live chart, Kavach's decision and paper trading in your browser at http://127.0.0.1:8788 (paper simulator only) | paper only |
| `kavach serve` | Start the TradingView webhook receiver | queued |
| `kavach update-model` | Switch the news reader to the newest Claude model | no |
| `kavach usage` | Claude calls and tokens per day | no |
| `kavach resume` | Clear a safety halt | no |
| `kavach unlock angelone` | Allow an Angel One login again after a failed one | no |
| `kavach set-secret NAME` | Store one secret (hidden input) | no |

## Scheduled tasks (installed by `install.bat` if you say yes)

| Task | When | Runs |
|---|---|---|
| Kavach-Scan-India | 09:45 IST daily (converted to your local time) | `autoscan IN` |
| Kavach-Scan-US | 10:00 ET daily | `autoscan US` |
| Kavach-Exits | every 15 min | `manage --open-only` (only markets that are open) |
| Kavach-UpdateModel | Sunday 18:00 | `update-model` |

Kavach skips weekends and closed hours itself. On exchange holidays, limit orders are simply not filled.
