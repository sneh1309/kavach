"""Guards the PUBLIC repository: fails if anything that looks like a secret is committed."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PATTERNS = {
    "Anthropic key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "Alpaca key id": re.compile(r"\b(PK|AK)[A-Z0-9]{16,}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "filled secret in env file": re.compile(
        r"^(ANGEL_PIN|ANGEL_TOTP_SECRET|ANGEL_API_KEY|ALPACA_SECRET_KEY|ANTHROPIC_API_KEY|"
        r"WEBHOOK_PASSPHRASE|NTFY_TOPIC)=\S+", re.M),
    "ntfy topic in config": re.compile(r'ntfy_topic:\s*"[^"]+"'),
}


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [ROOT / f for f in out.splitlines() if f]
    except Exception:
        return [p for p in ROOT.rglob("*") if p.is_file() and ".venv" not in p.parts and ".git" not in p.parts]


def test_no_secrets_in_repo():
    hits = []
    for f in tracked_files():
        if f.suffix in (".png", ".jpg", ".ico", ".db") or not f.exists():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        for name, pat in PATTERNS.items():
            if f.name == "test_repo_safety.py":
                continue
            if pat.search(text):
                hits.append(f"{f.relative_to(ROOT)}: {name}")
    assert not hits, "Possible secrets - remove before pushing:\n" + "\n".join(hits)


def test_private_files_are_ignored():
    gi = (ROOT / ".gitignore").read_text()
    for must in (".env", "data/*", ".venv/"):
        assert must in gi


def test_every_module_imports():
    """Catches syntax errors in modules no other test touches (e.g. the CLI)."""
    import importlib
    for f in (ROOT / "kavach").glob("*.py"):
        if f.stem not in ("angelone",):          # needs the optional Angel One SDK at import
            importlib.import_module(f"kavach.{f.stem}")
    import kavach.__main__ as cli
    assert "edge" in cli.__doc__
