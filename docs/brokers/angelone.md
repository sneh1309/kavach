# Angel One (India)

Kavach uses Angel One's **official SmartAPI** through Angel One's own Python SDK (`smartapi-python`).
It covers NSE stocks (delivery) and NFO options on NIFTY, BANKNIFTY, FINNIFTY and individual stocks.

## 1. Create your SmartAPI app

1. Go to **smartapi.angelone.in** and log in with your Angel One client ID.
2. Click **Create an App**, choose **Trading APIs**, and give it any name (for example "kavach").
   Redirect URL: `http://127.0.0.1`. Copy the **API key**.
3. Turn on TOTP: go to **smartapi.angelone.in/enable-totp**, then scan the QR code with Google
   Authenticator **and** copy the long **secret text** shown under it. Kavach needs that secret to
   create the 6-digit codes itself.
4. Run `kavach setup` (or menu option **9**) and enter: API key, client ID, PIN, TOTP secret.

!!! danger "Never share the TOTP secret"
    With your PIN and TOTP secret, someone could log in as you. Kavach keeps them only in
    Windows Credential Manager (encrypted to your Windows user) and sends them only to Angel One.

## 2. Static IP / SEBI rules: check before going live

SEBI's framework for retail algorithmic trading (circular of February 2025, phased in by the
exchanges and brokers) adds rules for API orders, such as **registering the IP address** orders come
from and **exchange registration for algos above an orders-per-second threshold**.

!!! warning "Please verify the current rules with Angel One"
    The details and dates have changed during roll-out. Before using `mode: live`, check the SmartAPI
    portal and Angel One's notices for:

    * whether a **static IP must be whitelisted** for your API key (home internet usually has a
      changing IP; you may need a static IP from your ISP or a small cloud VM),
    * the current **orders-per-second** threshold above which an algo must be registered.

    Kavach is built to stay far below any such threshold: at most `max_orders_per_day` (20) orders a
    day, at least 3 seconds apart, and 1 API call per second.

## 3. Paper first

Angel One has no paper-trading account, so in `mode: paper` Kavach uses its **built-in simulator**
with real NSE prices. It fills like a real exchange would. A stock **buy limit fills only when a fresh
price is at or below your limit**; otherwise it waits (re-checked every 15 minutes) and **expires at
day end** like a DAY order. Option spreads fill at the worst-case price (pay the ask, receive the bid),
so paper results are never flattered. It only needs your Angel One login to read option prices. Set the practice
balance during setup (`PAPER_EQUITY_IN`, default ₹5,00,000).

## 4. How orders are placed

| Trade | What Kavach sends |
|---|---|
| Index (NIFTY, BANKNIFTY, FINNIFTY) | **Options spreads only.** An index can't be bought like a share |
| Stock buy | `LIMIT`, `DELIVERY`, NSE. Stop and target are watched by the exit manager every 15 min |
| Options spread | Two `LIMIT` orders, `CARRYFORWARD`, NFO. **The buy leg goes first**, so you are never left with an uncovered short |
| Closing a spread | **The short leg is bought back first**, then the long leg is sold |
| Quantity | Always a whole number of lots (NIFTY lot size and others are read from Angel One's instrument file daily) |

!!! note "Gap risk"
    Delivery stocks have no broker-side stop in this version. The exit manager checks every 15 minutes
    during market hours. A big overnight gap can still open below your stop.

## 5. Account-safety behaviour

* **One login per day.** The session is reused (stored encrypted) instead of logging in on every run.
* **A failed login is never retried.** Kavach freezes Angel One logins until you run
  `kavach unlock angelone`, because repeated wrong PIN/TOTP attempts are what lock accounts.
* 1 request per second, limit orders only, daily order cap, and a halt after 3 errors in a row.
  See [Keeping your account safe](../account-safety.md).

## Settings

```yaml
broker_by_market:
  IN: angelone
watchlist: [NIFTY, BANKNIFTY, RELIANCE.NS, HDFCBANK.NS, INFY.NS]
options_by_market:
  IN: { min_dte: 10, max_dte: 45, min_option_price: 2.0, max_bid_ask_spread_pct: 5.0, close_at_dte: 3 }
```
