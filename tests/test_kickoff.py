"""The preview is written and posted around the week's first kickoff, not on a fixed Thursday."""

from datetime import datetime, timedelta, timezone

from fantasybot.kickoff import decide, game_week, plan


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


# nflverse rows (kickoff times are US Eastern)
GAMES = [
    {"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-19", "gametime": "20:15"},  # Thursday night
    {"season": "2026", "game_type": "REG", "week": "11", "gameday": "2026-11-22", "gametime": "13:00"},
    {"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-26", "gametime": "12:30"},  # Thanksgiving
    {"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-25", "gametime": "20:00"},  # a Wednesday game
    {"season": "2026", "game_type": "PRE", "week": "1", "gameday": "2026-08-10", "gametime": "19:00"},
    {"season": "2026", "game_type": "REG", "week": "1", "gameday": "2026-09-09", "gametime": "20:20"},  # opener, still on summer time
]


def test_the_first_kickoff_sets_the_post_and_write_times():
    normal = plan(2026, 11, GAMES)
    assert normal.kickoff == utc(2026, 11, 20, 1, 15) and normal.known
    assert normal.post_at == utc(2026, 11, 20, 0, 15)  # an hour before Thursday night's game
    assert normal.write_at == utc(2026, 11, 19, 5, 15)  # early Thursday, after Wednesday's waivers, as before

    early = plan(2026, 12, GAMES)
    assert early.kickoff == utc(2026, 11, 26, 1, 0)  # the Wednesday game, not Thanksgiving
    assert early.post_at == utc(2026, 11, 26, 0, 0) and early.write_at == utc(2026, 11, 25, 5, 0)

    assert plan(2026, 1, GAMES).kickoff == utc(2026, 9, 10, 0, 20)  # 8:20pm EDT is four hours behind


def test_writing_never_starts_before_the_week_does():
    tuesday_game = [{"season": "2026", "game_type": "REG", "week": "12", "gameday": "2026-11-24", "gametime": "20:00"}]
    p = plan(2026, 12, tuesday_game)
    assert p.write_at == p.week_start == utc(2026, 11, 24, 12, 0)  # after Monday night and the recap


def test_without_the_schedule_the_old_thursday_timing_is_used():
    p = plan(2026, 12, [])
    assert not p.known and p.post_at == utc(2026, 11, 26, 16, 0)


def test_the_week_follows_the_tuesday_to_tuesday_calendar():
    assert game_week(2026, utc(2026, 11, 24, 11, 0)) == 11  # Monday night's week until Tuesday 12:00
    assert game_week(2026, utc(2026, 11, 24, 13, 0)) == 12
    assert game_week(2026, utc(2026, 7, 1)) is None and game_week(2026, utc(2027, 2, 1)) is None


def test_when_to_write_and_post():
    p = plan(2026, 12, GAMES)  # write from Wed 05:00, post at Thu 00:00 UTC
    both = {"A": "missing", "B": "missing"}
    assert not decide(p, utc(2026, 11, 25, 3, 41), both).write  # too early
    d = decide(p, utc(2026, 11, 25, 5, 41), both)
    assert d.write and not d.post  # written now, posted later
    assert not decide(p, utc(2026, 11, 25, 22, 11), {"A": "written", "B": "written"}).post  # 109 minutes early
    assert decide(p, utc(2026, 11, 25, 23, 11), {"A": "written", "B": "written"}).post  # waits the last 49 minutes, then posts
    late = decide(p, utc(2026, 11, 26, 3, 11), {"A": "written", "B": "posted"})
    assert late.post and not late.write  # a late check still posts what's waiting
    retry = decide(p, utc(2026, 11, 25, 23, 11), {"A": "posted", "B": "missing"})
    assert retry.write and retry.post  # a write that failed earlier is retried and posted straight after
    done = decide(p, utc(2026, 11, 26, 3, 11), {"A": "posted", "B": "posted"})
    assert not done.write and not done.post and "already posted" in done.reason
    gave_up = decide(p, p.kickoff + timedelta(hours=13), {"A": "missing"})
    assert not gave_up.write and not gave_up.post
    assert not decide(p, p.week_end, {"A": "written"}).post  # the week is over: too late for a preview
    assert not decide(p, utc(2026, 11, 25, 12), {}).write  # no league posts previews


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
    store.save({"league": "Over", "season": 2026, "report": "wrapped", "label": "season-wrapped", "message": "gg"})  # its season is done
    p, d = check(cfg, store, now=utc(2026, 11, 25, 23, 11), games=GAMES)
    assert p.week == 12 and d.write and d.post
    assert "writing for Missing" in d.reason and "posting for Written, Missing" in d.reason


