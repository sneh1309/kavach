# Keeping your account safe (no locks, no flags)

Brokers lock or restrict accounts for a few predictable reasons. Kavach is designed around each one.

| Why accounts get locked | What Kavach does |
|---|---|
| Repeated wrong PIN / OTP / TOTP logins | **One** login attempt. If it fails, logins are frozen until you run `kavach unlock angelone`. It never retries in a loop. |
| Logging in over and over | One session per day, reused (stored encrypted) |
| Unofficial / scraped / reverse-engineered APIs | **Official APIs only** (Angel One SmartAPI SDK, Alpaca, IBKR). Wealthsimple/Questrade use tickets, never your password |
| Too many requests (rate limits) | Throttle: 1 call/sec on Angel One, 3/sec on Alpaca |
| Order spam / runaway bot | Max 20 orders a day (entries + exits), at least 3 s apart, max 4 new trades a day |
| Error storms | 3 broker errors in a row → **HALT** + phone alert. `kavach resume` once you've checked |
| Unregistered algo activity (India) | Far below order-per-second thresholds; check [static IP rules](brokers/angelone.md#2-static-ip-sebi-rules-check-before-going-live) |
| Market orders in thin markets | Limit orders only |
| Naked option margin calls | Defined-risk spreads only; India buys the long leg first and closes the short leg first |
| Leaked credentials | Secrets live in Windows Credential Manager, are never in files or logs, and are never sent to Claude |

## What Claude sees

Only **ticker symbols and public news headlines**. Never balances, positions, keys, PINs or your name.

## Recovering from a halt

```text
kavach status          # see why it halted
kavach journal         # check the last trades
kavach resume          # allow trading again
kavach unlock angelone # only after fixing a PIN / TOTP problem
```

## Your own checklist

- [ ] 2-factor authentication on every broker account
- [ ] Windows login password set (it protects Credential Manager)
- [ ] Don't run Kavach on a shared or office PC
- [ ] Keep `require_confirmation: true` for live trading
