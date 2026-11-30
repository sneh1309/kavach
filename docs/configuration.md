# Settings (`config.yaml`)

Open `config.yaml` in Notepad. Every line has a comment. The most important settings:

| Setting | Default | Meaning |
|---|---|---|
| `mode` | `paper` | `paper` practice · `manual` tickets only · `live` real money (also needs `CONFIRM_LIVE=yes`) |
| `broker` / `broker_by_market` | `alpaca` / `IN: angelone` | Which broker trades each market |
| `require_confirmation` | `true` | Ask before every new order |
| `watchlist` | US + India names | The only symbols Kavach may trade |
| `risk.*` | see [Risk](risk.md) | Position sizing and limits |
| `options.style` | `auto` | `credit_only` for a higher win rate |
| `options_by_market.IN` | DTE 10–45 | Indian expiry window, rupee price filters |
| `strategy.require_confluence` | `true` | Chart, news and world markets must not disagree |
| `strategy.require_backtest_edge` | `true` | Only trade symbols whose own history shows a positive edge |
| `strategy.backtest_min_trades` / `backtest_min_expectancy_r` | 15 / 0.0 | How much proof the edge gate needs |
| `strategy.use_global_markets` | `true` | Cross-market correlation engine |
| `exits.auto_close` | `true` | Close automatically, or send tickets |
| `safety.*` | see [Safety](account-safety.md) | Throttles, order cap, circuit breaker |
| `llm.family` / `llm.model` | `claude-opus` / `claude-opus-5-5` | The news reader. `claude-haiku` / `claude-haiku-5-5` is about 40× cheaper |
| `llm.max_calls_per_day` | 25 | Hard daily cap on Claude calls |
| Phone alerts | set by `kavach setup` | The ntfy topic name is stored as the secret `NTFY_TOPIC` |

## Secrets (never in this file)

Stored with `kavach setup` or `kavach set-secret NAME` in Windows Credential Manager:

`ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET`, `ALPACA_API_KEY`,
`ALPACA_SECRET_KEY`, `ANTHROPIC_API_KEY`, `WEBHOOK_PASSPHRASE`, `CONFIRM_LIVE`,
`NTFY_TOPIC`, `PAPER_EQUITY_IN`, `PAPER_EQUITY_US`, `MANUAL_ACCOUNT_EQUITY`, `IBKR_PORT`.
A local `.env` file also works (see `.env.example`), but Credential Manager is safer.

## Keeping token cost low

* Claude is only called when the chart already looks tradeable.
* Identical headlines are cached for 12 h.
* A daily cap applies, with a free keyword fallback after it.
* `effort: low`.
* `kavach usage` shows spend. No Claude key at all? Everything still works.
