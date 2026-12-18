"""The preview is written and posted around the week's first kickoff, not on a fixed Thursday."""

from datetime import datetime, timedelta, timezone

from fantasybot.kickoff import decide, game_week, nfl_weeks, plan


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


GAMES = [
    {"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-19", "gametime": "20:15", "home_team": "H1", "away_team": "A1"},
    {"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-22", "gametime": "13:00", "home_team": "H2", "away_team": "A2"},
    {"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-26", "gametime": "12:30", "home_team": "H3", "away_team": "A3"},
    {"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-25", "gametime": "20:00", "home_team": "H4", "away_team": "A4"},
    {"season": "2026", "game_type": "PRE", "week": "1", "gameday": "2026-08-10", "gametime": "19:00", "home_team": "H5", "away_team": "A5"},
    {"season": "2026", "game_type": "REG", "week": "1", "gameday": "2026-09-09", "gametime": "20:20", "home_team": "H6", "away_team": "A6"},
]


def test_the_first_kickoff_sets_the_post_and_write_times():
    normal = plan(2026, 11, GAMES)
    assert normal.kickoff == utc(2026, 11, 20, 1, 15) and normal.known
    assert normal.post_at == utc(2026, 11, 19, 23, 15)  # two hours before kickoff
    assert normal.write_at == utc(2026, 11, 19, 21, 15)

    early = plan(2026, 12, GAMES)
    assert early.kickoff == utc(2026, 11, 26, 1, 0)
    assert early.post_at == utc(2026, 11, 25, 23, 0) and early.write_at == utc(2026, 11, 25, 21, 0)

    assert plan(2026, 1, GAMES).kickoff == utc(2026, 9, 10, 0, 20)


def test_writing_never_starts_before_the_week_does():
    tuesday_game = [{"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-24", "gametime": "09:00", "home_team": "H7", "away_team": "A7"}]
    p = plan(2026, 12, tuesday_game)
    assert p.write_at == p.week_start == utc(2026, 11, 24, 12, 0)


def test_without_the_schedule_the_old_thursday_timing_is_used():
    p = plan(2026, 12, [])
    assert not p.known and p.post_at == p.kickoff - timedelta(hours=2)


def test_a_morning_kickoff_gets_its_post_two_hours_ahead():
    london = [{"season": "2026", "game_type": "REG", "week": "6", "gameday": "2026-10-11", "gametime": "09:30", "home_team": "H8", "away_team": "A8"}]
    p = plan(2026, 6, london)
    assert p.kickoff == utc(2026, 10, 11, 13, 30) and p.post_at == utc(2026, 10, 11, 11, 30)


def test_the_week_follows_the_tuesday_to_tuesday_calendar():
    assert game_week(2026, utc(2026, 11, 24, 11, 0), 18) == 11
    assert game_week(2026, utc(2026, 11, 24, 13, 0), 18) == 12
    assert game_week(2026, utc(2026, 7, 1), 18) is None and game_week(2026, utc(2027, 2, 1), 18) is None


def test_the_season_length_comes_from_the_schedule():
    week19 = [{"season": "2026", "game_type": "REG", "week": str(w), "gameday": "2027-01-17", "gametime": "13:00", "home_team": "H", "away_team": "A"} for w in (18, 19)]
    week19.append({"season": "2026", "game_type": "WC", "week": "20", "gameday": "2027-01-23", "gametime": "13:00", "home_team": "H", "away_team": "A"})
    assert nfl_weeks(week19, 2026) == 19
    assert nfl_weeks(week19, 2027) == 18 and nfl_weeks([], 2026) == 18
    in_week_19 = utc(2027, 1, 14)
    assert game_week(2026, in_week_19, nfl_weeks(week19, 2026)) == 19
    assert game_week(2026, in_week_19, nfl_weeks([], 2026)) is None


