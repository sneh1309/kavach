"""Tests must never touch the real alert log or send phone alerts (ntfy)."""
import pytest


@pytest.fixture(autouse=True)
def _no_real_alerts(tmp_path, monkeypatch):
    from kavach import notify
    monkeypatch.setattr(notify, "DATA_DIR", tmp_path)
    monkeypatch.setattr(notify, "get_secret", lambda *a, **k: None)
    monkeypatch.setattr(notify, "settings", lambda: {})
