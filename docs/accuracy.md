# Accuracy - the honest answer

## Can Kavach be 95–99% accurate?

**No, and nothing can be, reliably.** Prices react to news nobody knows yet. Strategies that
claim 95%+ usually either:

* **sell far-out-of-the-money options.** They win small almost every time, then one bad day wipes out
  months of gains, or
* are **backtested on the past with hindsight** (curve-fitting), and stop working with real money.

## What actually makes money: expectancy

```
expectancy per trade = win rate × average win − loss rate × average loss
```

| Approach | Win rate | Avg win | Avg loss | Expectancy |
|---|---|---|---|---|
| Kavach-style 2:1 trades | 45% | ₹2,000 | ₹1,000 | **+₹350** per trade ✅ |
| "95% accurate" naked option selling | 95% | ₹300 | ₹8,000 | **−₹115** per trade ❌ |

A system that is "right" only 45% of the time can be **profitable**. A system that is right 95% of
the time can **lose money**.

## The edge gate: only trade what has worked before

A strong chart today is not enough. Before any trade, Kavach backtests **that symbol, in that
direction**, over its last 4–6 years, and only allows it if the history shows a **positive average
result per trade over at least 15 trades**. It re-checks weekly. See it with `kavach edge` or menu
option **4**.

Real results for the default watchlist (30 Nov 2026):

| Allowed (proven edge) | Blocked (no edge) |
|---|---|
| NIFTY long **+0.54R** (50% win), AAPL long +0.44R, META long +0.44R, MSFT long +0.34R, NVDA long and short, SPY/QQQ long, BANKNIFTY long, ICICIBANK long, HDFCBANK long, NIFTY short | INFY (−0.34R long), TCS, RELIANCE, and most short sides |

*R = what you risk on a trade. +0.5R means that, on average, each trade made half of what it risked.*

!!! info "Limits of the gate"
    The backtest tests the **chart signal** (news and world-market history are not replayed), uses
    daily bars, and assumes the stop is hit first if both stop and target are touched the same day,
    which is pessimistic. Past edge can fade. That's why it's re-checked every week.

## How Kavach raises its hit rate the honest way

1. **Confluence gate.** It trades only when chart, news and world markets agree. That means fewer trades and a higher hit rate.
2. **Volatility regime.** It cuts size or stops trading in panicky markets, when signals fail most.
3. **High-probability options mode.** `options.style: credit_only` with `short_delta: 0.15–0.20` gives
   roughly a **75–85% estimated chance of profit** per trade. Wins are smaller, and the loss is capped by the spread.
4. **The edge gate** (above) removes symbols where the signal historically lost money.
5. **Measurement, not promises.** `kavach backtest SYMBOL` shows the win rate, expectancy and worst drawdown
   on past data. `kavach journal` shows real results. Trust those numbers, not marketing.

!!! tip "What to expect realistically"
    A good outcome is a **win rate of 45–60%** on stock trades (higher for credit spreads), with
    winners about twice the size of losers, small drawdowns, and no single trade that hurts.
