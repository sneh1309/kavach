# Alpaca (US stocks & options)

1. Sign up at **alpaca.markets**. Paper trading is free and available worldwide.
   For a live account, check that Alpaca accepts residents of your country.
2. In the dashboard, switch to **Paper Trading**, open **API Keys** and click **Generate**.
3. Run `kavach setup` and enter the key ID and secret.

| Trade | Order |
|---|---|
| Stock | `bracket` order: limit entry, take-profit and stop-loss held **at Alpaca** (protected even if your PC is off) |
| Options spread | one multi-leg (`mleg`) limit order at the mid price |
| Exit | the exit manager sends a multi-leg closing order (profit / loss / DTE / underlying stop) |

!!! warning "Verify in paper first"
    Run a few options spreads **and** let the exit manager close one in paper before going live, to
    confirm fills and net-price signs behave as expected on your account.

Safety: paper mode refuses live keys (`ALPACA_PAPER=false`), and live mode needs `CONFIRM_LIVE=yes`.
