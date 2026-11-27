"""Console + log file + optional phone push via ntfy (https://ntfy.sh)."""
from __future__ import annotations

import datetime as dt

import requests

from .config import DATA_DIR, get_secret, settings


def notify(title: str, body: str) -> None:
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n=== {title} ===\n{body}\n")
    with open(DATA_DIR / "kavach.log", "a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {title}\n{body}\n\n")
    topic = get_secret("NTFY_TOPIC") or (settings().get("notifications") or {}).get("ntfy_topic")
    if topic:
        try:
            requests.post(f"https://ntfy.sh/{topic}", data=body.encode(), timeout=10,
                          headers={"Title": title.encode("ascii", "ignore").decode()})
        except requests.RequestException:
            pass
