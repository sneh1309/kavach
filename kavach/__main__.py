"""KAVACH - your trading shield.   Type `kavach` alone for the easy menu.

  kavach setup               guided first-time setup (keys stored encrypted)
  kavach status              accounts, risk limits, safety state
  kavach markets [IN|US|CA]  how world markets moved and what it means today
  kavach analyze SYMBOL      full analysis + trade plans (no order)
  kavach trade SYMBOL [n]    analyse and place plan n (asks you first)
  kavach scan                check the whole watchlist
  kavach autoscan            scan + queue best trades for approval (scheduled)
  kavach manage              check open trades and close at profit/stop/expiry (scheduled)
  kavach pending | approve ID | reject ID
  kavach journal             trade history
  kavach closed ID PRICE     you closed a ticket trade yourself (Wealthsimple): record it, stop reminders
  kavach backtest SYMBOL [long|short]  how the signal did on past years
  kavach edge [SYMBOL] [--refresh]     which symbols have a proven edge (the edge gate)
  kavach serve               TradingView webhook receiver
  kavach autotrade [--paper]           AUTOPILOT: trades index options all day (every index in
                                       autotrader.underlyings, side by side), stops at close
  kavach autotrade --auto [--market IN|US|ALL]  AUTO-PICK: reads your balance, picks today's movers
                                       from the tested universe, trades them side by side
  kavach universe [IN|US] [--refresh]  which stocks/indices have a tested edge (weekly)
  kavach autotrade --pick-backtest --market IN   does picking movers beat trading blindly? (honest check)
  kavach lab [IN|US] [--day YYYY-MM-DD]  after the close: replay the day for every tradable name (paper)
  kavach lab --week                    roll up the last 7 lab days (picker vs average, calls vs puts)
  kavach autotrade --replay YYYY-MM-DD replay a past day candle by candle with the full decision log
  kavach autotrade --backtest          replay ~60 days and report win rate, R, worst day, drawdown
  kavach autotrade --walkforward       tune on older days, judge on unseen recent days (honest check)
  kavach dashboard           live chart + paper trading in your browser (http://127.0.0.1:8788)
  kavach update-model        move the news-reader to the newest Claude model
  kavach usage               Claude tokens used per day
  kavach resume              restart trading after a safety halt
  kavach unlock angelone     allow Angel One login again after a failed login
  kavach set-secret NAME     store one secret in Windows Credential Manager
"""
from __future__ import annotations

import getpass
import json
import re
import secrets
import sys

from . import engine, journal, safety
from .config import ROOT, get_secret, set_secret, settings
from .markets import describe, global_context, market_of

BANNER = r"""
  _  __                     _
 | |/ /__ ___ ____ _ __ ___| |__     KAVACH  - your trading shield
 | ' </ _` \ V / _` / _/ _ \ '_ \    risk first. profits second.
 |_|\_\__,_|\_/\__,_\__\___/_| |_|
"""


def _broker(symbol=None):
    from .brokers import get_broker
    return get_broker(symbol)


def _markets_in_use() -> list[str]:
    return sorted({market_of(s) for s in settings()["watchlist"]})


# ----------------------------------------------------------------------------- commands
def cmd_status():
    cfg = settings()
    print(f"Mode: {cfg['mode'].upper()}")
    from .risk import account_gates
    for m in _markets_in_use():
        sample = next(s for s in cfg["watchlist"] if market_of(s) == m)
        try:
            b = _broker(sample)
            a = b.account()
            cur = "₹" if m == "IN" else "$"
            print(f"[{m}] {b.name}: equity {cur}{a.equity:,.0f}  cash {cur}{a.cash:,.0f}  "
                  f"today {cur}{a.day_pnl:,.0f}  open {a.open_positions}  trades today {a.trades_today}")
            print("     limits:", account_gates(a, cfg["risk"]) or "all clear")
        except Exception as e:
            print(f"[{m}] not connected: {e}")
    halted = journal.state_get("halted")
    print("Safety:", f"HALTED - {halted}" if halted else "OK")


def cmd_scan(auto: bool, market: str | None = None):
    cfg = settings()
    accounts = {}
    from .markets import market_is_open
    symbols = [s for s in cfg["watchlist"] if not market or market_of(s) == market]
    if auto and market and not market_is_open(market):
        print(f"{market} market is closed now - nothing to do")
        return
    for sym in symbols:
        try:
            b = _broker(sym)
            acct = accounts.get(b.name) or b.account()
            accounts[b.name] = acct
            r = engine.analyze(sym, acct)
        except Exception as e:
            print(f"{sym}: error {e}")
            continue
        if r["tradeable"] and any(p["ok"] for p in r["plans"]):
            engine.print_report(r)
            if auto:
                idx = next(i for i, p in enumerate(r["plans"]) if p["ok"])
                print(engine.execute(b, r, idx, interactive=False))
                accounts.pop(b.name, None)
        else:
            why = "; ".join(r.get("blocked", [])) or "signal not strong enough"
            print(f"{sym:<14} {r['direction']:<6} score {r['score']:>5}  - no trade ({why})")


