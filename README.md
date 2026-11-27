# 🛡️ Kavach: your trading shield

**Risk-first personal trading agent for India, the US and Canada.**
Stocks and defined-risk options · world-market correlation · news via Claude · automatic exits ·
account-safety guards · one-click install.

| | |
|---|---|
| 🇮🇳 India | Angel One SmartAPI: NSE stocks, NIFTY / BANKNIFTY / FINNIFTY and stock options (lot sizes handled) |
| 🇺🇸 US | Alpaca or Interactive Brokers: stocks and options |
| 🇨🇦 Canada | Interactive Brokers (TSX). Wealthsimple / Questrade get order tickets |
| 📈 TradingView | Alerts trigger Kavach, which re-checks everything itself |

## Install (Windows)

1. Go to https://github.com/sneh1309/kavach → **Code → Download ZIP**, then extract it to a short path such as `Documents\Kavach`.
2. Double-click **`install.bat`**.
3. Double-click the **Kavach** icon on your desktop.

Starts in **paper (practice) mode**. 📖 **Full guide:** https://sneh1309.github.io/kavach/ · for AI assistants: https://sneh1309.github.io/kavach/llms.txt

## What it does

```
chart score → world markets (US→India…) → news (Claude, cached) → do they agree?
   → risk engine (1% per trade, 3% daily kill switch) → you approve → broker
   → exit manager every 15 min (profit / loss / expiry / stop)
```

## Honest by design

* **No 95–99% accuracy claims.** Kavach optimises *expectancy* and limits drawdowns.
  Run `kavach backtest NIFTY` and check the numbers yourself.
* **No account-lock risk from bad automation:** official APIs only, one login a day, no login retries,
  throttling, order caps and a circuit breaker.
* **Your secrets stay on your PC** (Windows Credential Manager). Claude only sees tickers and public headlines.

## Developers

```powershell
.venv\Scripts\python -m pytest -q tests     # 35 offline tests
.venv\Scripts\mkdocs serve                   # docs at http://127.0.0.1:8000
```

AI assistants: see `CLAUDE.md` and `docs/llms.txt`.

*Not financial advice. Trading involves risk of loss. Paper-trade first.* · MIT licence
