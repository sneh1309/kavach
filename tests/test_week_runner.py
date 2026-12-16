"""tools/week_runner.py: schedule and double-run guard."""
import datetime as dt
import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("week_runner", pathlib.Path(__file__).parents[1] / "tools" / "week_runner.py")
wr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wr)


def test_plan_orders_india_before_us_and_skips_weekends():
    p = wr.plan(dt.date(2026, 12, 11), dt.date(2026, 12, 14))      # Fri .. Mon
    assert [(m, d.day) for _, _, m, d in p] == [("IN", 11), ("US", 11), ("IN", 14), ("US", 14)]
    start, close, _, _ = p[0]
    assert start < close and start < p[1][0]


def test_reported_session_is_not_run_twice():
    log = "[Wed 15:45 ET] REPORT US 2026-12-09 (session exit 0)\n"
    assert wr.reported(log, "US", dt.date(2026, 12, 9))
    assert not wr.reported(log, "IN", dt.date(2026, 12, 9))


def test_runner_is_paper_only():
    src = (pathlib.Path(__file__).parents[1] / "tools" / "week_runner.py").read_text(encoding="utf-8")
    assert '"--paper"' in src and "--live" not in src.replace("never passes --live", "")


def test_session_that_ended_at_square_off_is_not_restarted():
    # 16 Dec 2026: India squared off at 15:15 IST and was restarted twice (old check: 15:25)
    day = dt.date(2026, 12, 16)
    ist = wr.IST
    assert wr.finished_normally("IN", day, dt.datetime(2026, 12, 16, 15, 15, 5, tzinfo=ist))
    assert not wr.finished_normally("IN", day, dt.datetime(2026, 12, 16, 12, 0, tzinfo=ist))   # crashed midday
    assert wr.finished_normally("US", day, dt.datetime(2026, 12, 16, 15, 45, 10, tzinfo=wr.ET))
    assert not wr.finished_normally("US", day, dt.datetime(2026, 12, 16, 11, 0, tzinfo=wr.ET))


def test_sitting_out_is_not_a_crash():
    log = "[Wed 09:20 ET] START US 2026-12-16\n[10:01:00] SITTING OUT US today: the picks made -1.98R ...\n"
    assert wr.sat_out(log, "US") and not wr.sat_out(log, "IN")
