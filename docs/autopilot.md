# Autopilot: intraday options, hands-free

Pick one underlying (NIFTY by default). Start the Autopilot, leave the PC on and online, and it
trades that underlying's options **all day by itself**: entry, stop-loss, target, trailing stop
and square-off before the close. It holds overnight **only** when strict news and profit rules
agree.

```powershell
kavach autotrade                      # today's session (paper by default), stops itself after the close
kavach autotrade --replay 2026-11-30  # replay a real past day, candle by candle, with every decision
kavach autotrade --backtest           # ~60 real days: win rate, R per trade, worst day, drawdown
kavach autotrade --walkforward        # honest tuning check on days the tuning never saw
```

Run it automatically every trading day: `powershell -File scripts\install_tasks.ps1 -Autopilot`
(starts 09:05 IST, Monday–Friday).

## A real replayed day (NIFTY, 30 Nov 2026)

```text
[09:45] opening range set: high 25864.7 / low 25730.3
[12:05] SIGNAL CE (score 91): broke opening range high 25864.7; trend EMA9 25851.9 > EMA21 25836.9;
        momentum RSI 66; pattern: bullish engulfing; volume 3.8x average
[12:05] BUY 2 lot(s) NIFTY01DEC2625800CE (130 qty) @ 138.38 | SL 103.78 | target 207.57 | max loss ₹4,498
[13:20] trailing stop raised to 157.63 (peak 197.03)
[15:10] trailing stop raised to 163.81 (peak 204.76)
[15:15] SELL NIFTY01DEC2625800CE @ 205.49 (target) P&L ₹8,724
```

One good day proves nothing. The 60-day numbers below are what count.

## How a day works

| Time (IST) | What the Autopilot does |
|---|---|
| 09:05 | Starts, reads world markets (US, crude, dollar, VIX...) and NIFTY news; resumes any overnight position |
| 09:15–09:45 | Builds the **opening range** (first 30 minutes' high and low) |
| 09:45–14:30 | On every 5-minute candle close: **deep analysis** (below). On a strong setup, it buys a **call** (bullish) or **put** (bearish), one strike in the money, nearest expiry that isn't today |
| Every 20 s | Live price check: **stop-loss −25%**, **target +50%**, **trailing stop** (breakeven at +30%, then 20% below the peak) |
| 15:15 | **Square-off**, unless the overnight rule says hold |

**Limits each day:** max 3 trades, stop after 2 losses or a 2% daily loss, 15-minute cool-down after an exit, one position at a time.

## The deep analysis on each candle

A trade needs the **trigger** and the **trend**, plus at least **2 confirmations**. Strong news or world markets against the trade **veto** it.

| Layer | What it checks |
|---|---|
| Trigger | Price breaks the opening-range high (calls) or low (puts) |
| Trend | EMA 9 vs EMA 21 on 5-minute candles, price on the right side |
| Momentum | RSI(14) in a healthy zone (55–78 for calls, 22–45 for puts) |
| Chart patterns | Bullish/bearish engulfing, hammer, shooting star, inside-bar breakout |
| Volume | NIFTYBEES (NIFTY ETF) volume vs its 20-candle average. The index itself has no volume |
| World markets | Kavach's cross-market correlation score (see [Global markets](global-markets.md)) |
| News | Claude reads the latest NIFTY headlines (refreshed hourly, cached) |

## Overnight holding: strict on purpose

The Autopilot holds a position overnight **only if all** of these are true at 15:15:

- it is at least **+20% in profit**,
- **news** points the same way with a strength of at least 0.5 and confidence of at least 0.6 (this needs Claude: the free keyword reader is never confident enough),
- **world markets** agree (+0.20 or better),
- the option has **2 or more days** to expiry.

If it holds, the stop moves to the entry price, so a gap against you can't turn the overnight hold into a loss beyond the gap itself.
Otherwise it squares off. Set `allow_overnight: false` to never hold.

## Results (honest)

Backtest on 59 real NIFTY days (Sep–Nov 2026), option premiums modelled from India VIX with 1% slippage each way:

| | |
|---|---|
| Trades | 37 (51% winners) |
| Average per trade | **+0.32R** (R = the amount risked) |
| Net | **+₹44,992 (+9.0%)** on ₹5,00,000 |
| Worst day / best day | −₹5,160 / +₹9,555 |
| Max drawdown | 3.7% |

!!! warning "Read this before trusting the numbers"
    The settings were chosen with a **walk-forward test**: picked on the first 40 days, then checked on the
    last 19 days they had never seen. On those unseen days the edge was smaller (+0.16R, +1.7%) but still
    positive. 37 trades is a small sample, premiums are modelled rather than real quotes, and markets change.
    Paper-trade for at least 4 weeks and re-run `--walkforward` monthly.

## Live trading (Angel One): safety design

Live trading needs **all** of: `mode: live`, `CONFIRM_LIVE=yes`, `autotrader.live: true`, **and** a backtest with at
least 30 trades and +0.10R or better. Otherwise it automatically runs in paper and tells you why.

- **Stop-loss at the broker.** After every entry, a STOPLOSS order is placed at Angel One immediately and moved up as the trailing stop rises. If your PC, power or internet fails, the stop still protects you.
- **A broker-side exit is never sold twice.** When the broker's stop executes, Kavach only records it (tested).
- `INTRADAY` product when overnight holding is off, so Angel One also squares off as a backup.
- Limit orders only; an entry that doesn't fill in 45 seconds is cancelled.
- The safety layer still applies: daily order cap, error circuit breaker, one Angel One login a day, no login retries.
- Windows is kept awake while the Autopilot runs.

!!! danger "Before the first live day"
    Run **one lot** live and watch it in the Angel One app: entry, the stop-loss order appearing, the stop
    moving, and the exit. The order fields follow Angel One's SDK examples but haven't been run against a
    real account yet. Also confirm the [static IP / SEBI rules](brokers/angelone.md#2-static-ip-sebi-rules-check-before-going-live).

## The research stack (libraries)

| Library | What Kavach uses it for |
|---|---|
| **smartapi-python** (Angel One, official) | Live option prices (LTP), orders, stop-loss orders, positions, the instrument list (expiries, strikes, lot sizes) |
| **yfinance** | Live and historical candles (NIFTY 5-min, 60 days), India VIX, NIFTYBEES volume, world markets, news headlines |
| **anthropic** (Claude) | Reads news headlines and scores sentiment and risk events, cached and capped |
| **Kavach's own modules** | Indicators (EMA, RSI, ATR, MACD), candlestick patterns, Black-Scholes option pricing and Greeks, cross-market correlation, risk engine, walk-forward backtester. Pure Python, so every rule is readable and unit-tested |
| pandas / numpy | Data handling, via yfinance |
| FastAPI + Lightweight Charts | The live dashboard (`kavach dashboard`) |
| keyring, pyotp | Encrypted secrets, Angel One TOTP |

No black-box "AI predicts the price" model is used. Every decision can be explained line by line
in the log, and every rule can be backtested.
