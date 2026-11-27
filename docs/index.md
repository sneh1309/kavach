# :material-shield-half-full: Kavach - your trading shield

**Kavach** (कवच, "armour") is a personal trading agent that puts **protecting your money first**.
It finds stock and options trades, checks the news and world markets, sizes every trade so that a
loss stays small, and closes trades automatically at profit, at a loss limit or before expiry.

<div class="grid cards" markdown>

- :material-earth: **India, US and Canada**
  Angel One (NSE/NFO), Alpaca, Interactive Brokers, plus order tickets for Wealthsimple,
  Questrade and Zerodha.
- :material-chart-bell-curve: **Options, done safely**
  Only defined-risk spreads. Greeks, max loss, breakeven and probability on every ticket.
  Lot sizes handled.
- :material-web: **World markets**
  It learns how Wall Street, crude, the dollar and VIX move *your* market the next day.
- :material-lock: **Account-safe**
  Official APIs only. One login a day. No retry loops. Rate limits and a circuit breaker.
- :material-robot-happy: **Low token use**
  All math runs on your PC. Claude only reads the news, with caching and a daily cap.
- :material-human-greeting: **Family-friendly**
  One-click install, a numbered menu and phone alerts.

</div>

!!! warning "The honest part"
    No system can predict markets 95–99% of the time. Anyone who promises that is selling
    something. Kavach is built to **win more than it loses in money terms** and to **never take a
    big hit**. Read [Accuracy - the honest answer](accuracy.md).

## Quick start

1. [Download the code](install.md), then double-click **`install.bat`**.
2. Answer the setup questions. Your keys are stored encrypted on your PC.
3. Double-click the **Kavach** icon on your desktop. Everything starts in **paper (practice) mode**.

## How a trade happens

```mermaid
flowchart LR
  A[Chart signal<br/>free, local] --> B{Strong enough?}
  B -- no --> X[No trade]
  B -- yes --> C[World markets<br/>US to India etc.]
  C --> D[News via Claude<br/>cached]
  D --> E{Chart, news and<br/>world agree?}
  E -- no --> X
  E -- yes --> F[Risk engine<br/>size, limits, kill switch]
  F --> G[You approve<br/>phone / menu]
  G --> H[Broker order]
  H --> I[Exit manager<br/>every 15 min]
```
