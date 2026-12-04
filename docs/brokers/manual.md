# Wealthsimple, Webull Canada, Questrade & others (ticket mode)

## Why these are not automatic

| App | Public order API for personal accounts? |
|---|---|
| Wealthsimple | **No.** Unofficial "APIs" need your password, break the terms of use, and are a common reason accounts get **locked**. |
| Webull Canada | **No.** Webull's official OpenAPI serves **US** Webull accounts only; Canada isn't a supported region (checked Dec 2026, developer.webull.com). |
| Questrade | Read-only for retail. Order placement is for approved partners only. |
| Zerodha | Kite Connect exists (paid). It is not built into Kavach yet. Manual mode works today. |

Kavach **will never log into an app with your password or scrape it**. That is the single
biggest cause of account locks.

## How manual mode works

**Tickets for one market only** (recommended): Angel One stays automatic, Wealthsimple gets tickets.

```yaml
broker_by_market:
  IN: angelone
  CA: wealthsimple   # or webull / questrade / manual - tickets name the app to use
  US: webull         # optional: tickets for US stocks you buy in Webull Canada
```

**Tickets for everything** (no automatic orders anywhere):

```yaml
mode: manual
```

1. Kavach scans as usual and sends a **ticket** to your phone or screen:
   ```
   BUY 12 AAPL LIMIT 231.40
   Stop-loss: 224.10   Take-profit: 246.00
   ```
2. You place it in the app (about 20 seconds). In Wealthsimple or Webull: a **Limit buy**, then a
   **Stop-limit sell** at the stop price.
3. For options, enter each leg exactly as shown, with the **net limit price**
   (Wealthsimple supports multi-leg options in the app).
4. `kavach manage` still watches the trade and sends an **EXIT NOW** ticket when a profit target,
   loss limit, expiry or stop is reached.
5. After you close it in the app, tell Kavach so the reminders stop and your history is right:
   `kavach closed ID PRICE` (the ID is in `kavach journal`).

Position sizing in manual mode uses the account size you enter in setup
(`kavach set-secret MANUAL_ACCOUNT_EQUITY`).
