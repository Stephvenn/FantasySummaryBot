"""The game-day post's facts end to end: a fake 8-team league one week into its playoffs, on the week's last game day."""

from datetime import date
from types import SimpleNamespace

import pytest

from fantasybot.config import LeagueConfig
from fantasybot.gameday_report import gameday_facts
from fantasybot.models import LeagueInfo, Matchup, PlayerLine, Side, Team
from fantasybot.writer.tables import render_tables

SUN, MON = date(2026, 9, 20), date(2026, 9, 21)
GAMES = [  # NFL week 2: one Sunday game, one Monday night game
    {"season": "2026", "game_type": "REG", "week": "2", "gameday": SUN.isoformat(), "gametime": "13:00", "home_team": "KC", "away_team": "DEN"},
    {"season": "2026", "game_type": "REG", "week": "2", "gameday": MON.isoformat(), "gametime": "20:15", "home_team": "PHI", "away_team": "DAL"},
]


def p(name, team, points=0.0, projected=10.0):
    return PlayerLine(name, "WR", team, points, projected, None, True)


# Week 1 sets the seeds: t1..t4 make the playoffs in that order, t8 is the worst (L1 in the Toilet Bowl).
WEEK1 = [("t1", 150, "t8", 80), ("t2", 140, "t7", 90), ("t3", 130, "t6", 100), ("t4", 120, "t5", 110)]
WEEK2 = {
    "t1": [p("A1", "KC", 60)], "t4": [p("A4", "KC", 50), p("B4", "PHI", projected=12)],  # 1 vs 4: t4 still has a player left
    "t2": [p("A2", "KC", 70)], "t3": [p("A3", "KC", 70)],                                # 2 vs 3: an exact tie, all played
    "t8": [p("A8", "KC", 50)], "t5": [p("A5", "KC", 50)],                                # L1 vs L4: an exact tie, all played
    "t7": [p("A7", "KC", 40), p("B7", "PHI", projected=10)], "t6": [p("A6", "KC", 45)],  # L2 vs L3: t7 has a player left
}


def league():
    info = LeagueInfo(name="Test", platform="espn", sport="nfl", season=2026, current_week=2, reg_season_weeks=1, playoff_teams=4,
                      starter_slots=2, final_week=2)
    teams = [Team(id=f"t{i}", name=f"Team {i}", owner="") for i in range(1, 9)]
    schedule = [Matchup(1, Side(a, sa), Side(b, sb)) for a, sa, b, sb in WEEK1]
    sides = {t: Side(t, sum(x.points for x in lineup), lineup=lineup) for t, lineup in WEEK2.items()}
    return SimpleNamespace(info=lambda: info, teams=lambda: teams, schedule=lambda: schedule, lineups=lambda week: sides if week == 2 else {})


@pytest.fixture
def facts():
    return gameday_facts(league(), LeagueConfig(name="Test", platform="espn", league_id="1", losers_bracket=True), 2, MON, GAMES)


def game(facts, *teams):
    return next(m for m in facts["matchups"] if {t["team"] for t in m["teams"]} == set(teams))


def test_the_last_game_day_has_every_bracket_game_with_its_seeds(facts):
    assert facts["day"]["name"] == "Monday" and facts["day"]["is_last_game_day"] and facts["day"]["previous_game_day"] == "Sunday"
    rows = [(m["bracket"], sorted(t["seed"] for t in m["teams"])) for m in facts["matchups"]]
    assert sorted(rows) == [("playoffs", ["1", "4"]), ("playoffs", ["2", "3"]), ("toilet bowl", ["L1", "L4"]), ("toilet bowl", ["L2", "L3"])]
    for m in facts["matchups"]:
        assert sum(m["chance_to_win_pct"].values()) == 100 and ("needs" in m) != ("decided" in m)


def test_a_game_still_going_says_what_the_trailing_team_needs(facts):
    m = game(facts, "Team 1", "Team 4")
    assert m["needs"] == {"trailing": "Team 4", "behind_by": 10.0, "leader_projected_left": 0.0, "trailing_projected_left": 12.0,
                          "trailing_needs_from_players_left": 10.0}
    four = next(t for t in m["teams"] if t["team"] == "Team 4")
    assert four["points_so_far"] == 50 and four["starters_left"] == 1 and four["playing_today"] == ["B4"]


def test_an_exact_tie_goes_the_way_the_bracket_sends_it(facts):
    """The better seed wins a playoff tie; in the Toilet Bowl the worse seed moves on toward last place, so it loses."""
    assert game(facts, "Team 2", "Team 3")["decided"] == {"winner": "Team 2", "loser": "Team 3"}
    assert game(facts, "Team 8", "Team 5")["decided"] == {"winner": "Team 5", "loser": "Team 8"}


def test_a_decided_game_gives_the_loser_no_chance_and_no_title_odds(facts):
    assert game(facts, "Team 2", "Team 3")["chance_to_win_pct"] == {"Team 2": 100, "Team 3": 0}
    assert game(facts, "Team 8", "Team 5")["chance_to_win_pct"] == {"Team 8": 0, "Team 5": 100}
    assert "Team 3" not in {r["team"] for r in facts["bracket"]["title_odds_pct"]}
    assert "Team 5" not in {r["team"] for r in facts["losers_bracket"]["last_place_odds_pct"]}


def test_a_lead_the_trailing_team_cant_answer_is_certain_even_with_the_leader_still_playing():
    lineups = dict(WEEK2, t1=[p("A1", "KC", 50.2), p("B1", "PHI", projected=1.0)], t4=[p("A4", "KC", 50.0)])
    f = gameday_facts(_league_with(lineups), LeagueConfig(name="Test", platform="espn", league_id="1", losers_bracket=True), 2, MON, GAMES)
    m = game(f, "Team 1", "Team 4")
    assert m["decided"] == {"winner": "Team 1", "loser": "Team 4"} and m["chance_to_win_pct"] == {"Team 1": 100, "Team 4": 0}
    assert "Team 4" not in {r["team"] for r in f["bracket"]["title_odds_pct"]}


def _league_with(lineups):
    lg = league()
    sides = {t: Side(t, sum(x.points for x in lineup), lineup=lineup) for t, lineup in lineups.items()}
    lg.lineups = lambda week: sides if week == 2 else {}
    return lg


def test_the_where_it_stands_table_marks_the_decided_games(facts):
    out = render_tables("# Monday Check-In", facts)
    block = out.split("## 📍 Where It Stands")[1]
    assert "Playoffs · Round 1" in block and "Toilet Bowl · Round 1" in block
    assert "Team 8" in block and next(line for line in block.splitlines() if line.startswith("Team 8")).endswith("lost")
    assert max(len(line) for line in block.split("```")[1].splitlines()) <= 38


def test_the_recap_says_who_a_tied_bracket_game_sent_on():
    from fantasybot import postseason

    lg = league()
    brs = postseason.brackets(lg, lg.info(), lg.teams(), lg.schedule(), True, 2)
    labels = {tuple(sorted(label["seeds"])): label for _, label in postseason.week_games(brs, 2, lg.lineups(2), {t.id: t.name for t in lg.teams()})}
    assert labels[("Team 2", "Team 3")]["tie_goes_to"] == "Team 2 moves on (the better seed)"
    assert labels[("Team 5", "Team 8")]["tie_goes_to"] == "Team 8 moves on (the worse seed)"
    assert "tie_goes_to" not in labels[("Team 1", "Team 4")]
