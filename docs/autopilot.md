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

**Limits each day:** up to 6 entries, stop after 3 losses or a 2% daily loss (which also closes everything still open), 5-minute cool-down after an exit.

## Multiple trades, back-to-back

- **Entry setups:** *opening-range breakout*; *trend pullback* (an established trend dips to the 9 EMA and closes back through it); *swing breakout* (a new 30-minute high or low in the trend).
- **Up to 2 positions at once.** A second trade in the same direction is added **only once the first is risk-free** (its stop is at or above its entry).
- **Total open risk is capped** at 2% of capital across all positions, and each trade risks at most 1%.
- **Never a call and a put at the same time.** An opposite signal **closes the current trade, then reverses** (back-to-back).
- **Every trade keeps a 2:1 reward-to-risk** (target +50%, stop −25%).

Which of these each market uses is decided by evidence (next section).

## NIFTY and BANKNIFTY side by side

`kavach autotrade` trades **every index in `autotrader.underlyings`** (default: NIFTY and BANKNIFTY) at the same
time, each in its own session and log. This gets more trades a day **without loosening the entry rules**.

- **One shared daily loss limit (2%)** across both. If BANKNIFTY loses enough, NIFTY stops too and closes its positions.
- **One shared open-risk cap (2%)** across both, so two indices never put more money at risk than one would.
- BANKNIFTY stays **paper only** until it passes the walk-forward test; NIFTY can go live under the usual switches.

| 59 real days (Sep–Dec 2026), ₹5,00,000 | Trades | Per day | Avg per trade | Net | Worst day | Max drawdown |
|---|---|---|---|---|---|---|
| NIFTY alone | 57 | 1.0 | +0.29R | +₹60,482 (+12.1%) | −₹5,362 | 2.2% |
| **NIFTY + BANKNIFTY** | **88** | **1.5** | **+0.28R** | **+₹92,469 (+18.5%)** | **−₹8,010** | **3.4%** |

The last third of those days: 29 trades, +₹42,262 (+8.5%). No day hit the combined 2% loss limit.
Looser rules (one confirmation, a 15-minute range) reached 2.2 trades a day but doubled the drawdown and weakened
on recent days, so they are **not** used.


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

### Stocks: strategy study (Dec 2026)

Every variant was replayed on the stocks the auto-pick really chose each day (paper, modelled premiums;
US 53 days, India 26 days; top-2 and top-5 movers; first and second half checked separately).

| Variant | US top-2 | India top-5 | Verdict |
|---|---|---|---|
| Opening-range breakout only (old) | +2.2R, 38 trades | +11.2R, 47 trades | replaced |
| + 30-minute swing breakouts | +21.0R, 79 trades | +19.6R, 85 trades | kept |
| + ADX(14) ≥ 20 (skip slow, choppy tape) and 80% target | **+24.3R, 59 trades, 61% wins** | **+26.7R, 71 trades, 61% wins** | **now the stock profile** |
| VWAP side filter | no change (a breakout in the EMA trend is already on the right side) | no change | not used |
| EMA 50, strong-close candle, volume ≥ 1.5x, 3 confirmations | worse or far fewer trades | worse | not used |

The stop and every risk limit are unchanged. These are replay results on modelled option prices, not
a forecast; the daily lab keeps checking them.

**High win-rate mode (paper comparison only, never traded).** A 15% target with ADX ≥ 25 wins more
often (66–67% in the study, against 60–61%) but each win is small, and it made far less in total
(US +4.0R vs +23.7R). No tested rule set reached 85% wins while staying profitable. After each close
`kavach lab` replays the day's picks with both rule sets, and `kavach lab --week` shows trades, win
rate and R for each side by side.

**Late entries and chart patterns (tested 10 Dec 2026, 54 days each market).** This week's losing puts
were bought 2.5–2.9 ATR below EMA21, which looks late. But blocking such entries cut profit sharply
(US top-2 +22.6R → +6.2R at a 2 ATR cap; India +42.0R → +18.7R): the big trending moves that pay for the
losers also start "extended". Vetoing on reversal candles or on a double bottom also cut profit in both
markets, so none of these is used. Counting TA-Lib's 61 candle patterns plus flags and cup-and-handle as
confirmations added total R in all four tests but was worse in the first half of three and doubled one
drawdown, so it runs as a third rule set in the daily paper comparison (`patterns`) instead of trading.

### Picker study (Dec 2026)

`tools/picker_lab.py` replays every name on every day once (current trade rules, paper,
modelled premiums), stores what was known at the end of the opening range, then compares
18 ranking rules x 5 filters. 54 days to 11-14 Dec 2026, R over the whole period:

| Picker | US top 2 | US top 2, no Canadian names | US top 3, no CA | IN top 3 | IN top 5 |
|---|---|---|---|---|---|
| current (gap + range + 0.5 x volume) | **+21.3** | +11.1 | **+19.7** | +19.9 | +39.6 |
| same number of average names | +2.7 | +4.3 | - | +0.7 | +1.2 |
| alphabetical (no skill) | -11.7 | -19.1 | - | -2.3 | -13.9 |
| with the 10-day trend | +12.6 | +10.2 | +4.1 | **+30.4** | **+48.2** |
| x opening-range efficiency | +4.3 | +2.5 | -1.9 | +29.7 | +43.9 |
| after a narrow day | +18.1 | **+15.7** | +10.6 | +25.8 | +32.4 |
| volume only | +12.0 | +14.6 | +12.6 | +17.6 | +43.8 |

