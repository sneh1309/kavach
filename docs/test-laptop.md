# Test laptop: run the tests on a spare PC, fix bugs with Claude

Use a spare laptop as the only machine that runs Kavach's trading sessions. Your main laptop
stays free: you chat with Claude there, and nothing trades on it.

| | Main laptop | Test laptop |
|---|---|---|
| Runs trading sessions | No | Yes: paper now, live later |
| Claude | Chat, code changes | Reads the logs after each close, finds and fixes bugs |
| Broker keys | None | Only here, and only when you test with a real broker |

## How a bug fix travels

1. The test laptop runs the day's session hidden: no window to close by accident.
2. After the close, Claude on the test laptop reads `data\sessions\` and reports the trades,
   P&L and any errors.
3. For a real bug, Claude writes the fix and a test, runs all tests, and **asks you** before
   pushing to GitHub.
4. Before the next session, the test laptop runs `git pull` automatically, so it always starts
   with the fixes you approved.

Logs, trades and balances live in `data\`, which git never uploads: GitHub only ever receives
code you approved. The repository is public, so this matters.

## Set up the test laptop (once)

Install Git and the Claude desktop app, then in PowerShell:

```powershell
winget install -e --id Git.Git
```

```powershell
git clone https://github.com/sneh1309/kavach.git $HOME\kavach
```

```powershell
powershell -ExecutionPolicy Bypass -File $HOME\kavach\scripts\install.ps1
```

In the guided setup, skip broker keys for now (paper needs none) and answer **No** to the
automatic schedule. Check the install:

```powershell
cd $HOME\kavach; .venv\Scripts\python -m pytest -q tests
```

Then install the paper test schedule (hidden sessions, auto-update, auto-restart):

```powershell
powershell -ExecutionPolicy Bypass -File $HOME\kavach\scripts\install_paper_week.ps1
```

| Task | When (market time) | What |
|---|---|---|
| Kavach-Paper-India | 09:05 IST | India paper session |
| Kavach-Paper-US | 09:20 ET | US + Canada paper session |
| Kavach-Paper-Lab-India / -US | after each close | replay every name, log how the market moved |
| Kavach-Paper-Universe | Sunday 1 pm | weekly re-test of which names have an edge |

Pause everything: `Get-ScheduledTask -TaskName "Kavach-Paper-*" | Disable-ScheduledTask`

## Claude on the test laptop

Open the `kavach` folder in Claude's Code tab. Claude reads `CLAUDE.md` automatically, so it
follows the safety rules (paper only, never raise risk limits, never store secrets in files,
ask before every push). After each close, ask:

> Read today's logs in data\sessions\ and data\console\, show me the trades and P&L, and fix
> any bugs you find with tests.

Chats don't sync between computers: the test laptop's Claude starts fresh, which is fine,
because everything it needs is in the repository.

## Where to look

- `data\sessions\` - one log per market and name per day: every buy, sell and decision
- `data\console\launcher-<date>.log` - git pull result, start and exit code of each session
- `data\lab\lab-journal.md` - the daily replay of every name

!!! warning "Keep it on and online"
    The test laptop must stay on, plugged in and online during market hours. A session that
    stops is restarted by Windows and carries on with its open positions and the day's P&L.
