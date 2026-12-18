"""What the Season Wrapped facts say for a small hand-built season (see season_data.py)."""

import pytest
from season_data import NAMES, draft, games, provider, transactions

from fantasybot.analysis import season_review as sr
from fantasybot.analysis.positions import best_lineup, can_fill, known_slots
from fantasybot.analysis.weekly import results_by_team
from fantasybot.models import PlayerLine, Team
from fantasybot.report_common import league_facts
from fantasybot.wrapped import wrapped_facts

TEAMS = {i: Team(id=i, name=n, owner="") for i, n in NAMES.items()}
PLAYED = [m for w in games().values() for m in w]
SCHEDULE = PLAYED
APPS = sr.appearances(PLAYED)


def test_season_highlights_name_the_records():
    h = sr.season_highlights(PLAYED, TEAMS)
    assert h["highest_score"] == "Ace 120.00 (week 2)"
    assert h["lowest_score"] == "Dune 50.00 (week 2)"
    assert h["biggest_blowout"] == "Ace over Cobra by 65.00 (week 2)"
    assert h["closest_game"] == "Ace over Bolt by 20.00 (week 1)"


def test_player_awards_pick_the_mvp_and_the_one_man_team():
    a = sr.player_awards(APPS, TEAMS)
    assert a["mvp"] == "QB Ace for Ace: 174.0 points started"
    assert a["one_man_team"].startswith("Dune: QB Dune scored 90%")
    assert a["best_single_game"] == "QB Ace 72.0 for Ace (week 2)"


def test_lineup_management_counts_bench_points_and_games_it_lost():
    rows = {r["team"]: r for r in sr.lineup_management(PLAYED, TEAMS)}
    assert rows["Dune"] == {"team": "Dune", "bench_points_left": 33.5, "games_lost_to_lineup": 1}
    assert rows["Ace"]["bench_points_left"] == 0
    assert sr.lineup_management(PLAYED, TEAMS)[-1]["team"] == "Dune"


def test_luck_compares_wins_with_an_average_schedule():
    rows = {r["team"]: r for r in sr.luck(TEAMS, SCHEDULE, 3)}
    assert rows["Bolt"]["luck"] == 0.3 and rows["Ace"]["luck"] == -0.3
    assert rows["Dune"]["all_play"] == "0-9"
    assert sr.luck(TEAMS, SCHEDULE, 3)[0]["team"] == "Bolt"


def test_schedule_swaps_show_each_teams_best_and_worst_schedule():
    rows = {r["team"]: r for r in sr.schedule_swaps(TEAMS, SCHEDULE, 3)}
    assert rows["Dune"]["actual"] == "0-3" and rows["Dune"]["best"] == "0-3 with Ace's schedule"
    assert rows["Ace"]["actual"] == "2-1" and rows["Ace"]["worst"].startswith("2-1 ")


def test_rivalries_name_the_nemesis_and_repeat_series():
    r = sr.rivalries(results_by_team(SCHEDULE, 3), TEAMS)
    assert r["nemesis"]["Dune"] == "Cobra (2 losses)"
    assert r["nemesis"]["Ace"] == "Bolt (1 loss)"
    assert set(r["season_series"]) == {"Ace vs Bolt: 1-1", "Cobra vs Dune: 2-0"}


def test_a_trade_is_judged_on_points_started_afterwards():
    (t,) = sr.trade_review([(2, transactions()[0])], APPS, TEAMS)
    assert t["won_by"] == "Ace" and t["margin"] == 30.0
    assert {s["team"]: s["points_started_since"] for s in t["sides"]} == {"Ace": 40.0, "Cobra": 10.0}


def test_waivers_grade_pickups_and_drops():
    w = sr.waiver_review([(2, tx) for tx in transactions()[1:]], APPS, TEAMS)
    assert w["best_adds"][0] == {"team": "Bolt", "player": "Pickup", "week": 2, "points_started": 30.0, "faab": 20, "points_per_faab_dollar": 1.5}
    assert w["drops_that_hurt"][0] == {"team": "Dune", "dropped": "Pickup", "week": 2, "points_for_other_teams": 30.0}
    assert w["faab_spent_by_team"] == {"Bolt": 20}


def test_the_draft_in_hindsight_finds_steals_and_busts():
    d = sr.draft_review(draft(), APPS, TEAMS)
    assert d["steals"][0].startswith("QB Ace (R1.02 by Ace): 174.0 pts, #1 of all picks")
    assert d["busts"][0].startswith("Pickup (R1.01 by Dune)")
    assert d["best_draft_class"] == "Ace: 174 started points from its draft picks"
    assert sr.draft_review(None, APPS, TEAMS) == {}


def test_team_cards_put_the_champion_first_with_streaks():
    standings = {"1": 1, "2": 2, "3": 3, "4": 4}
    cards = sr.team_cards(TEAMS, standings, PLAYED, APPS, results_by_team(SCHEDULE, 3), champion="3")
    assert [c["team"] for c in cards] == ["Cobra", "Ace", "Bolt", "Dune"]
    ace = next(c for c in cards if c["team"] == "Ace")
    assert ace["best_week"] == "week 2: 120.0" and ace["worst_week"] == "week 3: 70.0" and ace["longest_win_streak"] == 2
    assert ace["avg_score"] == 96.7


def test_the_wrapped_facts_carry_the_season_review():
    facts = wrapped_facts(provider())
    assert facts["league"]["champion"] == "Ace" and facts["league"]["weeks_played"] == 3
    assert [(s["rank"], s["team"], s["record"]) for s in facts["standings"]][-1] == (4, "Dune", "0-3")
    assert facts["rivalries"]["nemesis"]["Dune"] == "Cobra (2 losses)"
    assert facts["trades"][0]["won_by"] == "Ace"


@pytest.mark.parametrize("slot,position,ok", [("RB", "RB", True), ("FLEX", "TE", True), ("FLEX", "QB", False), ("SUPER_FLEX", "QB", True),
                                              ("REC_FLEX", "RB", False), ("D/ST", "DEF", True), ("DEF", "D/ST", True), ("PK", "K", True)])
def test_which_positions_fill_which_slots(slot, position, ok):
    assert can_fill(slot, position) is ok


def test_known_slots_refuse_a_lineup_with_an_unknown_slot():
    line = lambda slot, starter=True: PlayerLine("P", "RB", starter=starter, slot=slot)  # noqa: E731
    assert known_slots([line("RB"), line("FLEX"), line("", starter=False)]) == ["RB", "FLEX"]
    assert known_slots([line("RB"), line("IR")]) is None
    assert known_slots([line("", starter=False)]) is None


def test_the_best_lineup_fills_the_tightest_slots_first():
    pool = [("QB", "q", 20), ("RB", "r1", 15), ("RB", "r2", 12), ("WR", "w", 10)]
    chosen = best_lineup(pool, ["FLEX", "RB", "QB"], position=lambda x: x[0], points=lambda x: x[2])
    assert {slot: item[1] for slot, item in chosen} == {"QB": "q", "RB": "r1", "FLEX": "r2"}


def test_league_facts_names_the_league_and_adds_extras():
    info = provider().info()
    facts = league_facts(info, teams=4, champion="Ace")
    assert facts == {"name": "Test", "platform": "espn", "sport": "nfl", "season": 2026, "regular_season_weeks": 3, "playoff_teams": 2,
                     "teams": 4, "champion": "Ace"}
