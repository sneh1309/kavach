# Family guide: Kavach in plain words

This page is for anyone in the family who wants to use Kavach without technical knowledge.

## What Kavach does

Think of Kavach as a **careful assistant** that:

- looks at charts of the stocks on your list every morning,
- checks what happened in America and the rest of the world overnight,
- reads the latest news about each company,
- and only then suggests a trade **if everything agrees**.

It never risks more than a small, fixed part of your money on one trade (1% by default).
It **asks you before buying**, and it **sells automatically** when a trade has made enough profit,
lost its limit, or is close to expiry.

## Every day (5 minutes)

1. Double-click **Kavach** on the desktop.
2. Press **2** and Enter to see how world markets look today.
3. Press **3** and Enter to see today's trade ideas.
    - Press **4** to see which stocks Kavach is *allowed* to trade, because they have a proven record.
    - "no trade" is **good**. Kavach only trades when the odds are in your favour.
4. If your phone shows **"APPROVAL NEEDED #5"**, press **7**, type **5** and Enter.
   Kavach re-checks the latest price and asks once more. Type **yes** to place it.
5. Press **0** to exit.

## Reading a trade ticket

```
BUY 12 RELIANCE.NS LIMIT 2950.00
Stop-loss: 2890.00   Take-profit: 3070.00
```

| Line | Meaning |
|---|---|
| BUY 12 … LIMIT 2950 | Buy 12 shares, paying no more than ₹2,950 each |
| Stop-loss 2890 | If the price falls to ₹2,890, sell to limit the loss |
| Take-profit 3070 | If the price reaches ₹3,070, sell and keep the profit |

For options, the ticket also shows **Max loss**, the most you can lose in the worst case, and
**P(profit)**, the estimated chance of the trade making money.

## When something looks wrong

| You see | What to do |
|---|---|
| **KAVACH HALTED** | Kavach stopped itself to protect the account. Call the family "admin" before choosing **resume**. |
| **login frozen** | The PIN or TOTP code didn't work. Kavach will **not** keep trying, so the account won't lock. Fix the PIN in **10. Setup**, then run `kavach unlock angelone`. |
| **KILL SWITCH: daily loss limit** | Today's losses reached the limit. No new trades until tomorrow. This is normal and protective. |
| **ACTION NEEDED: spread half-filled** | Open the Angel One app and follow the message. Your risk is limited to the premium paid. |

## Golden rules

1. Practise in **paper mode** for at least a month.
2. Never share your PIN, TOTP code or keys with anyone, including "support" callers.
3. Kavach never asks for your password in a message.
4. Don't increase the risk settings after a loss to "win it back".