def cmd_manage(only_open: bool = False):
    from .exits import manage
    from .markets import market_is_open
    for m in _markets_in_use() or ["US"]:
        if only_open and not market_is_open(m):
            continue
        sample = next((s for s in settings()["watchlist"] if market_of(s) == m), None)
        b = _broker(sample)
        for line in manage(b, m):        # each market is managed once, by its own broker
            print(f"[{b.name}] {line}")


def cmd_edge(symbols: list[str], refresh: bool):
    from .backtest import edge_check
    cfg = settings()
    if refresh:
        for s in symbols:
            for side in ("long", "short"):
                journal.cache_put(f"edge:{s}:{side}", None)
    print("Checking each symbol's own history (first run can take a minute; cached for a week)\n")
    print(f"{'SYMBOL':<14}{'SIDE':<7}{'TRADES':>7}{'WIN':>7}{'PER TRADE':>11}{'RETURN':>9}  VERDICT")
    for s in symbols:
        for side in ("long", "short"):
            e = edge_check(s, side, cfg)
            if "trades" not in e:
                print(f"{s:<14}{side:<7}  {e['reason']}")
                continue
            verdict = "TRADE ALLOWED" if e["ok"] else ("blocked - too few trades" if "not enough" in e["reason"]
                                                        else "blocked - no edge")
            print(f"{s:<14}{side:<7}{e['trades']:>7}{e['win_rate']:>7.0%}{e['expectancy_r']:>+10.2f}R"
                  f"{e['return_pct']:>+8.1f}%  {verdict}")
    print("\nPER TRADE = average result per trade in units of risk (+0.20R = you gain 20% of what you risk).")


def cmd_setup():
    print(BANNER)
    print("Welcome! I'll ask for your keys one at a time. What you type is hidden and saved\n"
          "encrypted in Windows Credential Manager - never in a file, never sent anywhere else.\n"
          "Press Enter to skip anything you don't use.\n")

    def ask(name, prompt, hidden=True):
        have = " (already saved - Enter keeps it)" if get_secret(name) else ""
        val = (getpass.getpass if hidden else input)(f"  {prompt}{have}: ").strip()
        if val:
            set_secret(name, val)

    if input("Do you trade INDIAN stocks/options with Angel One? (y/n): ").lower().startswith("y"):
        print("\n  Get these from smartapi.angelone.in -> 'Create an App' (API key),\n"
              "  your Angel One client ID, your 4-digit PIN, and the TOTP secret shown\n"
              "  when you enable TOTP at smartapi.angelone.in/enable-totp.")
        ask("ANGEL_API_KEY", "SmartAPI API key")
        ask("ANGEL_CLIENT_CODE", "Client ID (e.g. A123456)", hidden=False)
        ask("ANGEL_PIN", "4-digit PIN")
        ask("ANGEL_TOTP_SECRET", "TOTP secret (the long code, not the 6 digits)")
        ask("PAPER_EQUITY_IN", "Practice money for paper mode in rupees (e.g. 500000)", hidden=False)
    if input("\nDo you trade US stocks/options with Alpaca? (y/n): ").lower().startswith("y"):
        print("  Get PAPER keys at app.alpaca.markets -> Paper Trading -> API Keys.")
        ask("ALPACA_API_KEY", "Alpaca API key ID")
        ask("ALPACA_SECRET_KEY", "Alpaca secret key")
    if input("\nUse Claude to read the news? (small cost, recommended) (y/n): ").lower().startswith("y"):
        print("  Get a key at platform.claude.com -> API Keys. Set a monthly limit there (e.g. $5).")
        ask("ANTHROPIC_API_KEY", "Claude API key")
    if not get_secret("WEBHOOK_PASSPHRASE"):
        set_secret("WEBHOOK_PASSPHRASE", secrets.token_urlsafe(24))
    if input("\nPhone alerts with the free 'ntfy' app? (y/n): ").lower().startswith("y"):
        topic = get_secret("NTFY_TOPIC") or "kavach-" + secrets.token_hex(12)
        set_secret("NTFY_TOPIC", topic)   # kept secret: anyone with the name can read your alerts
        print(f"  Install 'ntfy' on your phone and subscribe to:  {topic}")
    print("\nDone! You are in PAPER (practice) mode. Try:  kavach status   then   kavach scan\n")


