"""ESPN adapter against a hand-built stand-in for an espn_api League object."""

from types import SimpleNamespace as NS

import pytest

from fantasybot.providers.espn import EspnProvider

RAW_SCHEDULE = [
    {"matchupPeriodId": 1, "home": {"teamId": 1, "totalPoints": 101.5}, "away": {"teamId": 2, "totalPoints": 99}, "playoffTierType": "NONE"},
    {"matchupPeriodId": 2, "home": {"teamId": 2, "totalPoints": 0}, "away": {"teamId": 1, "totalPoints": 0}, "playoffTierType": "NONE"},
]


def make_league():
    t1 = NS(team_id=1, team_name="Alpha", owners=[{"firstName": "Ann", "lastName": "Lee"}], wins=1, losses=0, ties=0, points_for=101.5, points_against=99, roster=[NS(playerId=10, position="QB", proTeam="BUF")])
    t2 = NS(team_id=2, team_name="Beta", owners=[], wins=0, losses=1, ties=0, points_for=99, points_against=101.5, roster=[])
    player = lambda name, slot, pts, inj="ACTIVE": NS(name=name, position="RB", proTeam="KC", points=pts, projected_points=10.0, injuryStatus=inj, slot_position=slot)  # noqa: E731
    box = NS(home_team=t1, home_score=101.5, home_projected=95.0, home_lineup=[player("A", "RB", 20), player("B", "BE", 25, "OUT")],
             away_team=t2, away_score=99, away_projected=100.0, away_lineup=[player("C", "RB", 5, "QUESTIONABLE")])
    item = lambda t, pid, frm, to: NS(type=t, playerId=pid, player="x", from_team_id=frm, to_team_id=to)  # noqa: E731
    sun_week1 = 1_789_300_000_000
    txs = [
        NS(team_id=1, type="WAIVER", status="EXECUTED", bid_amount=12, date=sun_week1, items=[item("ADD", 10, 0, 1), item("DROP", 11, 1, 0)]),
        NS(team_id=2, type="TRADE_ACCEPT", status="EXECUTED", bid_amount=0, date=sun_week1, items=[item("TRADE", 12, 2, 1), item("TRADE", 13, 1, 2)]),
        NS(team_id=2, type="FREEAGENT", status="CANCELED", bid_amount=0, date=sun_week1, items=[item("ADD", 11, -1, 2)]),
    ]
    return NS(
        year=2026, current_week=2, currentMatchupPeriod=2, scoringPeriodId=2, finalScoringPeriod=17,
        settings=NS(name="ESPN League", scoring_type="H2H_POINTS", reg_season_count=14, playoff_team_count=4, faab=True, matchup_periods={}),
        teams=[t1, t2],
        espn_request=NS(league_get=lambda params, **kw: {"schedule": RAW_SCHEDULE}),
        box_scores=lambda week: [box],
        transactions=lambda scoring_period, types, **kw: txs,
        player_map={10: "Josh Allen", 11: "Dropped Guy", 12: "Traded A", 13: "Traded B"},
        draft=[NS(team=t1, playerId=10, playerName="Josh Allen", round_num=1, round_pick=1, bid_amount=0, keeper_status=False)],
    )


@pytest.fixture
def provider(tmp_path):
    return lambda: EspnProvider("1", sport="nfl", season=2026, league=make_league(), cache_dir=tmp_path)


def test_info_and_teams(provider):
    p = provider()
    assert p.info().current_week == 2 and p.info().scoring == "points"
    assert p.teams()[0].owner == "Ann Lee"


def test_schedule(provider):
    s = provider().schedule()
    assert s[0].winner() == "1" and not s[1].started


def test_matchups_lineups(provider):
    m = provider().matchups(1)[0]
    assert [p.starter for p in m.home.lineup] == [True, False]
    assert m.home.lineup[0].injury_status is None
    assert m.away.lineup[0].injury_status == "QUESTIONABLE"


def test_a_failed_box_score_is_not_cached_as_the_week(tmp_path):
    league = make_league()
    working = league.box_scores

    def down(week):
        raise RuntimeError("ESPN is down")

    league.box_scores = down
    p = EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path)
    assert p.matchups(1)[0].home.lineup == []
    league.box_scores = working
    assert p.matchups(1)[0].home.lineup
    later = EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path)
    assert later.matchups(1)[0].home.lineup


def test_transactions(provider):
    txs = provider().transactions(1)
    assert len(txs) == 2
    waiver, trade = txs
    assert waiver.kind == "waiver" and waiver.bid == 12
    assert waiver.adds == [("Josh Allen", "1")] and waiver.drops == [("Dropped Guy", "1")]
    assert trade.kind == "trade" and set(trade.team_ids) == {"1", "2"}
    assert ("Traded A", "1") in trade.adds and ("Traded B", "2") in trade.adds


