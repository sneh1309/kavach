"""Paper-trading week runner (PAPER only - it never passes --live).

Runs the NEXT unreported session, then exits, so whoever launched it gets told after each close:
  India  09:05-15:35 IST (the previous evening in Toronto)
  US/CA  09:20-15:50 ET
A session that stops before its close is restarted (a same-day restart restores the day's picks,
open positions and P&L). The daily lab replay runs only AFTER the market has closed.

usage: python tools/week_runner.py [first-day YYYY-MM-DD] [last-day YYYY-MM-DD]   (default: this Mon-Fri)
"""
import datetime as dt
import os
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
ET, IST = ZoneInfo("America/New_York"), ZoneInfo("Asia/Kolkata")
LOG = os.path.join(ROOT, "data", "console", "week-runner.log")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def plan(first: dt.date, last: dt.date) -> list[tuple]:
    """(start, close, market, day) for every weekday session, in time order. Pure (tested)."""
    out, d = [], first
    while d <= last:
        if d.weekday() < 5:
            out.append((dt.datetime.combine(d, dt.time(9, 5), IST), dt.datetime.combine(d, dt.time(15, 35), IST), "IN", d))
            out.append((dt.datetime.combine(d, dt.time(9, 20), ET), dt.datetime.combine(d, dt.time(15, 50), ET), "US", d))
        d += dt.timedelta(days=1)
    return sorted(out)


# When a normal session ends by itself: India squares off at 15:15 IST, the US at 15:45 ET.
# (16 Dec 2026: the check used "10 min before 15:35", so a finished India day was restarted twice.)
SQUARE_OFF = {"IN": (dt.time(15, 15), IST), "US": (dt.time(15, 45), ET)}


def finished_normally(market: str, day: dt.date, now: dt.datetime) -> bool:
    """Pure (tested): the session stopped at or after its square-off, so do not restart it."""
    t, tz = SQUARE_OFF[market]
    return now >= dt.datetime.combine(day, t, tz) - dt.timedelta(minutes=2)


def sat_out(log_text: str, market: str) -> bool:
    """Pure (tested): the session chose to sit the day out (recent losing streak) - not a crash."""
    return f"SITTING OUT {market} today" in log_text


def reported(log_text: str, market: str, day: dt.date) -> bool:
    return f"REPORT {market} {day}" in log_text


def say(msg):
    line = f"[{dt.datetime.now(ET):%a %H:%M ET}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def call(args):
    with open(LOG, "a", encoding="utf-8") as f:
        return subprocess.call([PY, "-m", "kavach", *args], cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                               creationflags=NO_WINDOW, env=ENV)


def run_session(market, day):
    code = -1
    for attempt in range(1, 5):
        code = call(["autotrade", "--auto", "--market", market, "--paper"])
        if finished_normally(market, day, dt.datetime.now(dt.timezone.utc)):
            return code
        text = open(LOG, encoding="utf-8", errors="ignore").read()
        if sat_out(text[text.rfind(f"START {market} {day}"):], market):
            return code
        say(f"{market} session stopped before the close (exit {code}, attempt {attempt}) - restarting in 5 min")
        time.sleep(300)
    say(f"{market} session kept stopping - gave up for today")
    return code


def main():
    today = dt.date.today()
    first = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else today - dt.timedelta(days=today.weekday())
    last = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else first + dt.timedelta(days=4 - first.weekday())
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    say("week runner: waiting for the next session")
    for start, close, market, day in plan(first, last):
        if dt.datetime.now(dt.timezone.utc) >= close:
            continue
        text = open(LOG, encoding="utf-8", errors="ignore").read() if os.path.exists(LOG) else ""
        if reported(text, market, day):
            continue
        wait = (start - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if wait > 0:
            say(f"next: {market} {day} starts {start.astimezone(ET):%a %H:%M} ET")
            time.sleep(wait)
        say(f"START {market} {day}")
        code = run_session(market, day)
        rest = (close - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if rest > 0:                                   # the lab needs the full day's candles
            time.sleep(rest)
        call(["lab", market, "--day", day.isoformat()])
        say(f"REPORT {market} {day} (session exit {code})")
        return                                         # one session per launch
    say("WEEK DONE")


if __name__ == "__main__":
    main()
