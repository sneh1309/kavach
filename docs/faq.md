# FAQ

**Will Kavach get my account locked?**
It is designed not to: official APIs only, one login a day, no login retries, throttling, an order
cap and a circuit breaker. See [Keeping your account safe](account-safety.md). For Angel One live
trading, also check the static-IP rule.

**Can it trade Wealthsimple automatically?**
No. Wealthsimple has no public trading API, and unofficial tools risk a lock. Kavach sends you tickets instead.

**Is it 99% accurate?**
No, and nothing honest is. See [Accuracy](accuracy.md) for what actually makes money.

**Does my PC have to be on?**
For scheduled scans and the exit manager, yes. Alpaca and IBKR stock trades keep their stop and
target at the broker even when the PC is off. Angel One delivery stops are watched by Kavach.

**What does Claude cost?**
Usually a few cents a day: about 0–25 small calls, cached. Set a monthly limit in the Claude console.
`kavach usage` shows usage.

**Which markets?**
India (NSE stocks, NIFTY/BANKNIFTY/FINNIFTY and stock options), US (stocks and options) and Canada (TSX stocks via IBKR).

**Where is my data?**
On your PC: `data/kavach.db` (journal), `data/kavach.log`, and Windows Credential Manager (secrets).

**How do I update?**
Download the new version into the same folder and run `install.bat` again.
