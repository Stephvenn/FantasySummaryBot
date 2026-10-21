"""Roster strength: injuries, byes and roster changes feed power rankings and playoff odds."""

from fantasybot.analysis.playoffs import playoff_odds
from fantasybot.analysis.power import power_rankings
from fantasybot.analysis.strength import index_projections, lineup_total, play_chance, week_expectation
from fantasybot.models import LeagueInfo, Matchup, PlayerLine, Side, Team

ENTRIES = [
    {"name": "Star QB", "pos": "QB", "ppg": 30.0, "status": "ACT", "games_left": 10, "team": "KC"},
    {"name": "Backup QB", "pos": "QB", "ppg": 12.0, "status": "ACT", "games_left": 10, "team": "KC"},
    {"name": "Good RB", "pos": "RB", "ppg": 16.0, "status": "ACT", "games_left": 10, "team": "SF"},
    {"name": "Hurt RB", "pos": "RB", "ppg": 18.0, "status": "RES", "games_left": 2, "team": "SF"},
]


def ctx(playing=lambda w: set()):
    idx, backup = index_projections(ENTRIES)
    return {"idx": idx, "backup": backup, "slots": ["QB", "RB"], "playing": playing, "last_week": 17}


def side(*players):
    return Side(team_id="1", lineup=[PlayerLine(name=n, position=pos, pro_team=team, injury_status=inj, bye=bye)
                                     for n, pos, team, inj, bye in players])


def test_play_chance_fades_for_short_term_injuries():
    assert play_chance("Out", 0) == 0 and play_chance("Out", 1) == 0.5 and play_chance(None, 0) == 1
    assert play_chance("Questionable", 0) == 0.8


def test_lineup_total_fills_tight_slots_first():
    assert lineup_total([("RB", 10), ("WR", 12), ("WR", 3)], ["FLEX", "RB", "WR"]) == 10 + 12 + 3


def test_injury_bye_and_long_term_out_lower_the_expectation():
    healthy = side(("Star QB", "QB", "KC", None, False), ("Good RB", "RB", "SF", None, False))
    assert week_expectation(healthy, 7, 7, ctx()) == 30 + 16
    out = side(("Star QB", "QB", "KC", "Out", False), ("Backup QB", "QB", "KC", None, False), ("Good RB", "RB", "SF", None, False))
    assert week_expectation(out, 7, 7, ctx()) == 12 + 16  # the backup steps in
    assert week_expectation(out, 8, 7, ctx()) == 15 + 16  # a week later he's at 50%: 15 expected points, ahead of the 12-point backup
    assert week_expectation(out, 9, 7, ctx()) == 22.5 + 16  # and 75% two weeks out
    assert week_expectation(healthy, 7, 7, ctx()) > week_expectation(side(("Star QB", "QB", "KC", None, True), ("Good RB", "RB", "SF", None, False)), 7, 7, ctx())
    long_out = side(("Hurt RB", "RB", "SF", None, False))
    assert week_expectation(long_out, 7, 7, ctx()) < 18 * 0.5  # on IR: only the few games the model expects him back
    # A team on bye in a later week has nobody playing that week.
    assert week_expectation(healthy, 9, 7, ctx(playing=lambda w: {"SF"})) == 16


def _league():
    info = LeagueInfo(name="L", platform="sleeper", sport="nfl", season=2026, current_week=3, reg_season_weeks=6, playoff_teams=2, scoring="points")
    teams = [Team(str(i), f"T{i}", f"o{i}", wins=1, losses=1, points_for=200.0) for i in range(1, 5)]
    sched = []
    for wk in (1, 2):
        for a, b in (("1", "2"), ("3", "4")):
            sched.append(Matchup(week=wk, home=Side(team_id=a, score=100.0), away=Side(team_id=b, score=100.0)))
    for wk in range(3, 7):
        for a, b in (("1", "2"), ("3", "4")):
            sched.append(Matchup(week=wk, home=Side(team_id=a), away=Side(team_id=b)))
    return info, teams, sched


def test_roster_strength_moves_playoff_odds():
    info, teams, sched = _league()
    base = {r["team"]: r["playoff_pct"] for r in playoff_odds(info, teams, sched, 2)}
    ratio = {"1": 1.3, "2": 0.7, "3": 1.0, "4": 1.0}
    boosted = {r["team"]: r["playoff_pct"] for r in playoff_odds(info, teams, sched, 2, roster={t: {w: r for w in range(3, 7)} for t, r in ratio.items()})}
    assert boosted["T1"] > base["T1"] and boosted["T2"] < base["T2"]
    assert abs(base["T3"] - boosted["T3"]) < 15  # untouched teams barely move


def test_power_rankings_reflect_the_roster():
    info, teams, sched = _league()
    with_roster = power_rankings(teams, sched, 2, {"1": 0.7, "2": 1.3, "3": 1.0, "4": 1.0})
    assert {r["team"]: r for r in with_roster}["T2"]["power"] > {r["team"]: r for r in with_roster}["T1"]["power"]
    assert {r["team"]: r for r in with_roster}["T2"]["roster_strength_pct"] == 130


def test_bye_uses_the_nfl_schedule_when_the_platform_has_no_flag():
    healthy = side(("Star QB", "QB", "KC", None, False), ("Good RB", "RB", "SF", None, False))  # bye flag never set, as on Sleeper
    assert week_expectation(healthy, 7, 7, ctx(playing=lambda w: {"SF"})) == 16  # KC is on bye this week
