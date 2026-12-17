"""Playoff game-day posts: where each matchup stands at a game day's first kickoff, and when the post is written and posted."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fantasybot.analysis import gameday as gd
from fantasybot.history import HistoryStore, label_for
from fantasybot.kickoff import check, day_plans, decide_day
from fantasybot.models import PlayerLine, Side
from fantasybot.writer.tables import render_tables


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


SAT, SUN, MON = utc(2026, 12, 19, 21, 30), utc(2026, 12, 20, 18), utc(2026, 12, 22, 1, 15)
KICKS = {"KC": SAT, "BUF": SUN, "DAL": SUN, "PHI": MON}


def player(name, team, points=0.0, projected=10.0, injury=None, starter=True):
    return PlayerLine(name, "WR", team, points, projected, injury, starter)


def test_points_already_scored_are_banked_and_the_rest_count_their_projection():
    side = Side("a", lineup=[player("Played", "KC", 22, 12), player("Later", "BUF", projected=14),
                             player("Out", "DAL", projected=9, injury="OUT"), player("Iffy", "PHI", projected=8, injury="DOUBTFUL"),
                             player("Bench", "BUF", projected=30, starter=False)])
    s = gd.stand(side, KICKS, SUN, k=4)
    assert s.banked == 22 and s.expected_left == 14 + 0 + 2 and s.projected_final == 38
    assert [p.name for p in s.left] == ["Later", "Out", "Iffy"]
    assert gd.alarms(side, s, starter_slots=5) == ["Out (WR) is listed out", "Iffy (WR) is listed doubtful", "1 empty starting spot(s)"]


def test_the_chance_to_win_favours_the_higher_projection_and_ends_when_the_trailer_has_no_one_left():
    ahead = gd.stand(Side("a", lineup=[player("A", "KC", 30), player("B", "PHI", projected=10)]), KICKS, MON, k=4)
    behind = gd.stand(Side("b", lineup=[player("C", "KC", 20), player("D", "PHI", projected=10)]), KICKS, MON, k=4)
    assert 0.5 < gd.chance(ahead, behind) < 1 and abs(gd.chance(ahead, behind) + gd.chance(behind, ahead) - 1) < 1e-9
    assert not gd.decided(ahead, behind)
    done = gd.stand(Side("b", lineup=[player("C", "KC", 20), player("D", "BUF", 5)]), KICKS, MON, k=4)
    assert gd.decided(ahead, done) and gd.chance(gd.stand(Side("x", lineup=[player("E", "KC", 9)]), KICKS, MON, 4),
                                                 gd.stand(Side("y", lineup=[player("F", "KC", 8)]), KICKS, MON, 4)) == 1.0


def test_movers_are_the_starters_furthest_from_their_projection_on_the_last_game_day():
    side = Side("a", lineup=[player("Boom", "KC", 31, 12), player("Meh", "KC", 11, 12), player("Bust", "KC", 1.2, 15.04),
                             player("Tomorrow", "BUF", 0, 10)])
    assert [(m["player"], m["vs_projection"]) for m in gd.movers(side, KICKS, SAT, SUN)] == [("Boom", 19), ("Bust", -13.8)]


def test_the_game_to_watch_is_where_close_matchups_have_the_most_at_stake():
    a = Side("a", lineup=[player("Bills WR", "BUF", projected=20), player("Eagles WR", "PHI", projected=20)])
    b = Side("b", lineup=[player("Cowboys WR", "DAL", projected=25)])
    c = Side("c", lineup=[player("Bills TE", "BUF", projected=30)])
    opp = {"BUF": "DAL", "DAL": "BUF", "PHI": "NYG", "NYG": "PHI", "KC": "DEN"}
    names = {"a": "Alpha", "b": "Beta", "c": "Gamma"}
    w = gd.watch_game([(a, b, 0.5), (c, b, 0.99)], KICKS, opp, SUN.date(), names)
    assert w["game"] == "BUF vs DAL" and [s["player"] for s in w["starters"]] == ["Cowboys WR", "Bills WR"]


GAMES = [{"season": "2026", "game_type": "REG", "week": "15", "gameday": d, "gametime": t, "home_team": f"H{i}", "away_team": f"A{i}"}
         for i, (d, t) in enumerate([("2026-12-17", "20:15"), ("2026-12-19", "16:30"), ("2026-12-19", "20:00"), ("2026-12-20", "13:00"),
                      ("2026-12-20", "20:20"), ("2026-12-21", "20:15")])]


def test_each_game_day_after_the_first_is_posted_an_hour_before_kickoff_and_written_after_the_last_day_ends():
    plans = day_plans(2026, 15, GAMES)
    assert [p.day for p in plans] == [date(2026, 12, 19), date(2026, 12, 20), date(2026, 12, 21)]
    sat, sun, mon = plans
    assert sat.post_at == utc(2026, 12, 19, 15) and sat.write_at == utc(2026, 12, 19, 3)  # 10am EST; written 12h before posting
    assert sun.post_at == utc(2026, 12, 20, 15) and sun.write_at == utc(2026, 12, 20, 5)  # four hours after Saturday's 01:00 UTC game
    assert mon.post_at == utc(2026, 12, 21, 15) and mon.write_at == utc(2026, 12, 21, 5, 20)


def test_a_game_day_post_is_written_and_posted_in_its_window_and_never_after_kickoff():
    sat = day_plans(2026, 15, GAMES)[0]
    assert not decide_day(sat, sat.write_at - timedelta(minutes=1), {"L": "missing"}).write
    d = decide_day(sat, sat.post_at - timedelta(hours=2), {"L": "missing", "M": "posted"})
    assert d.write and d.post and d.report == "gameday" and d.day == sat.day
    late = decide_day(sat, sat.kickoff, {"L": "written"})
    assert not late.write and not late.post


def test_only_leagues_in_their_playoffs_get_game_day_posts(tmp_path):
    lg = lambda name, reports=("recap", "preview", "gameday"): SimpleNamespace(name=name, sport="nfl", reports=list(reports))  # noqa: E731
    cfg = SimpleNamespace(leagues=[lg("Playoffs"), lg("Long season"), lg("No game days", ("recap", "preview"))])
    store = HistoryStore(tmp_path)
    for name, reg in [("Playoffs", 14), ("Long season", 15), ("No game days", 14)]:
        store.save({"league": name, "season": 2026, "report": "recap", "week": 14, "label": "week14-recap",
                    "message": "hi", "facts": {"league": {"regular_season_weeks": reg}}})
        store.save({"league": name, "season": 2026, "report": "preview", "week": 15, "label": "week15-preview",
                    "message": "hi", "posted_at": "2026-12-18T00:00:00+00:00"})
    p, d = check(cfg, store, now=utc(2026, 12, 19, 18), games=GAMES)
    assert d.report == "gameday" and d.write and d.post and p.day == date(2026, 12, 19)
    assert "writing for Playoffs" in d.reason and "Long season" not in d.reason


def test_game_day_posts_are_saved_per_day_and_sort_between_the_preview_and_the_recap():
    assert label_for("gameday", 15, date(2026, 12, 19)) == "week15-gameday-sat"
    from fantasybot.history import sort_key
    keys = [sort_key("recap", 15), sort_key("gameday", 15, date(2026, 12, 20)), sort_key("preview", 15),
            sort_key("gameday", 15, date(2026, 12, 19))]
    assert sorted(keys) == [keys[2], keys[3], keys[1], keys[0]]


def test_a_game_day_post_gets_its_matchup_table_but_not_the_standings():
    facts = {"report": "gameday", "matchups": [], "standings": [{"rank": 1, "team": "A", "record": "10-4"}]}
    out = render_tables("# Saturday Check-In\n\nHi.", facts)
    assert "Standings" not in out and "{{" not in out
