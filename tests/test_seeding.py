"""Standings, playoff odds, clinching and the bracket follow each platform's divisions and tiebreakers."""

import itertools
import random
from types import SimpleNamespace as NS

import pytest

from fantasybot.analysis.playoffs import clinch_scenarios, clinch_status, playoff_odds
from fantasybot.analysis.standings import standings_order
from fantasybot.models import LeagueInfo, Matchup, Seeding, Side, Team
from fantasybot.providers.espn import EspnProvider
from fantasybot.providers.sleeper import SleeperProvider
from fantasybot.season import as_of

from conftest import fake_routes


def game(week, home, away, hs=0.0, aws=0.0):
    played = bool(hs or aws)
    return Matchup(week, Side(home, hs), Side(away, aws), final=played)


def league(n_weeks, spots, seeding=Seeding(), **kw):
    return LeagueInfo("L", "espn", "nfl", 2026, 1, n_weeks, spots, seeding=seeding, **kw)


def table(ids, schedule, through):
    return as_of([Team(t, f"Team {t}", "") for t in ids], schedule, through)


def order(ids, schedule, through, seeding):
    return [t.id for t in standings_order(table(ids, schedule, through), schedule, through, seeding)]


# A beat B, B beat C, C beat A, and D lost all three: A, B and C are 2-1. Points: C 300, B 290, A 280.
TRIANGLE = [game(1, "A", "B", 100, 90), game(1, "C", "D", 100, 50),
            game(2, "B", "C", 100, 90), game(2, "A", "D", 80, 70),
            game(3, "C", "A", 110, 100), game(3, "B", "D", 100, 60)]


def test_points_for_breaks_a_tied_record():
    assert order("ABCD", TRIANGLE, 3, Seeding(("points_for",))) == ["C", "B", "A", "D"]


def test_head_to_head_breaks_a_two_way_tie_before_points():
    # B and C are 1-1; B beat C, but C has more points.
    two_way = [game(1, "A", "B", 100, 90), game(1, "C", "D", 120, 50), game(2, "B", "C", 100, 99), game(2, "A", "D", 80, 70)]
    assert order("ABCD", two_way, 2, Seeding(("points_for",))) == ["A", "C", "B", "D"]
    assert order("ABCD", two_way, 2, Seeding(("head_to_head", "points_for"))) == ["A", "B", "C", "D"]


def test_head_to_head_between_three_teams_counts_only_when_they_all_played_each_other_equally():
    assert order("ABCD", TRIANGLE, 3, Seeding(("head_to_head", "points_for"))) == ["C", "B", "A", "D"]
    # A, B, C and D have two wins each, but A played B twice (and won both): head-to-head is skipped, so points decide.
    lopsided = [game(1, "A", "B", 100, 90), game(2, "A", "B", 100, 90), game(3, "B", "C", 120, 110), game(4, "C", "A", 150, 100),
                game(5, "D", "A", 110, 100), game(5, "B", "E", 120, 50), game(6, "C", "E", 150, 50), game(7, "D", "C", 160, 150)]
    assert order("ABCDE", lopsided, 7, Seeding(("head_to_head", "points_for"))) == ["C", "B", "A", "D", "E"]


def test_points_against_settles_what_points_for_leaves_tied():
    even = [game(1, "A", "C", 100, 90), game(1, "B", "D", 100, 95)]
    assert order("ABCD", even, 1, Seeding(("points_for",)))[:2] == ["A", "B"]
    assert order("ABCD", even, 1, Seeding(("points_for", "points_against")))[:2] == ["B", "A"]


DIVISIONS = Seeding(("points_for",), {"A": "East", "B": "East", "C": "West", "D": "West"})
# East: A 3-0, B 2-1. West: C 1-2, D 0-3. The West's winner C is seeded second, ahead of B's better record.
EAST_STRONG = [game(1, "A", "B", 100, 90), game(1, "C", "D", 100, 50),
               game(2, "A", "C", 100, 90), game(2, "B", "D", 100, 60),
               game(3, "A", "D", 100, 60), game(3, "B", "C", 100, 60)]


def test_division_winners_are_seeded_first():
    assert order("ABCD", EAST_STRONG, 3, Seeding()) == ["A", "B", "C", "D"]
    assert order("ABCD", EAST_STRONG, 3, DIVISIONS) == ["A", "C", "B", "D"]


def test_the_bracket_seeds_the_division_winners_first():
    from fantasybot.postseason import final_standings

    info = league(3, 2, DIVISIONS)
    raw = [Team(t, f"Team {t}", "") for t in "ABCD"]
    assert [t.id for t in final_standings(info, raw, EAST_STRONG)] == ["A", "C", "B", "D"]
    assert clinch_status(info, table("ABCD", EAST_STRONG, 3), EAST_STRONG, 3) == {
        "A": "clinched_top_seed", "C": "clinched", "B": "eliminated", "D": "eliminated"}


