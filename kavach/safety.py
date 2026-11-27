"""Account-safety layer: behave like a careful human so brokers never flag or lock the account.

Why accounts get locked, and what Kavach does about each:

| Cause                                   | Kavach protection                                        |
|-----------------------------------------|----------------------------------------------------------|
| Repeated wrong PIN / TOTP logins        | ONE login attempt; on failure, login is frozen until you |
|                                         | run `kavach unlock` (no retry loops)                     |
| Logging in again and again              | Session tokens reused for the whole day                  |
| API rate-limit abuse / order spamming   | Per-endpoint throttle + minimum gap between orders +     |
|                                         | daily order cap (far below any regulatory threshold)     |
| Error storms (bot keeps retrying)       | Circuit breaker: 3 consecutive broker errors -> trading  |
|                                         | halted until `kavach resume`                             |
| Unofficial / scraped APIs (ToS breach)  | Only official broker APIs. Wealthsimple/Questrade = tickets|
| Market orders in thin markets           | Limit orders only                                        |
"""
from __future__ import annotations

import datetime as dt
import threading
import time

from . import journal
from .config import settings

_lock = threading.Lock()
_last_call: dict[str, float] = {}


class TradingHalted(RuntimeError):
    pass


def _cfg() -> dict:
    return settings().get("safety", {})


def throttle(endpoint: str, per_second: float | None = None) -> None:
    """Block until it is polite to call `endpoint` again."""
    gap = 1.0 / (per_second or _cfg().get("api_calls_per_second", 2))
    with _lock:
        wait = _last_call.get(endpoint, 0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[endpoint] = time.monotonic()


def check_can_trade() -> None:
    """Raise TradingHalted if any safety stop is active. Called before every order."""
    if journal.state_get("halted"):
        raise TradingHalted(f"trading halted: {journal.state_get('halted')}. Fix it, then run: kavach resume")
    today = dt.date.today().isoformat()
    count = journal.state_get(f"orders:{today}", 0)
    cap = _cfg().get("max_orders_per_day", 20)
    if count >= cap:
        raise TradingHalted(f"daily order cap {cap} reached (protects against runaway loops)")
    last = journal.state_get("last_order_ts", 0)
    gap = _cfg().get("min_seconds_between_orders", 3)
    if time.time() - last < gap:
        time.sleep(gap - (time.time() - last))


def record_order(ok: bool, error: str = "") -> None:
    today = dt.date.today().isoformat()
    journal.state_set(f"orders:{today}", journal.state_get(f"orders:{today}", 0) + 1)
    journal.state_set("last_order_ts", time.time())
    record_result(ok, error)


def record_result(ok: bool, error: str = "") -> None:
    if ok:
        journal.state_set("consecutive_errors", 0)
        return
    n = journal.state_get("consecutive_errors", 0) + 1
    journal.state_set("consecutive_errors", n)
    if n >= _cfg().get("max_consecutive_errors", 3):
        halt(f"{n} broker errors in a row (last: {error[:120]})")


def halt(reason: str) -> None:
    journal.state_set("halted", reason)
    from .notify import notify
    notify("KAVACH HALTED", f"{reason}\nNothing more will be sent to your broker.\n"
                            f"After checking, run: kavach resume")


def resume() -> None:
    journal.state_set("halted", None)
    journal.state_set("consecutive_errors", 0)


# ---------------------------------------------------------------- login protection
def login_allowed(broker: str) -> None:
    if journal.state_get(f"login_frozen:{broker}"):
        raise TradingHalted(
            f"{broker} login frozen after a failed attempt (to avoid an account lock). "
            f"Check your PIN/TOTP secret, then run: kavach unlock {broker}")


def login_failed(broker: str, error: str) -> None:
    journal.state_set(f"login_frozen:{broker}", error[:200])
    halt(f"{broker} login failed - frozen so we never retry a wrong PIN")


def unlock(broker: str) -> None:
    journal.state_set(f"login_frozen:{broker}", None)
