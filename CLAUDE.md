# Kavach - notes for Claude Code

Personal trading agent. Python 3.10+, Windows. Package `kavach/`, CLI `kavach` (`kavach/__main__.py`).

## Layout
- `engine.py`: analyse a symbol, build plans, execute (with confirmation and the safety layer)
- `strategy.py`: chart score, stock plan, options spread plan
- `markets.py`: market routing (US/IN/CA), market hours, cross-market correlation and volatility regime
- `risk.py`: sizing and account gates (pure, tested)
- `options_math.py`: Black-Scholes, Greeks, IV, spread risk (pure, tested)
- `exits.py`: automatic exits for options spreads and stocks
- `safety.py`: throttling, order cap, circuit breaker, login freeze
- `brokers.py` (Alpaca, IBKR, Manual, PaperBroker) and `angelone.py` (Angel One SmartAPI SDK)
- `autotrader.py`: Autopilot engine (pure: signals, patterns, sizing, exits, overnight rule, replay/backtest/walk-forward); `autopilot.py`: unattended live/paper runner + Angel One executor with broker-side stop-loss
- `dashboard.py` + `static/dashboard.html`: live chart and paper trading UI
- `llm.py`: Claude news sentiment (cached, capped) and weekly model update
- `journal.py`: SQLite store in `data/`
- `docs/`: MkDocs site (GitHub Pages); `docs/llms.txt` is the AI-readable index

## Commands
- Tests: `.venv\Scripts\python -m pytest -q tests` (offline, no keys needed)
- Docs: `.venv\Scripts\mkdocs serve` / `mkdocs build --strict`
- Safe read-only checks: `kavach markets IN`, `kavach analyze SYMBOL`, `kavach backtest SYMBOL`, `kavach scan`

## Rules - never break these without the user's explicit request in chat
1. Do not change `mode` to `live`, set `CONFIRM_LIVE`, or raise any `risk.*` / `options.max_premium_risk_pct` / `safety.*` limit.
2. Never write secrets into files, logs, docs or commits. Secrets live in Windows Credential Manager (`kavach set-secret`).
3. Never add unofficial / scraped broker integrations (e.g. Wealthsimple). Official APIs only; manual tickets otherwise.
4. Never add login retry loops. A failed broker login must freeze (`safety.login_failed`).
5. Options must stay defined-risk (no naked short legs). India: buy leg first on entry, short leg first on exit.
6. Do not claim or market accuracy percentages; report backtest/journal numbers.
7. Do not run `kavach trade`, `approve`, `autoscan`, `manage` or live `autotrade` on the user's behalf (replay/backtest are fine). They place or close orders.
8. Keep new logic pure and unit-tested where possible; run the tests before finishing.