def test_a_weak_division_still_sends_its_winner_to_the_playoffs():
    schedule = EAST_STRONG + [game(4, "A", "B"), game(4, "C", "D")]
    info = league(4, 2, DIVISIONS)
    odds = {r["team"]: r["playoff_pct"] for r in playoff_odds(info, table("ABCD", schedule, 3), schedule, 3, sims=2000)}
    assert odds["Team A"] + odds["Team B"] == pytest.approx(100, abs=0.2) and odds["Team C"] + odds["Team D"] == pytest.approx(100, abs=0.2)
    plain = {r["team"]: r["playoff_pct"] for r in playoff_odds(league(4, 2), table("ABCD", schedule, 3), schedule, 3, sims=2000)}
    assert plain["Team A"] == 100.0 and plain["Team C"] + plain["Team D"] < 50


def test_a_team_ahead_on_record_has_not_clinched_while_a_division_leader_below_can_take_its_spot():
    ids = "ABCDEF"
    seeding = Seeding(("points_for",), {t: "East" if t in "ABC" else "West" for t in ids})
    done = [game(1, "A", "D", 100, 90), game(1, "B", "E", 100, 90), game(1, "C", "F", 100, 90),
            game(2, "A", "E", 100, 90), game(2, "B", "F", 100, 90), game(2, "C", "D", 100, 90),
            game(3, "A", "F", 100, 90), game(3, "B", "C", 100, 90), game(3, "D", "E", 100, 90),
            game(4, "A", "E", 100, 90), game(4, "B", "D", 100, 90), game(4, "C", "F", 100, 90)]
    schedule = done + [game(5, "A", "B"), game(5, "C", "D"), game(5, "E", "F")]
    teams = table(ids, schedule, 4)
    # Three spots. C is 3-1 behind A and B (4-0); no West team can reach 3 wins. Without divisions C is in;
    # with them the West's winner takes a spot, leaving one wildcard for C to fight A or B for.
    assert clinch_status(league(5, 3), teams, schedule, 4)["C"] == "clinched"
    assert clinch_status(league(5, 3, seeding), teams, schedule, 4)["C"] == ""


@pytest.mark.parametrize("seed", range(12))
def test_clinched_and_eliminated_hold_in_every_finish(seed):
    rng = random.Random(seed)
    ids = [str(i) for i in range(6)]
    divided = seed % 2 == 1
    seeding = Seeding(("points_for",), {t: "N" if int(t) < 3 else "S" for t in ids} if divided else {})
    weeks, through, spots = 5, 3, rng.choice([2, 3, 4])
    schedule = []
    for w in range(1, weeks + 1):
        pairs = ids[:]
        rng.shuffle(pairs)
        for a, b in zip(pairs[::2], pairs[1::2]):
            schedule.append(game(w, a, b, rng.choice([90, 110]), rng.choice([80, 100])) if w <= through else game(w, a, b))
    info = league(weeks, spots, seeding)
    status = clinch_status(info, table(ids, schedule, through), schedule, through)
    future = [m for m in schedule if m.week > through]
    for outcome in itertools.product([True, False], repeat=len(future)):
        played = [m for m in schedule if m.week <= through] + [
            game(m.week, m.home.team_id, m.away.team_id, 101 if home else 99, 99 if home else 101) for m, home in zip(future, outcome)]
        for favored in ids:
            # Whoever the tiebreakers favour, a clinched team is in and an eliminated team is out.
            final = [Team(t.id, t.name, "", t.wins, t.losses, t.ties, 1000 if t.id == favored else 0)
                     for t in as_of([Team(t, t, "") for t in ids], played, weeks)]
            for loser in (favored, None):
                seeds = [t.id for t in standings_order(
                    [Team(t.id, t.name, "", t.wins, t.losses, t.ties, -1000 if t.id == loser else t.points_for) for t in final],
                    played, weeks, seeding)][:spots]
                for t, s in status.items():
                    assert not (s.startswith("clinched") and t not in seeds), (status, seeds)
                    assert not (s == "eliminated" and t in seeds), (status, seeds)


def scenario_league():
    # Four teams, two spots, one week left: A 2-0, B 1-1, C 1-1, D 0-2. Week 3: A vs B, C vs D.
    done = [game(1, "A", "B", 100, 90), game(1, "C", "D", 100, 90), game(2, "A", "C", 100, 90), game(2, "B", "D", 100, 90)]
    return done + [game(3, "A", "B"), game(3, "C", "D")]