def cmd_menu():
    print(BANNER)
    items = [
        ("Check my account", lambda: cmd_status()),
        ("What are world markets doing today?", lambda: [print(describe(global_context(m)))
                                                          for m in _markets_in_use()]),
        ("Find trades for today", lambda: cmd_scan(False)),
        ("Which stocks have a proven edge?", lambda: cmd_edge(settings()["watchlist"], False)),
        ("Analyse one stock", lambda: main(["analyze",
                                            input("Symbol (e.g. RELIANCE.NS, NIFTY, AAPL): ").strip()])),
        ("Trades waiting for my approval", lambda: main(["pending"])),
        ("Approve a trade", lambda: main(["approve", input("Number: ").strip()])),
        ("Check open trades / close if needed", lambda: cmd_manage()),
        ("My trade history", lambda: main(["journal"])),
        ("Setup / change keys", lambda: cmd_setup()),
    ]
    while True:
        print()
        for i, (label, _) in enumerate(items, 1):
            print(f"  {i}. {label}")
        print("  0. Exit")
        choice = input("\nChoose a number: ").strip()
        if choice in ("0", "q", ""):
            return
        if choice.isdigit() and 1 <= int(choice) <= len(items):
            try:
                items[int(choice) - 1][1]()
            except Exception as e:
                print(f"\nSomething went wrong: {e}\n(Nothing was sent to your broker.)")
            input("\nPress Enter to go back to the menu...")


