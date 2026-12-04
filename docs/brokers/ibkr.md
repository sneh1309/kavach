# Interactive Brokers (Canada + US)

The best automatic option for Canadians: TSX stocks and US stocks/options from one account.

1. Open an IBKR account and enable **Paper Trading**.
2. Install **TWS** or **IB Gateway** and log into the *paper* account.
3. **Configure → API → Settings**: enable *ActiveX and Socket Clients*, set the port to **7497**, and tick
   *Allow connections from localhost only*.
4. In the Kavach folder: `.venv\Scripts\pip install -e .[ibkr]`
5. `config.yaml`: `broker: ibkr` (or `broker_by_market: {CA: ibkr, US: ibkr}`).
6. TSX symbols use `.TO`, for example `SHOP.TO` or `RY.TO`.

| Port | Meaning |
|---|---|
| 7497 / 4002 | paper (TWS / Gateway) |
| 7496 / 4001 | **live**. Kavach refuses these unless `mode: live` and `CONFIRM_LIVE=yes` |

## Autopilot on IBKR (US and Canada options)

The Autopilot and auto-pick trade US-listed options through IBKR. That includes Canadian companies listed
in New York, such as SHOP, RY, TD and ENB, traded in USD from a Canadian account.

| Step | Setting | What happens |
|---|---|---|
| 1. IBKR paper (start here) | `autotrader_us.use_ibkr_paper: true`, TWS/Gateway logged in to **paper**, port 7497 | Real IBKR orders and fills on the paper account, no money. The balance is read from the paper account |
| 2. Live | `mode: live`, `CONFIRM_LIVE=yes`, `autotrader_us.live: true`, live port 7496, a proven edge | Real money |

Each trade:

- **Entry:** a LIMIT buy just above the current price. If it isn't filled in 45 seconds, it is cancelled and nothing is bought.
- **Protective stop at IBKR** right after the fill: a STOP-LIMIT sell at −25%. If your PC, power or internet fails, the stop still protects you.
- **Trailing stop:** the same IBKR order is modified as the stop rises.
- **Broker-side exit:** if IBKR's stop sells first, Kavach only records it and **never sells a second time** (tested).
- **Exit:** cancel the stop, then a limit sell. If that doesn't fill in 30 seconds, it sells at market, because an exit must happen.
- **Overnight hold:** the stop is a GTC order and is found again the next morning.

Before your first IBKR session:

- Subscribe to **US Options (OPRA)** market data in IBKR's Client Portal (a few dollars a month for non-professionals). Without it, decisions use IBKR's delayed prices.
- Options trading permission must be enabled on the account. Buying calls and puts is the basic level.
- Each underlying's session uses its own API client ID (`IBKR_CLIENT_ID` plus an offset), so several can run at once.

!!! danger "Before the first live day"
    Run a full day on the **IBKR paper account** and watch TWS: the buy, the stop appearing, the stop moving,
    and the exit. The order code is tested against a simulated IBKR, not yet against your account.

Stocks use IB bracket orders (protected at IBKR). Options spreads use combo (BAG) orders.
TSX stocks get stock plans only; options plans use US-listed options.
Use the CLI or the schedule with IBKR. TradingView webhook execution is tested with Alpaca.