def test_clinch_scenarios_name_the_results_that_settle_each_spot():
    schedule = scenario_league()
    teams = table("ABCD", schedule, 2)
    out = clinch_scenarios(league(3, 2), teams, schedule, 2)
    assert "exact" in out["note"].lower()
    assert out["scenarios"] == [
        "Team A clinches a playoff spot with a win, or with a Team D win over Team C.",
        "Team B clinches a playoff spot with a win and a Team D win over Team C.",
        "Team B is eliminated with a loss and a Team C win over Team D.",
        "Team C clinches a playoff spot with a win and a Team A win over Team B.",
        "Team C is eliminated with a loss and a Team B win over Team A.",
        "Team D is eliminated with a loss, or with a Team B win over Team A.",
    ]


def test_clinch_scenarios_wait_for_the_last_two_weeks_and_skip_median_leagues():
    schedule = scenario_league() + [game(4, "A", "C"), game(4, "B", "D"), game(5, "A", "D"), game(5, "B", "C")]
    teams = table("ABCD", schedule, 2)
    assert clinch_scenarios(league(5, 2), teams, schedule, 2) is None
    assert clinch_scenarios(league(4, 2), teams, schedule, 2) is not None
    assert clinch_scenarios(league(4, 2, median_wins=True), teams, schedule, 2) is None


def test_clinch_scenarios_reach_the_writer(sleeper, monkeypatch):
    from fantasybot import report
    from fantasybot.config import Config
    from pathlib import Path

    monkeypatch.setattr(report, "clinch_scenarios", lambda *a: {"note": "n", "scenarios": ["Team 1 clinches a playoff spot with a win."]})
    facts = report.build_facts(sleeper, "preview", week=4)
    assert facts["clinch_scenarios"]["scenarios"]
    cfg = Config(leagues=[], prompt_dir=str(Path(__file__).parents[1] / "prompts"))
    lg = NS(prompts={}, sport="nfl")
    assert "clinch_scenarios" in cfg.prompt_for(lg, "preview", False, facts)
    assert "clinch_scenarios" not in cfg.prompt_for(lg, "preview", False, {"standings": []})


def test_sleeper_reads_its_divisions(tmp_path, capsys):
    routes = fake_routes()
    routes["/league/111"]["settings"] |= {"divisions": 2, "playoff_seed_type": 0}
    for r in routes["/league/111/rosters"]:
        r["settings"]["division"] = 1 if r["roster_id"] <= 2 else 2
    seeding = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path]).info().seeding
    assert seeding.tiebreaks == ("points_for", "points_against")
    assert seeding.divisions == {"1": "1", "2": "1", "3": "2", "4": "2"}
    assert capsys.readouterr().out == ""


def test_sleeper_without_divisions_seeds_the_whole_league(sleeper):
    assert sleeper.info().seeding == Seeding(("points_for", "points_against"))


def test_sleeper_warns_about_a_seeding_setting_it_cannot_model(tmp_path, capsys):
    routes = fake_routes()
    routes["/league/111"]["settings"]["playoff_seed_type"] = 1
    SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path]).info()
    assert "playoff_seed_type 1 isn't modelled" in capsys.readouterr().out


def espn_info(tmp_path, rule, division_ids):
    teams = [NS(team_id=i, team_name=f"T{i}", owners=[], wins=0, losses=0, ties=0, points_for=0, points_against=0, division_id=d)
             for i, d in enumerate(division_ids, 1)]
    lg = NS(year=2026, current_week=2, currentMatchupPeriod=2, scoringPeriodId=2, finalScoringPeriod=17, teams=teams,
            settings=NS(name="E", scoring_type="H2H_POINTS", reg_season_count=14, playoff_team_count=4, faab=False,
                        matchup_periods={}, playoff_seed_tie_rule=rule),
            espn_request=NS(league_get=lambda params, **kw: {"schedule": []}))
    return EspnProvider("1", sport="nfl", season=2026, league=lg, cache_dir=tmp_path).info()


def test_espn_reads_its_seeding_tiebreaker_and_divisions(tmp_path):
    info = espn_info(tmp_path, "H2H_RECORD", [0, 0, 1, 1])
    assert info.seeding.tiebreaks[:2] == ("head_to_head", "points_for")
    assert info.seeding.divisions == {"1": "0", "2": "0", "3": "1", "4": "1"}
    one_division = espn_info(tmp_path / "b", "TOTAL_POINTS_SCORED", [0, 0, 0, 0])
    assert one_division.seeding.tiebreaks[0] == "points_for" and not one_division.seeding.divisions


def test_espn_warns_about_a_tiebreaker_it_cannot_model(tmp_path, capsys):
    assert espn_info(tmp_path, "INTRA_DIVISION_RECORD", [0, 1]).seeding == Seeding()
    assert "INTRA_DIVISION_RECORD" in capsys.readouterr().out
