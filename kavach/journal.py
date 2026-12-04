"""Local SQLite store: trade journal, pending approvals, LLM cache and usage counter."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

from .config import DATA_DIR

DB = DATA_DIR / "kavach.db"


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS trades(
        id INTEGER PRIMARY KEY, ts TEXT, mode TEXT, symbol TEXT, side TEXT, qty REAL,
        kind TEXT, detail TEXT, status TEXT, broker_ref TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS pending(
        id INTEGER PRIMARY KEY, ts TEXT, ticket TEXT, status TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS llm_cache(key TEXT PRIMARY KEY, ts TEXT, value TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS llm_usage(day TEXT PRIMARY KEY, calls INTEGER,
        input_tokens INTEGER, output_tokens INTEGER)""")
    return c


def log_trade(mode, symbol, side, qty, kind, detail: dict, status, broker_ref="") -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO trades(ts,mode,symbol,side,qty,kind,detail,status,broker_ref)"
                        " VALUES(?,?,?,?,?,?,?,?,?)",
                        (dt.datetime.now().isoformat(timespec="seconds"), mode, symbol, side, qty,
                         kind, json.dumps(detail, default=str), status, broker_ref))
        return cur.lastrowid


def trades_today() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM trades WHERE ts LIKE ? AND status IN ('submitted','filled','manual')",
                         (dt.date.today().isoformat() + "%",)).fetchone()[0]


def recent_trades(n=20) -> list[tuple]:
    with _conn() as c:
        return c.execute("SELECT id,ts,mode,symbol,side,qty,kind,status FROM trades ORDER BY id DESC LIMIT ?",
                         (n,)).fetchall()


def add_pending(ticket: dict) -> int:
    with _conn() as c:
        return c.execute("INSERT INTO pending(ts,ticket,status) VALUES(?,?,'waiting')",
                         (dt.datetime.now().isoformat(timespec="seconds"),
                          json.dumps(ticket, default=str))).lastrowid


def list_pending() -> list[tuple[int, str, dict]]:
    with _conn() as c:
        rows = c.execute("SELECT id,ts,ticket FROM pending WHERE status='waiting'").fetchall()
    return [(i, ts, json.loads(t)) for i, ts, t in rows]


def set_pending(pid: int, status: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT ticket FROM pending WHERE id=? AND status='waiting'", (pid,)).fetchone()
        if not row:
            return None
        c.execute("UPDATE pending SET status=? WHERE id=?", (status, pid))
        return json.loads(row[0])


def cache_get(key: str, max_age_hours: float = 24):
    with _conn() as c:
        row = c.execute("SELECT ts,value FROM llm_cache WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    if dt.datetime.now() - dt.datetime.fromisoformat(row[0]) > dt.timedelta(hours=max_age_hours):
        return None
    return json.loads(row[1])


def cache_put(key: str, value) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO llm_cache VALUES(?,?,?)",
                  (key, dt.datetime.now().isoformat(timespec="seconds"), json.dumps(value)))


def llm_calls_today() -> int:
    with _conn() as c:
        row = c.execute("SELECT calls FROM llm_usage WHERE day=?", (dt.date.today().isoformat(),)).fetchone()
    return row[0] if row else 0


def record_llm_usage(inp: int, out: int) -> None:
    day = dt.date.today().isoformat()
    with _conn() as c:
        c.execute("INSERT INTO llm_usage VALUES(?,1,?,?) ON CONFLICT(day) DO UPDATE SET "
                  "calls=calls+1, input_tokens=input_tokens+?, output_tokens=output_tokens+?",
                  (day, inp, out, inp, out))


def llm_usage(days=7) -> list[tuple]:
    with _conn() as c:
        return c.execute("SELECT * FROM llm_usage ORDER BY day DESC LIMIT ?", (days,)).fetchall()


# ---------------------------------------------------------------- open-trade tracking (exits)
def open_trades() -> list[tuple[int, str, str, float, dict]]:
    """Trades placed by Kavach that have not been closed yet: (id, symbol, kind, qty, plan)."""
    with _conn() as c:
        rows = c.execute("SELECT id,symbol,kind,qty,detail FROM trades "
                         "WHERE status IN ('submitted','filled','manual')").fetchall()
    return [(i, s, k, q, json.loads(d)) for i, s, k, q, d in rows]


def update_detail(trade_id: int, plan: dict) -> None:
    with _conn() as c:
        c.execute("UPDATE trades SET detail=? WHERE id=?", (json.dumps(plan, default=str), trade_id))


def record_manual_exit(trade_id: int, price: float) -> str:
    """You closed a ticket trade yourself (e.g. in Wealthsimple): book the exit so reminders stop."""
    for tid, symbol, _kind, _qty, plan in open_trades():
        if tid == trade_id:
            update_detail(tid, {**plan, "exit_price": price})
            mark_closed(tid, f"closed by you in the app @ {price}")
            return f"#{tid} {symbol} recorded as closed at {price}"
    return f"#{trade_id} is not an open trade (see: kavach journal)"


def mark_closed(trade_id: int, reason: str) -> None:
    with _conn() as c:
        c.execute("UPDATE trades SET status=?, broker_ref=broker_ref||? WHERE id=?",
                  ("closed", f" | closed: {reason}", trade_id))


# ---------------------------------------------------------------- small key/value state
def state_get(key: str, default=None):
    with _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT)")
        row = c.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def state_set(key: str, value) -> None:
    with _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT)")
        c.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(value)))


def all_trades(n: int = 50) -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT id,ts,mode,symbol,side,qty,kind,detail,status,broker_ref FROM trades "
                         "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return [{"id": r[0], "ts": r[1], "mode": r[2], "symbol": r[3], "side": r[4], "qty": r[5], "kind": r[6],
             "plan": json.loads(r[7] or "{}"), "status": r[8], "ref": r[9]} for r in rows]