def test_the_recap_is_written_once_the_games_are_over_and_posted_at_16_utc():
    from fantasybot.kickoff import decide_recap, recap_plan

    p13 = plan(2026, 13, [])  # week 13 opens Thursday Dec 3 (fallback 17:00 UTC)
    r = recap_plan(p13, utc(2026, 12, 1, 16, 38), [])
    assert r.week == 12 and r.write_at == utc(2026, 12, 1, 6, 0) and r.post_at == utc(2026, 12, 1, 16, 0)
    assert r.until == utc(2026, 12, 3, 17, 0)
    # Tuesday 06:41, before the noon week boundary: the week being played is still 12, and its games are over
    early = recap_plan(plan(2026, 12, GAMES), utc(2026, 12, 1, 6, 41), [])
    assert early.week == 12 and early.until == r.until
    assert recap_plan(plan(2026, 12, GAMES), utc(2026, 11, 30, 23), []).week == 11  # Monday night: week 12 isn't over
    missing = {"A": "missing", "B": "missing"}
    first = decide_recap(r, utc(2026, 12, 1, 6, 41), missing)
    assert first.write and not first.post  # written right away, posted at 16:00
    assert not decide_recap(r, utc(2026, 12, 1, 5, 41), missing).write  # Monday night's game may still be on
    assert decide_recap(r, utc(2026, 12, 1, 15, 41), {"A": "written"}).post  # waits the last 19 minutes, then posts
    assert not decide_recap(r, utc(2026, 12, 1, 14, 41), {"A": "written"}).post
    # 2026-12-01: GitHub dropped every run until 16:38; that one check writes and posts
    late = decide_recap(r, utc(2026, 12, 1, 16, 38), missing)
    assert late.write and late.post and "writing for A, B" in late.reason
    one_left = decide_recap(r, utc(2026, 12, 2, 3, 41), {"A": "posted", "B": "missing"})
    assert one_left.write and one_left.post  # only B is written (the write is --if-missing) and posted
    done = decide_recap(r, utc(2026, 12, 1, 18, 41), {"A": "posted", "B": "posted"})
    assert not done.write and not done.post and "already posted" in done.reason


def test_the_recap_stops_at_the_next_kickoff():
    from fantasybot.kickoff import decide_recap, recap_plan

    r = recap_plan(plan(2026, 13, []), utc(2026, 12, 1, 16), [])
    late = decide_recap(r, r.until, {"A": "missing", "B": "written"})
    assert not late.write and not late.post and "gave up" in late.reason
    assert recap_plan(plan(2026, 1, GAMES), utc(2026, 9, 8), GAMES) is None  # nothing to recap before week 1
    assert not decide_recap(r, utc(2026, 12, 1, 16), {}).write


def test_which_leagues_still_need_last_weeks_recap(tmp_path):
    from types import SimpleNamespace

    from fantasybot.history import HistoryStore
    from fantasybot.kickoff import check, check_recap

    lg = lambda name, sport="nfl", reports=("recap", "preview"): SimpleNamespace(name=name, sport=sport, reports=list(reports))
    cfg = SimpleNamespace(leagues=[lg("Written"), lg("Posted"), lg("Missing"), lg("Over"), lg("Hoops", "nba"), lg("Previews only", reports=("preview",))])
    store = HistoryStore(tmp_path)
    base = {"season": 2026, "report": "recap", "week": 12, "label": "week12-recap"}
    store.save({**base, "league": "Written", "message": "hi"})
    store.save({**base, "league": "Posted", "message": "hi", "posted_at": "2026-12-01T16:00:00+00:00"})
    store.save({"league": "Over", "season": 2026, "report": "wrapped", "label": "season-wrapped", "message": "gg"})
    now = utc(2026, 12, 1, 16, 38)
    p, _ = check(cfg, store, now=now, games=[])
    r, d = check_recap(cfg, store, p, [], now=now)
    assert r.week == 12 and d.write and d.post
    assert "writing for Missing" in d.reason and "posting for Written, Missing" in d.reason
    assert check_recap(cfg, store, None, [], now=now)[0] is None  # out of season
