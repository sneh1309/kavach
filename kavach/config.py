"""Settings loader. Secrets come from Windows Credential Manager (keyring) first, then .env."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
KEYRING_SERVICE = "kavach-trading"

load_dotenv(ROOT / ".env")


@lru_cache
def settings() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if cfg.get("mode") not in ("paper", "manual", "live"):
        raise ValueError("config.yaml: mode must be paper, manual or live")
    cfg["watchlist"] = [s.upper() for s in cfg.get("watchlist", [])]
    return cfg


def get_secret(name: str, default: str = "") -> str:
    try:
        import keyring
        val = keyring.get_password(KEYRING_SERVICE, name)
        if val:
            return val
    except Exception:
        pass
    return os.getenv(name, default)


def set_secret(name: str, value: str) -> None:
    import keyring
    keyring.set_password(KEYRING_SERVICE, name, value)


def live_trading_allowed() -> bool:
    return settings()["mode"] == "live" and get_secret("CONFIRM_LIVE").strip().lower() == "yes"
