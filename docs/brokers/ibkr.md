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

Stocks use IB bracket orders (protected at IBKR). Options spreads use combo (BAG) orders.
TSX stocks get stock plans only; options plans use US-listed options.
Use the CLI or the schedule with IBKR. TradingView webhook execution is tested with Alpaca.
