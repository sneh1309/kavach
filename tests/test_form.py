import datetime as dt

from kavach import universe as uv


def _s(day, picks_r, picker_r=None):
    s = {"day": day, "picks_R": picks_r}
    if picker_r is not None:
        s["pickers"] = {"current": {"R": picker_r}}
    return s


def test_form_uses_last_days_before_today_and_prefers_the_lab_re_pick():
    labs = [_s("2026-12-07", 5.0), _s("2026-12-08", -1.0), _s("2026-12-09", 0.5),
            _s("2026-12-10", -1.0), _s("2026-12-11", -1.0), _s("2026-12-15", -0.86, -0.27),
            _s("2026-12-16", 9.0)]                                  # today: not known yet at the open
    r, n = uv.form_from_lab(labs, dt.date(2026, 12, 16), 5)
    assert n == 5 and r == round(-1.0 + 0.5 - 1.0 - 1.0 - 0.27, 2)  # 12-07 is outside the window
    assert not uv.should_trade(r, n)


def test_trades_when_recent_picks_made_money_or_history_is_short():
    assert uv.should_trade(0.4, 5)
    assert not uv.should_trade(0.0, 5)                 # breaking even is not a reason to trade
    assert uv.should_trade(-3.0, 2)                    # fresh install / holidays: trade as normal
    assert uv.form_from_lab([], dt.date(2026, 12, 16), 5) == (0, 0)
