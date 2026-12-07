"""Hidden launcher for scheduled runs (pythonw: no console window to close by accident).

    pythonw scripts\\session.pyw autotrade --auto --market US --paper

1. git pull --ff-only: pick up the bug fixes you approved and pushed to GitHub main. If the pull
   can't fast-forward (local edits in progress) or there is no network, it keeps the current code.
2. Starts kavach with those arguments in a NEW process, so the freshly pulled code is what runs.
Everything is written to data\\console\\launcher-<date>.log; the exit code is passed on, so the
scheduled task's automatic restart still works if the session dies.
"""
import datetime as dt
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(ROOT, "data", "console")
NO_WINDOW = 0x08000000                       # CREATE_NO_WINDOW (Windows)


def main(args: list[str]) -> int:
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, f"launcher-{dt.date.today().isoformat()}.log"), "a", encoding="utf-8") as log:
        stamp = lambda: dt.datetime.now().strftime("%H:%M:%S")
        try:
            r = subprocess.run(["git", "pull", "--ff-only"], cwd=ROOT, capture_output=True, text=True,
                               timeout=120, creationflags=NO_WINDOW)
            log.write(f"[{stamp()}] git pull: {(r.stdout or r.stderr).strip()[:300]}\n")
        except Exception as e:                    # no git / no network: run the code we have
            log.write(f"[{stamp()}] git pull skipped: {e}\n")
        py = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
        if not os.path.exists(py):
            py = sys.executable
        log.write(f"[{stamp()}] start: kavach {' '.join(args)}\n")
        log.flush()
        code = subprocess.call([py, "-m", "kavach", *args], cwd=ROOT, creationflags=NO_WINDOW)
        log.write(f"[{stamp()}] exit code {code}\n")
        return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
