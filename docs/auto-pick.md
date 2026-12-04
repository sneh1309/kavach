# Auto-pick: your balance, today's best names

```powershell
kavach autotrade --auto --market IN     # India (Angel One)
kavach autotrade --auto --market US     # US (Interactive Brokers; paper until you switch it to live)
kavach autotrade --auto                 # both; each waits for its own market to open
kavach universe --refresh               # re-test every candidate (runs weekly by itself)
```

Every session, Kavach:

1. **Reads your account balance.** In live mode this is Angel One's available cash, or your US broker's equity. In paper mode it is the paper account: the starting amount plus every closed paper trade. Risk per trade is 1% of **that** amount, and the daily loss limit is 2% of it. If the broker can't be read, it uses the smaller configured amount instead of guessing. `max_capital` caps it.
2. **Considers every optionable name.** In India: NIFTY, BANKNIFTY, FINNIFTY and **every NSE F&O stock** (about 218, which includes all Nifty 50 names), read from Angel One's instrument list. In the US: SPY, QQQ, IWM and about 50 liquid US stocks, plus 22 Canadian companies listed in New York (SHOP, RY, TD, BMO, BNS, CM, ENB, TRP, CNQ, SU, CVE, CP, CNI, MFC, SLF, NTR, BN, TECK, WCN, QSR, CCJ, OTEX).
   Every Sunday each name is replayed on ~60 real days. A name has a **tested edge** if it has enough trades, at least +0.15R per trade, is positive on the most recent third of the days, **and** is still positive with 3x slippage.
   **Only names with a tested edge can use real money.** Every other name still trades, but on **paper**, until it passes. Set `auto.universe: tested` to trade only names with a tested edge.
3. **Drops what your balance can't afford.** One option lot must not risk more than 1% at the stop.
4. **After the opening range, ranks them by today's movement.** The score combines the gap, the opening-range width (both measured in normal daily ranges) and relative volume. Each market uses the ranking that its own test showed works better (below).
5. **Trades the top names side by side: 3 in India, 2 in the US/Canada.** They share one 2% daily loss limit and
   one 2% open-risk cap, so at most two full-risk trades are open at once (a third opens when a stop has moved to
   break-even or a trade has closed). More names means more chances, never more risk.

## What the test found (Dec 2026, ~60 days, 274 names)

**Tested edge, India (16 of 221):** NIFTY, SBIN, BAJFINANCE, IRFC, RVNL, MCX, POLICYBZR, MFSL, BPCL,
COROMANDEL, ADANIGREEN, LAURUSLABS, BANKINDIA, KALYANKJIL, DABUR, ENRIN.
**Tested edge, US/Canada (12 of 53):** SPY, QQQ, NVDA, AMD, JPM, MU, PLTR, WFC, GS, HD, MA, SHOP.
Everything else trades on paper only.

| Picking 2 names a day, 59 days | India | US |
|---|---|---|
| Biggest movers first | **+22.6R** | **+17.5R** |
| Calmest first | +5.0R | +13.6R |
| Picked blindly | +17.4R | +15.5R |

India: the day's movers clearly gave the breakout setups more room, and that held in both tests.
US: with 4 names, the calmest won; with 12 names, the movers won by a small margin. **There is no reliable
effect in the US yet.** The weekly test re-checks it.

!!! warning "Testing many names finds some by luck"
    When 274 names are tested, a few will pass by chance alone. Their good results came from noise, not
    from a real edge. Two safeguards:

    - real money also needs at least 30 backtest trades at your own account size (several US names have only 21–28),
    - every name is re-tested every week and drops out when it stops working.

    Expect some of these names to fall away.

## Account size decides what is possible

At 1% risk, one lot must risk no more than 1% of your balance at the 25% stop. On 4 Dec 2026 (a Friday, so Monday's expiry):

| US balance | What it can trade |
|---|---|
| $10,000 | nothing (one SPY contract risks about $146) |
| $25,000 | SPY, QQQ |
| $50,000 | SPY, QQQ, NVDA |

India, 4 Dec 2026 (one lot at the 25% stop; stock options are monthly, so they cost more than weekly NIFTY):

| India balance | Tested names it can trade |
|---|---|
| ₹5,00,000 | NIFTY, IRFC, RVNL (3 of 16) |
| ₹10,00,000 | adds SBIN, BPCL, COROMANDEL, DABUR, MFSL, POLICYBZR, ADANIGREEN, ENRIN (11 of 16) |
| ₹20,00,000 | all 16 |

## Three countries: what can be automatic

| | Broker | Automatic? |
|---|---|---|
| India | **Angel One** | **Yes**: live orders, broker-side stop-loss (after the live switches) |
| US | **Interactive Brokers** | **Yes**: live orders with a stop-loss at IBKR (after the live switches). Start on IBKR's paper account, see [Interactive Brokers](brokers/ibkr.md) |
| Canada | **Interactive Brokers Canada** | Yes, the same way: US-listed options, including Canadian companies listed in New York |
| Canada | Wealthsimple | **No.** Wealthsimple has no public trading API. Automating it would mean an unofficial login, which can get the account locked, so Kavach sends trade tickets instead |
| Canada | Webull Canada | **No.** Webull's official API serves US accounts only. Kavach sends trade tickets (`CA: webull`) |
| Canada | Questrade | **No.** Its API doesn't let individual accounts place orders |

!!! warning "Honest limits"
    Picking movers adds a little to a tested setup. It doesn't create an edge on its own, which is why
    untested names trade on paper only. Premiums in paper and backtests are modelled. Stock option IV
    comes from each stock's own volatility, so its options aren't priced like the index.

## How the market moves, and the daily lab (Dec 2026 study)

787 backtest trades of the 28 tested names over ~60 days, each tagged with what was known at entry:

| | India | US |
|---|---|---|
| Days that were **choppy** (price went back and forth, ended near where it started) | about half | about 60–65% |
| Days that were clean **trends** | 6–9% | about 3% |
| Average trade on choppy days | −0.2R | −0.1R |
| Average trade on trend days | **+1.2R** | **+1.5R** or more |

The model loses small amounts on the many choppy days and wins big on the few trend days. Calls and puts both
make money; which side did better changed from one month to the next.

### How many names at once (shared caps enforced, ~60 days)

| Names at once | India | US / Canada |
|---|---|---|
| 1 | +7.6R | +7.5R |
| 2 | +14.5R | **+13.6R** (both halves positive) |
| 3 | **+25.7R** (better than 2 in both halves, lower drawdown) | +16.7R, but worse than 2 in the first half |
| 4 | +25.5R, drawdown 4.1R | +26.6R, drawdown 4.1R (twice as deep) |

India uses 3 and the US/Canada uses 2 (`auto.max_underlyings: {IN: 3, US: 2}`).


Ideas tested and **rejected** (they had to help in both halves of the period in both markets):

- **Time stop** (exit a trade that hasn't moved after 90–120 min): cut profit roughly in half, because trend days often start slowly. Available as `stale_exit_min`, off by default.
- **No entries after 13:00:** late entries earn about nothing, but removing them helped in two of four tests and hurt in the other two.

```powershell
kavach lab US                    # after the close: replay today for every tradable name (paper)
kavach lab IN --day 2026-12-04   # any past day
kavach lab --week                # auto-pick vs the average name, calls vs puts, by day type
```
