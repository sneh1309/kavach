# Global markets & correlation

Markets are connected. Wall Street closes **after** India, so a big US move often shows up in the
NIFTY the next morning. Crude oil matters to India (a big importer), the dollar and US yields move
foreign money, and fear (VIX) spreads everywhere.

Kavach **measures** these links instead of assuming them.

## What it watches

| Your market | Drivers |
|---|---|
| **India** (NIFTY) | S&P 500, Nasdaq, US VIX, USD/INR, Brent crude, US 10Y yield, US dollar index, Nikkei, Hang Seng. Volatility: **India VIX** |
| **US** (S&P 500) | Euro Stoxx 50, Nikkei, VIX, 10Y yield, dollar index, WTI crude, gold, Bitcoin. Volatility: **VIX** |
| **Canada** (TSX) | S&P 500, WTI crude, gold, USD/CAD, US 10Y yield |

## The method (no look-ahead)

1. Download one year of daily closes (free, read-only).
2. For each driver, correlate **its return on day t−1** with **your market's return on day t**.
   This measures what was actually known before your market opened.
3. Ignore drivers whose correlation is not statistically meaningful (|corr| < 2/√n, about 0.18 for 120 days).
4. Today's score = sum of (correlation × latest move in standard deviations), damped for related drivers,
   squashed to **−1…+1**.
5. The volatility index sets a **risk multiplier**:

| India VIX | US VIX | Effect |
|---|---|---|
| < 16 | < 20 | normal size |
| 16–22 | 20–28 | size × 0.6 |
| 22–30 | 28–35 | size × 0.3 |
| > 30 | > 35 | **no new trades** |

## How it changes decisions

* The score is blended into the signal (`global_weight: 0.25`). A long NIFTY setup after a strong
  US night scores higher; after a US sell-off it scores lower.
* With `require_confluence: true`, a world score ≤ −0.3 against your trade **blocks** it.

```text
kavach markets IN
Global markets for IN: score +0.41, calm (vol index 13.2)
   S&P 500          moved +1.10%  corr +0.38  push +0.36
   Nasdaq           moved +1.45%  corr +0.35  push +0.33
   USD/INR          moved -0.20%  corr -0.18  push +0.09
```

!!! note
    Correlations change over time. That is why Kavach recomputes them every 4 hours from the latest
    year of data, and why the score only nudges decisions rather than making them.