def test_when_to_write_and_post():
    p = plan(2026, 12, GAMES)
    both = {"A": "missing", "B": "missing"}
    assert not decide(p, utc(2026, 11, 25, 20, 41), both).write
    d = decide(p, utc(2026, 11, 25, 21, 11), both)
    assert d.write and d.post and "waiting for the time" in d.reason
    assert not decide(p, utc(2026, 11, 25, 17, 11), {"A": "written", "B": "written"}).post
    assert decide(p, utc(2026, 11, 25, 17, 41), {"A": "written", "B": "written"}).post
    assert decide(p, p.kickoff - timedelta(minutes=1), {"A": "written"}).post
    late = decide(p, p.kickoff, {"A": "written", "B": "posted"})
    assert not late.post and not late.write and "kicked off" in late.reason
    retry = decide(p, utc(2026, 11, 25, 23, 11), {"A": "posted", "B": "missing"})
    assert retry.write and retry.post
    done = decide(p, utc(2026, 11, 26, 3, 11), {"A": "posted", "B": "posted"})
    assert not done.write and not done.post and "already posted" in done.reason
    gave_up = decide(p, p.kickoff + timedelta(hours=13), {"A": "missing"})
    assert not gave_up.write and not gave_up.post
    assert not decide(p, p.kickoff + timedelta(days=5), {"A": "written"}).post


def test_the_owner_hears_once_about_a_missed_post():
    p = plan(2026, 12, GAMES)
    assert decide(p, p.kickoff + timedelta(minutes=11), {"A": "written", "B": "posted"}).alert == "preview was written but never posted for A"
    assert decide(p, p.kickoff + timedelta(hours=2), {"A": "written"}).alert == ""
    assert decide(p, p.write_until + timedelta(minutes=11), {"A": "missing"}).alert == "preview never got written for A"
    assert decide(p, p.kickoff - timedelta(hours=1), {"A": "written"}).alert == ""
    assert not decide(p, utc(2026, 11, 25, 12), {}).write


def test_which_leagues_still_need_this_weeks_preview(tmp_path):
    from types import SimpleNamespace

    from fantasybot.history import HistoryStore
    from fantasybot.kickoff import check

    lg = lambda name, sport="nfl", reports=("recap", "preview"): SimpleNamespace(name=name, sport=sport, reports=list(reports))  # noqa: E731
    cfg = SimpleNamespace(leagues=[lg("Written"), lg("Posted"), lg("Missing"), lg("Over"), lg("Hoops", "nba"), lg("Recaps only", reports=("recap",))])
    store = HistoryStore(tmp_path)
    base = {"season": 2026, "report": "preview", "week": 12, "label": "week12-preview"}
    store.save({**base, "league": "Written", "message": "hi"})
    store.save({**base, "league": "Posted", "message": "hi", "posted_at": "2026-11-26T00:00:00+00:00"})
    store.save({"league": "Over", "season": 2026, "report": "wrapped", "label": "season-wrapped", "message": "gg"})
    p, d = check(cfg, store, now=utc(2026, 11, 25, 23, 11), games=GAMES)
    assert p.week == 12 and d.write and d.post
    assert "writing for Missing" in d.reason and "posting for Written, Missing" in d.reason


WEEK15 = [{"season": "2026", "game_type": "REG", "week": "15", "gameday": "2026-12-17", "gametime": "20:15", "home_team": "H9", "away_team": "A9"}]


def test_last_weeks_recap_is_written_once_monday_night_is_over_and_posted_tuesday_at_16_utc():
    from fantasybot.kickoff import decide_recap, finished_week, recap_plan

    assert finished_week(2026, utc(2026, 12, 15, 5), 18) == 13 and finished_week(2026, utc(2026, 12, 15, 7), 18) == 14
    assert finished_week(2026, utc(2026, 12, 17), 18) == 14 and finished_week(2026, utc(2026, 9, 12), 18) is None
    p = recap_plan(2026, 14, WEEK15)
    assert (p.write_at, p.post_at, p.deadline) == (utc(2026, 12, 15, 6), utc(2026, 12, 15, 16), utc(2026, 12, 18, 1, 15))
    assert not decide_recap(p, utc(2026, 12, 15, 5, 59), {"A": "missing"}).write
    early = decide_recap(p, utc(2026, 12, 15, 7, 17), {"A": "missing"})
    assert early.write and not early.post and early.report == "recap"
    assert decide_recap(p, utc(2026, 12, 15, 10, 41), {"A": "written"}).post
    stale = decide_recap(p, p.deadline, {"A": "written", "B": "missing"})
    assert not stale.write and not stale.post and "kicked off" in stale.reason


