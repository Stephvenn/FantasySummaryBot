"""Ties, in-progress weeks and median wins show up honestly in the weekly facts and Wrapped."""

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
import season_data as sd  # noqa: E402

from fantasybot.analysis.insights import schedule_luck  # noqa: E402
from fantasybot.analysis.stories import recap_hooks  # noqa: E402
from fantasybot.analysis.weekly import game_summaries  # noqa: E402
from fantasybot.models import Matchup, Side, Team  # noqa: E402
from fantasybot.wrapped import wrapped_facts  # noqa: E402

TEAMS = {str(i): Team(str(i), f"Team {i}", f"o{i}") for i in range(1, 5)}
SCORES = {1: {"1": 100, "2": 100, "3": 90, "4": 80}, 2: {"1": 120, "2": 95, "3": 111, "4": 80}, 3: {"1": 70, "2": 99, "3": 100, "4": 140}}
PAIRS = {1: [("1", "2"), ("3", "4")], 2: [("1", "3"), ("2", "4")], 3: [("1", "4"), ("2", "3")]}
SCHEDULE = [Matchup(w, Side(a, SCORES[w][a]), Side(b, SCORES[w][b])) for w in PAIRS for a, b in PAIRS[w]]


def test_a_tied_game_is_called_a_tie_not_a_loss_by_zero():
    games = game_summaries([m for m in SCHEDULE if m.week == 1], TEAMS)
    facts = {"games": games, "standings": [{"team": "Team 1", "rank": 1, "record": "0-0-1", "playoff_pct_change": 12.0, "playoff_pct": 60}]}
    evidence = recap_hooks(facts)[0]["evidence"]
    assert "tied Team 2" in evidence and "lost by 0.0" not in evidence


def test_the_luck_table_keeps_ties_in_the_record():
    row = next(r for r in schedule_luck(TEAMS, SCHEDULE, 3, 5)["teams"] if r["team"] == "Team 1")
    assert row["record"] == "1-1-1"


def _season(**info_changes):
    p = sd.provider()
    info = replace(p.info(), **info_changes)
    return SimpleNamespace(**{**vars(p), "info": lambda: info}), p


def test_wrapped_leaves_out_a_week_still_being_played():
    by_week = sd.games()
    by_week[4] = [Matchup(4, sd.side("1", 4, 12.0), sd.side("2", 4, 3.5), final=False)]
    p, base = _season(current_week=4, reg_season_weeks=6, final_week=8)
    p.matchups = lambda w: by_week.get(w, [])
    p.schedule = lambda: [m for w in by_week.values() for m in w]
    f = wrapped_facts(p)
    assert f["league"]["weeks_played"] == 3
    assert "12.00" not in f["season_highlights"]["lowest_score"]


def test_wrapped_explains_why_head_to_head_records_differ_in_a_median_league():
    assert "records_note" not in wrapped_facts(sd.provider())
    p, _ = _season(median_wins=True)
    assert "median" in wrapped_facts(p)["records_note"]


def test_the_power_move_compares_like_with_like(tmp_path, monkeypatch):
    """Last week's power rank uses the same roster blend as this week's, so a team nobody touched doesn't 'move'."""
    from fantasybot import report
    from fantasybot.providers.sleeper import SleeperProvider
    from tests.conftest import fake_routes

    ratio = {"1": 0.8, "2": 1.6, "3": 0.8, "4": 0.8}
    monkeypatch.setattr(report, "_roster_strength",
                        lambda prov, info, now_week, pending=None: {"ratio": {t: {w: r for w in range(now_week, 6)} for t, r in ratio.items()}})

    def standings(week):
        routes = fake_routes()
        routes["/state/nfl"] = {"week": week}
        routes["/league/111"]["settings"]["leg"] = week
        p = SleeperProvider("111", cache_dir=tmp_path / str(week), get=lambda path: routes[path])
        return {r["team"]: r for r in report.build_facts(p, "recap", week)["standings"]}

    w2, w3 = standings(2), standings(3)
    for team, row in w3.items():
        move = w2[team]["power_rank"] - row["power_rank"]
        want = "no change in power rank" if move == 0 else f"{'up' if move > 0 else 'down'} {abs(move)} in power rank"
        assert row["power_move"] == want, team