- The current picker clearly beats average names and a no-skill pick in both markets.
- Nothing beat it in every test. The India winners (10-day trend, efficiency) lose badly in
  the US, so they look like noise from trying 90 combinations; not adopted.
- Filters (gap <= 1 ADR, range <= 1.2 ADR, ADX >= 20, efficiency >= 0.3) all cut profit.
- Live, most Canadian names fail the options-liquidity check, so the US picks slide down the
  list. In the US only ranks 1-3 of the tradable names were above average; ranks 4-10 were
  about zero. The weak US week (-5.7R over 5 days) is inside the backtest's normal drawdown.

### Sitting out losing streaks (Dec 2026)

After two losing paper weeks (14 trades, US -$585, India -Rs1,671) the live trades were checked
against the replay of the same picks: they matched, so this was the rules losing, not an execution bug.
Over 11 weeks the picks made money but in streaks (weeks 40, 46, 49 and 50 lost in both markets).

The auto-pick now sits the day out while its picks lost over the last 5 trading days
(`auto.form_days: 5`, 0 = off). The daily lab keeps replaying the picks on those days, so trading
resumes by itself once they turn positive. 54 days, paper, modelled premiums:

| Test | Always trade | Sit out losing streaks |
|---|---|---|
| US top 2 (no Canadian names) | +12.1R, worst dip 4.9R, 47 days | +13.3R, worst dip 2.5R, 28 days |
| US top 3 (no Canadian names) | +20.3R, 6.1R | +18.1R, 3.3R |
| India top 3 | +21.9R, 4.4R | +22.7R, 1.4R |
| India top 5 | +43.7R, 3.8R | +31.9R, 3.2R |

It mainly shortens losing stretches; it does not raise the win rate, and in some tests it gives up
profit. Also checked and not changed: entry hour (India 9:xx entries lost -4.2R on 9 trades, too few to act on).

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

## More trades, or better trades? (tested)

| Underlying | Classic (1 trade at a time) | Best multi-trade version | Default now |
|---|---|---|---|
| **NIFTY** | 37 trades, +0.32R, +9.0% | **2 positions + pullback re-entries: 56 trades, 55% wins, +0.31R, +12.7%, DD 2.2%** (recent third +0.42R) | **multi-trade** |
| **QQQ** | **23 trades, +0.52R, +10.2%** | best multi: +0.18R, +6.8% | **classic** |
| **SPY** | **44 trades, +0.24R, +8.0%** | all multi versions worse, down to −3.1% | **classic** |
| **BANKNIFTY** | 15 trades, −0.04R, −0.5% | multi + swing: 31 trades, +0.26R, +6.4% | multi + swing, **paper only** |

More trades helped NIFTY and hurt the US index ETFs, so the defaults differ per market.

## Research across markets (Dec 2026)

About 60 real trading days per underlying. "Stress" = 3x slippage. "Unseen" = the walk-forward test on days the tuning never saw.

| Underlying | Base result | Under stress | Unseen days | Verdict |
|---|---|---|---|---|
| **NIFTY** | 37 trades, 51% wins, +0.32R, +9.0%, DD 3.7% | +3.3% (still positive) | +0.17R, +1.6% | **Robust: the main pick** |
| **QQQ** (US) | 23 trades, 65% wins, +0.52R, +10.2%, DD 3.3% | +6.2% | +0.37R, +3.0% | Edge |
| **SPY** (US) | 44 trades, 52% wins, +0.24R, +8.0%, DD 2.8%, with **its own settings** (at the money, 15-minute range, 1 confirmation) | – | +0.29R, +2.5% | Edge only with these settings |
| **BANKNIFTY** | 15 trades, 27% wins, −0.04R, −0.5% | −2.2% | failed | **No edge: paper only, live refused** |

These settings are built in per underlying. Untested underlyings are paper-only until you run `--backtest` and `--walkforward`.

## US market (paper)

```powershell
kavach autotrade --underlying QQQ      # or SPY - New York hours, daily expiries, $1 strikes
kavach autotrade --replay 2026-11-30 --underlying QQQ
```

Session: opening range 9:30–10:00 ET, entries until 15:00, square-off 15:45. Premiums are modelled from the VIX.
**Account size matters:** at 1% risk, a $10,000 account can only afford next-day options on SPY/QQQ.
Live US orders aren't wired yet. They need a broker with an options API, such as Interactive Brokers or Alpaca;
Wealthsimple and Questrade have none.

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
| **TA-Lib** (open source) | All 61 candlestick patterns (hammer, shooting star, engulfing, morning/evening star, doji...) |
| **SciPy** | Swing highs/lows for chart patterns: bull/bear flags, cup-and-handle, double top/bottom (`kavach/patterns.py`) |
| FastAPI + Lightweight Charts | The live dashboard (`kavach dashboard`) |
| keyring, pyotp | Encrypted secrets, Angel One TOTP |

No black-box "AI predicts the price" model is used. Every decision can be explained line by line
in the log, and every rule can be backtested.