# ----------------------------------------------------------------------------- dispatcher
def headless_output(argv: list[str]) -> None:
    """Started hidden (pythonw, no console window to close by accident): send all output to
    data/console/<cmd>-<date>.log instead of nowhere, so crashes are still visible."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    import datetime as _dt
    from .config import DATA_DIR
    d = DATA_DIR / "console"
    d.mkdir(parents=True, exist_ok=True)
    name = "-".join(a.strip("-") for a in argv[:4] if a) or "kavach"
    f = open(d / f"{name}-{_dt.date.today().isoformat()}.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or f
    sys.stderr = sys.stderr or f


def main(argv: list[str]) -> None:
    headless_output(argv)
    if not argv or argv[0] == "menu":
        return cmd_menu()
    if argv[0] in ("-h", "--help", "help") or "--help" in argv or "-h" in argv:   # help never runs a command
        print(__doc__)
        return
    cmd, args = argv[0], argv[1:]
    cfg = settings()

    if cmd == "setup":
        cmd_setup()
    elif cmd == "set-secret":
        set_secret(args[0], getpass.getpass(f"{args[0]} (hidden): "))
        print("saved to Windows Credential Manager")
    elif cmd == "status":
        cmd_status()
    elif cmd == "markets":
        for m in ([args[0].upper()] if args else _markets_in_use()):
            print(describe(global_context(m)))
    elif cmd == "analyze":
        sym = args[0].upper()
        engine.print_report(engine.analyze(sym, _broker(sym).account()))
    elif cmd == "trade":
        sym = args[0].upper()
        b = _broker(sym)
        r = engine.analyze(sym, b.account())
        engine.print_report(r)
        if r["plans"]:
            idx = int(args[1]) if len(args) > 1 else next((i for i, p in enumerate(r["plans"]) if p["ok"]), 0)
            print(engine.execute(b, r, idx, interactive=True))
    elif cmd in ("scan", "autoscan"):
        cmd_scan(cmd == "autoscan", args[0].upper() if args else None)
    elif cmd == "manage":
        cmd_manage(only_open="--open-only" in args)
    elif cmd == "pending":
        rows = journal.list_pending()
        for pid, ts, t in rows:
            p = t["report"]["plans"][t["plan_index"]]
            print(f"#{pid} {ts} {t['report']['symbol']} {p['kind']} qty={p['qty']} risk={p['risk']}")
        if not rows:
            print("nothing waiting")
    elif cmd in ("approve", "reject"):
        t = journal.set_pending(int(args[0]), "approved" if cmd == "approve" else "rejected")
        if not t:
            print("no such pending order")
        elif cmd == "approve":
            sym = t["report"]["symbol"]
            b = _broker(sym)
            r = engine.analyze(sym, b.account())   # fresh prices: never execute a stale ticket
            engine.print_report(r)
            kind = t["report"]["plans"][t["plan_index"]]["kind"]
            idx = next((i for i, p in enumerate(r["plans"]) if p["kind"] == kind), None)
            print("setup no longer valid" if idx is None else engine.execute(b, r, idx, interactive=True))
        else:
            print("rejected")
    elif cmd == "journal":
        for row in journal.recent_trades():
            print(row)
    elif cmd == "backtest":
        from .backtest import run
        from .data import get_bars
        side = args[1].lower() if len(args) > 1 and args[1].lower() in ("long", "short") else "long"
        print(json.dumps(run(get_bars(args[0].upper(), days=cfg["strategy"].get("backtest_days", 1500)),
                             cfg["strategy"]["min_score_to_trade"], cfg["risk"]["atr_stop_multiple"],
                             cfg["risk"]["min_reward_risk"], cfg["risk"]["risk_per_trade_pct"], side=side),
                         indent=2))
    elif cmd == "edge":
        syms = [a.upper() for a in args if not a.startswith("--")] or cfg["watchlist"]
        cmd_edge(syms, "--refresh" in args)
    elif cmd == "autotrade":
        from .autopilot import autopilot_cfg, run_session
        und = args[args.index("--underlying") + 1].upper() if "--underlying" in args else None
        acfg = autopilot_cfg(und)
        if "--replay" in args or "--backtest" in args or "--walkforward" in args:
            import datetime as dt
            from .angelone import scrip_master
            from .autotrader import backtest, load_history, replay_day, walk_forward
            master, hist = scrip_master(), load_history(acfg["underlying"])
            if "--replay" in args:
                day = dt.date.fromisoformat(args[args.index("--replay") + 1])
                print(f"Replaying {acfg['underlying']} on {day} (paper, modelled premiums, real candles)\n")
                eng = replay_day(day, *hist, master, acfg, log=lambda t, m: print(f"[{t:%H:%M}] {m}"))
                from .autotrader import MARKETS, market_for
                cur = MARKETS[market_for(acfg["underlying"])]["currency"]
                print(f"\nDay result: {eng.trades} trade(s), P&L {cur}{eng.pnl:,.0f}")
            elif "--backtest" in args:
                print(json.dumps(backtest(acfg, master, hist), indent=2, default=str))
            else:
                print("Walk-forward: choosing settings on older days, testing on unseen recent days...\n")
                print(json.dumps(walk_forward(acfg, master, hist), indent=2, default=str))
        elif "--auto" in args:
            from .universe import run_auto
            mk = args[args.index("--market") + 1].upper() if "--market" in args else "ALL"
            if mk == "ALL":                       # one picker per market, each waits for its own open
                import subprocess
                import sys
                ps = [subprocess.Popen([sys.executable, "-m", "kavach", "autotrade", "--auto", "--market", m]
                                       + (["--paper"] if "--paper" in args else [])) for m in ("IN", "US")]
                for p in ps:
                    p.wait()
            else:
                run_auto(mk, force_paper="--paper" in args)
        elif "--pick-backtest" in args:
            from .universe import picker_backtest
            picker_backtest(args[args.index("--market") + 1].upper() if "--market" in args else "IN")
        else:
            from .autopilot import group_members, run_group
            if und is None and len(group_members("IN")) > 1:
                run_group(force_paper="--paper" in args)       # NIFTY + BANKNIFTY side by side
            else:
                run_session(force_paper="--paper" in args, underlying=und)
    elif cmd == "closed":
        from .journal import record_manual_exit
        print(record_manual_exit(int(args[0]), float(args[1])))
    elif cmd == "lab":
        from .lab import run_lab, week_report
        if "--week" in args:
            print(week_report())
        else:
            import datetime as dt
            day = dt.date.fromisoformat(args[args.index("--day") + 1]) if "--day" in args else None
            for m in [a.upper() for a in args if a.upper() in ("IN", "US")] or ["IN", "US"]:
                run_lab(m, day)
    elif cmd == "universe":
        from .universe import scan_universe
        mk = next((a.upper() for a in args if a.upper() in ("IN", "US")), None)
        for m in ([mk] if mk else ["IN", "US"]):
            print(f"Tested universe for {m} (~60 days each; cached a week, --refresh to redo):")
            scan_universe(m, refresh="--refresh" in args)
    elif cmd == "dashboard":
        import uvicorn
        print("Kavach Live: open http://127.0.0.1:8788 in your browser (Ctrl+C to stop)")
        uvicorn.run("kavach.dashboard:app", host="127.0.0.1", port=8788, log_level="warning")
    elif cmd == "serve":
        import uvicorn
        wh = cfg["webhook"]
        uvicorn.run("kavach.webhook:app", host=wh["host"], port=wh["port"], log_level="info")
    elif cmd == "update-model":
        from .llm import update_model
        print(update_model())
    elif cmd == "usage":
        print("day | calls | input tokens | output tokens")
        for row in journal.llm_usage():
            print(row)
    elif cmd == "resume":
        safety.resume()
        print("safety halt cleared - trading allowed again")
    elif cmd == "unlock":
        safety.unlock(args[0] if args else "angelone")
        print("login unfrozen. Double-check your PIN/TOTP secret before the next run.")
    else:
        print(f"unknown command {cmd}\n{__doc__}")


def entry() -> None:
    import logging
    import warnings
    warnings.filterwarnings("ignore")                       # library noise confuses non-technical users
    for name in ("yfinance", "logzero_default", "urllib3"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main(sys.argv[1:])


if __name__ == "__main__":
    entry()