def test_a_late_tuesday_still_gets_its_recap_from_whichever_check_runs(tmp_path):
    from types import SimpleNamespace

    from fantasybot.history import HistoryStore
    from fantasybot.kickoff import check

    lg = lambda name, reports=("recap", "preview", "gameday"): SimpleNamespace(name=name, sport="nfl", reports=list(reports))  # noqa: E731
    cfg = SimpleNamespace(leagues=[lg("Dynasty"), lg("Redraft"), lg("Over"), lg("Previews only", ("preview",))])
    store = HistoryStore(tmp_path)
    store.save({"league": "Over", "season": 2026, "report": "wrapped", "label": "season-wrapped", "message": "gg"})
    p, d = check(cfg, store, now=utc(2026, 12, 15, 14, 8), games=WEEK15)
    assert d.report == "recap" and p.week == 14 and d.write and d.post and p.post_at == utc(2026, 12, 15, 16)
    assert "writing for Dynasty, Redraft" in d.reason and "Over" not in d.reason and "Previews only" not in d.reason
    for name in ("Dynasty", "Redraft"):
        store.save({"league": name, "season": 2026, "report": "recap", "week": 14, "label": "week14-recap", "message": "hi"})
    p, d = check(cfg, store, now=utc(2026, 12, 16, 2, 57), games=WEEK15)
    assert d.report == "recap" and p.week == 14 and d.post and not d.write and p.post_at < utc(2026, 12, 16, 2, 57)
    for name in ("Dynasty", "Redraft"):
        store.save({"league": name, "season": 2026, "report": "recap", "week": 14, "label": "week14-recap", "message": "hi",
                    "posted_at": "2026-12-16T03:00:00+00:00"})
    d = check(cfg, store, now=utc(2026, 12, 16, 9, 37), games=WEEK15)[1]
    assert not d.write and not d.post


def test_a_dynasty_outlook_run_belongs_to_the_wednesday_it_was_scheduled_for():
    from datetime import date

    from fantasybot.kickoff import outlook_wednesday

    assert outlook_wednesday(utc(2026, 12, 2, 5, 3)) == date(2026, 12, 2)
    assert outlook_wednesday(utc(2026, 10, 8, 2, 0)) == date(2026, 10, 7)
    assert outlook_wednesday(utc(2026, 12, 16, 15, 50)) is None and outlook_wednesday(utc(2026, 12, 3, 1)) == date(2026, 12, 2)
    assert outlook_wednesday(utc(2026, 12, 9, 22)) is None



def test_an_hourly_check_always_writes_the_preview_at_least_an_hour_before_it_posts():
    for minute in range(60):
        game = [{"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-19", "gametime": f"20:{minute:02d}", "home_team": "H", "away_team": "A"}]
        p = plan(2026, 11, game)
        first_check = p.write_at + timedelta(minutes=(11 - p.write_at.minute) % 60)
        assert p.post_at - first_check >= timedelta(hours=1), minute


def test_with_no_schedule_the_preview_still_posts_before_a_wednesday_night_opener():
    real_kickoff = plan(2026, 1, GAMES).kickoff
    blind = plan(2026, 1, [])
    assert not blind.known and blind.deadline < real_kickoff and blind.post_at < real_kickoff
    assert plan(2026, 12, []).deadline < plan(2026, 12, GAMES).kickoff


def test_a_preview_nobody_wrote_by_kickoff_is_given_up_not_written():
    p = plan(2026, 11, GAMES)
    d = decide(p, p.kickoff + timedelta(hours=1), {"L": "missing"})
    assert not d.write and not d.post and "gave up writing" in d.reason