def _trade_rows():
    item = lambda pid, frm, to: {"type": "TRADE", "playerId": pid, "fromTeamId": frm, "toTeamId": to}  # noqa: E731
    return [
        {"id": "p1", "type": "TRADE_PROPOSAL", "status": "PENDING", "items": [item(14, 2, 1), item(15, 1, 2)]},
        {"id": "a1", "type": "TRADE_ACCEPT", "relatedTransactionId": "p1", "proposedDate": 1_789_400_000_000, "items": []},
        {"id": "p2", "type": "TRADE_PROPOSAL", "status": "PENDING", "items": [item(10, 1, 2)]},
        {"id": "a2", "type": "TRADE_ACCEPT", "relatedTransactionId": "p2", "proposedDate": 1_789_300_000_000, "items": []},
        {"id": "u2", "type": "TRADE_UPHOLD", "relatedTransactionId": "p2", "status": "EXECUTED", "items": []},
        {"id": "p3", "type": "TRADE_PROPOSAL", "status": "PENDING", "items": [item(11, 1, 2)]},
        {"id": "a4", "type": "TRADE_ACCEPT", "relatedTransactionId": "gone", "proposedDate": 1_789_300_000_000, "items": []},
    ]


def test_pending_trade_is_found_from_the_proposal(tmp_path):
    league = make_league()
    league.player_map.update({14: "Pending A", 15: "Pending B"})
    schedule = league.espn_request.league_get
    league.espn_request.league_get = lambda params, **kw: {"transactions": _trade_rows()} if params.get("view") == "mTransactions2" else schedule(params)
    txs = EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path).transactions(1)
    pending = [t for t in txs if t.pending]
    assert len(pending) == 1
    assert pending[0].kind == "trade" and set(pending[0].team_ids) == {"1", "2"}
    assert ("Pending A", "1") in pending[0].adds and ("Pending B", "2") in pending[0].adds
    assert [t.kind for t in txs if not t.pending] == ["waiver", "trade"]


def test_draft(provider):
    d = provider().draft()
    assert d.picks[0].player == "Josh Allen" and d.picks[0].position == "QB"


def test_one_failing_period_does_not_hide_the_others(tmp_path):
    league = make_league()
    good = league.transactions

    def flaky(scoring_period, types, **kw):
        if scoring_period == 2:
            raise Exception("No transactions found")
        return good(scoring_period, types, **kw)

    league.transactions = flaky
    p = EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path)
    assert len(p.transactions(1)) == 2


def test_free_agent_team_id_zero_is_not_a_team(provider):
    waiver = provider().transactions(1)[0]
    assert waiver.team_ids == ["1"]


def test_espn_keeps_a_finished_draft_but_refetches_an_unfinished_one(tmp_path, monkeypatch):
    import espn_api.requests.espn_requests as er

    from fantasybot.providers.espn import _route_espn_through_budget

    cls, fetched = er.EspnFantasyRequests, []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(er, "requests", er.requests)
    monkeypatch.setattr(cls, "_kept", False, raising=False)
    for name in ("get_pro_schedule", "get_pro_players"):
        monkeypatch.setattr(cls, name, getattr(cls, name))
    drafts = iter([{"draftDetail": {"drafted": False}}, {"draftDetail": {"drafted": True, "picks": [1]}, "teams": []}])
    monkeypatch.setattr(cls, "get_league_draft", lambda self: fetched.append(1) or next(drafts))
    _route_espn_through_budget()
    request = lambda: NS(LEAGUE_ENDPOINT="espn/league/1")  # noqa: E731
    assert cls.get_league_draft(request())["draftDetail"]["drafted"] is False
    assert cls.get_league_draft(request()) == {"draftDetail": {"drafted": True, "picks": [1]}}
    assert cls.get_league_draft(request()) == {"draftDetail": {"drafted": True, "picks": [1]}}
    assert len(fetched) == 2


def test_final_week_comes_from_the_settings_before_espn_builds_the_playoff_matchups(tmp_path):
    league = make_league()
    league.settings.matchup_periods = {str(w): [w] for w in range(1, 18)}
    assert EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path).info().final_week == 17


def test_a_future_week_gets_its_own_pairings_not_this_weeks_box_scores(tmp_path):
    league = make_league()
    league.box_scores = lambda week: pytest.fail("espn-api answers a future week with the current week's box scores")
    games = EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path).matchups(3)
    assert games == []


def test_a_two_week_playoff_round_is_final_only_after_its_second_week(tmp_path, monkeypatch):
    from fantasybot.providers import espn
    league = make_league()
    league.settings.matchup_periods = {"1": [1, 2], "2": [3, 4]}
    asked = []
    monkeypatch.setattr(espn, "nfl_games_over", lambda season, week: asked.append(week) or False)
    EspnProvider("1", sport="nfl", season=2026, league=league, cache_dir=tmp_path).schedule()
    assert asked == [2, 4]
