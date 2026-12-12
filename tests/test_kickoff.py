"""The preview is written and posted around the week's first kickoff, not on a fixed Thursday."""

from datetime import datetime, timedelta, timezone

from fantasybot.kickoff import decide, game_week, plan


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


GAMES = [
    {"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-19", "gametime": "20:15"},
    {"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-22", "gametime": "13:00"},
    {"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-26", "gametime": "12:30"},
    {"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-25", "gametime": "20:00"},
    {"season": "2026", "game_type": "PRE", "week": "1", "gameday": "2026-08-10", "gametime": "19:00"},
    {"season": "2026", "game_type": "REG", "week": "1", "gameday": "2026-09-09", "gametime": "20:20"},
]


def test_the_first_kickoff_sets_the_post_and_write_times():
    normal = plan(2026, 11, GAMES)
    assert normal.kickoff == utc(2026, 11, 20, 1, 15) and normal.known
    assert normal.post_at == utc(2026, 11, 20, 0, 15)
    assert normal.write_at == utc(2026, 11, 19, 5, 15)

    early = plan(2026, 12, GAMES)
    assert early.kickoff == utc(2026, 11, 26, 1, 0)
    assert early.post_at == utc(2026, 11, 26, 0, 0) and early.write_at == utc(2026, 11, 25, 5, 0)

    assert plan(2026, 1, GAMES).kickoff == utc(2026, 9, 10, 0, 20)


def test_writing_never_starts_before_the_week_does():
    tuesday_game = [{"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-24", "gametime": "20:00"}]
    p = plan(2026, 12, tuesday_game)
    assert p.write_at == p.week_start == utc(2026, 11, 24, 12, 0)


def test_without_the_schedule_the_old_thursday_timing_is_used():
    p = plan(2026, 12, [])
    assert not p.known and p.post_at == utc(2026, 11, 26, 16, 0)


def test_the_week_follows_the_tuesday_to_tuesday_calendar():
    assert game_week(2026, utc(2026, 11, 24, 11, 0)) == 11
    assert game_week(2026, utc(2026, 11, 24, 13, 0)) == 12
    assert game_week(2026, utc(2026, 7, 1)) is None and game_week(2026, utc(2027, 2, 1)) is None


def test_when_to_write_and_post():
    p = plan(2026, 12, GAMES)
    both = {"A": "missing", "B": "missing"}
    assert not decide(p, utc(2026, 11, 25, 3, 41), both).write
    d = decide(p, utc(2026, 11, 25, 5, 41), both)
    assert d.write and not d.post
    assert not decide(p, utc(2026, 11, 25, 18, 11), {"A": "written", "B": "written"}).post
    assert decide(p, utc(2026, 11, 25, 19, 11), {"A": "written", "B": "written"}).post
    assert decide(p, p.kickoff - timedelta(minutes=1), {"A": "written"}).post
    late = decide(p, p.kickoff, {"A": "written", "B": "posted"})
    assert not late.post and not late.write and "kicked off" in late.reason
    retry = decide(p, utc(2026, 11, 25, 23, 11), {"A": "posted", "B": "missing"})
    assert retry.write and retry.post
    done = decide(p, utc(2026, 11, 26, 3, 11), {"A": "posted", "B": "posted"})
    assert not done.write and not done.post and "already posted" in done.reason
    gave_up = decide(p, p.kickoff + timedelta(hours=13), {"A": "missing"})
    assert not gave_up.write and not gave_up.post
    assert not decide(p, p.week_end, {"A": "written"}).post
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
