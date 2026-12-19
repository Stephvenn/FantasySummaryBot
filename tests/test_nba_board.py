"""The basketball draft board: its length comes from the league's roster, and no team is 'yours' unless config names one."""

import types

import pytest

from fantasybot import nba
from fantasybot.config import Config, LeagueConfig

TEAMS = [types.SimpleNamespace(team_id=i, team_name=n) for i, n in [(1, "Alpha"), (2, "Beta"), (3, "Gamma"), (4, "Delta")]]
ROUNDS = 15


@pytest.fixture
def board(monkeypatch):
    seq = nba.order([1, 2, 3, 4], ROUNDS)
    picks = [{"overallPickNumber": i + 1, "roundId": i // 4 + 1, "teamId": t, "playerId": 1000 + i} for i, t in enumerate(seq[:52])]
    settings = {"draftDetail": {"picks": picks},
                "settings": {"draftSettings": {"pickOrder": [1, 2, 3, 4]}, "rosterSettings": {"lineupSlotCounts": {"0": 1, "12": 14, "13": 2}}}}
    league = types.SimpleNamespace(teams=TEAMS, espn_request=types.SimpleNamespace(league_get=lambda params=None, headers=None: settings))
    monkeypatch.setattr(nba, "make_provider", lambda lg: types.SimpleNamespace(league=league))
    monkeypatch.setattr(nba, "_fetch_players", lambda *a, **k: [])
    monkeypatch.setattr(nba, "_leagues", {})

    def run(my_team):
        lg = LeagueConfig(name="Hoops", platform="espn", league_id="1", sport="nba", my_team=my_team)
        return nba.nba_board(Config(leagues=[lg]), "Hoops"), seq

    return run


def test_the_draft_runs_as_many_rounds_as_the_roster_has_spots(board):
    b, seq = board("Beta")
    assert len(b["order"]) == 4 * ROUNDS and b["on_the_clock"] == {1: "Alpha", 2: "Beta", 3: "Gamma", 4: "Delta"}[seq[52]]


def test_no_my_team_means_no_team_is_yours(board):
    b, _ = board(None)
    assert b["team"] is None and b["my_picks"] == []
