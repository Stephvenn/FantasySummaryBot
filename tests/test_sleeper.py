def test_info(sleeper):
    info = sleeper.info()
    assert (info.current_week, info.reg_season_weeks, info.playoff_teams) == (4, 5, 2)
    assert info.in_season and info.faab


def test_teams(sleeper):
    t1 = {t.id: t for t in sleeper.teams()}["1"]
    assert t1.name == "Team 1" and t1.owner == "owner1"
    assert t1.record == "2-1"
    assert t1.points_for == 370.5


def test_schedule_and_lineups(sleeper):
    sched = sleeper.schedule()
    assert len(sched) == 10
    assert [m.started for m in sched if m.week == 4] == [False, False]
    m = sleeper.matchups(1)[0]
    assert {m.home.team_id, m.away.team_id} == {"1", "2"}
    starters = [p for p in m.home.lineup if p.starter]
    assert len(starters) == 2 and len(m.home.lineup) == 3
    assert starters[0].name == "Player 10"


def test_transactions_skip_failed(sleeper):
    txs = sleeper.transactions(3)
    assert len(txs) == 1
    assert txs[0].adds == [("Player 12", "1")] and txs[0].bid == 17


def test_draft(sleeper):
    d = sleeper.draft()
    assert d.kind == "snake" and len(d.picks) == 8
    assert d.picks[0].player == "Player 10" and d.picks[4].round == 2


def test_players_dump_cached(tmp_path):
    from conftest import fake_routes
    from fantasybot.providers.sleeper import SleeperProvider

    routes, calls = fake_routes(), []

    def get(path):
        calls.append(path)
        return routes[path]

    SleeperProvider("111", cache_dir=tmp_path, get=get).matchups(1)
    SleeperProvider("111", cache_dir=tmp_path, get=get).matchups(1)
    assert calls.count("/players/nfl") == 1


def test_moves_land_in_the_game_week_they_happened(tmp_path):
    """Sleeper files a Tuesday trade made after week 2's games under leg 2; it belongs to week 3."""
    from datetime import datetime, timezone

    from conftest import fake_routes
    from fantasybot.providers.sleeper import SleeperProvider

    ms = lambda *d: datetime(*d, tzinfo=timezone.utc).timestamp() * 1000  # noqa: E731
    routes = fake_routes()
    routes["/league/111/transactions/2"] = [
        {"type": "free_agent", "status": "complete", "roster_ids": [1], "adds": {"p12": 1}, "status_updated": ms(2026, 9, 20, 17)},
        {"type": "trade", "status": "complete", "roster_ids": [1, 2], "adds": {"p13": 2, "p22": 1}, "status_updated": ms(2026, 9, 22, 21),
         "draft_picks": [{"season": "2027", "round": 1, "roster_id": 1, "owner_id": 2}]},
    ]
    p = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path])
    assert [t.kind for t in p.transactions(2)] == ["free_agent"]
    week3 = [t for t in p.transactions(3) if t.kind == "trade"]
    assert len(week3) == 1 and week3[0].picks == [("2027 round 1 pick (originally Team 1)", "2")]


def _projection_routes():
    """Week 1 projections as Sleeper serves them (std points + receptions; the league scores half a point per reception)."""
    from conftest import fake_routes

    routes = fake_routes()
    routes["/projections/nfl/regular/2026/1"] = {
        "p10": {"pts_std": 28.0, "rec": 4.0}, "p11": {"pts_std": 20.0, "rec": None}, "p12": {"pts_std": 5.0},
        "p20": {"pts_std": 90.0, "rec": 0.0}, "p21": {"pts_std": 40.0}, "KC": {"pts_std": 8.0}, "p99": {"adp_dd_ppr": 1000.0},
    }
    return routes


def test_projections_fill_players_and_sides_scored_with_the_leagues_ppr(tmp_path):
    from fantasybot.providers.sleeper import SleeperProvider

    routes, calls = _projection_routes(), []
    p = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: calls.append(path) or routes[path])
    p.schedule()
    assert not any(c.startswith("/projections") for c in calls)
    m = p.matchups(1)[0]
    home = m.home if m.home.team_id == "1" else m.away
    away = m.away if home is m.home else m.home
    assert [(x.name, x.projected) for x in home.lineup] == [("Player 10", 30.0), ("Player 11", 20.0), ("Player 12", 5.0)]
    assert home.projected == 50.0 and away.projected == 130.0
    assert calls.count("/projections/nfl/regular/2026/1") == 1


def test_projections_are_cached_across_runs(tmp_path):
    from fantasybot.providers.sleeper import SleeperProvider

    routes, calls = _projection_routes(), []
    get = lambda path: calls.append(path) or routes[path]  # noqa: E731
    SleeperProvider("111", cache_dir=tmp_path, get=get).matchups(1)
    SleeperProvider("111", cache_dir=tmp_path, get=get).matchups(1)
    assert calls.count("/projections/nfl/regular/2026/1") == 1


def test_missing_or_empty_projections_leave_the_lineup_as_before(sleeper, tmp_path):
    from conftest import fake_routes
    from fantasybot.providers.sleeper import SleeperProvider

    m = sleeper.matchups(1)[0]
    assert all(x.projected is None for x in m.home.lineup) and m.home.projected is None
    routes = fake_routes()
    routes["/projections/nfl/regular/2026/1"] = {"p99": {"adp_dd_ppr": 1000.0}}
    p = SleeperProvider("111", cache_dir=tmp_path / "empty", get=lambda path: routes[path])
    assert p.matchups(1)[0].home.projected is None


def test_weekly_awards_use_sleeper_projections(tmp_path):
    from fantasybot.analysis.weekly import awards, swing_factors
    from fantasybot.providers.sleeper import SleeperProvider

    routes = _projection_routes()
    p = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path])
    teams = {t.id: t for t in p.teams()}
    games = p.matchups(1)
    a = awards(games, teams, {})
    assert a["biggest_bust"] == {"player": "Player 20", "points": 60.0, "projected": 90.0, "team": "Team 2"}
    assert a["biggest_upset"]["based_on"] == "projection" and a["biggest_upset"]["underdog_by"] == 80.0
    assert any("scored 60.0 vs 90.0 projected" in g.get("loser_sunk_by", "") for g in swing_factors(games, teams))


def test_earlier_league_ids_follow_the_renewal_chain(tmp_path):
    from fantasybot.providers.sleeper import SleeperProvider

    chain = {"/league/3": {"previous_league_id": "2"}, "/league/2": {"previous_league_id": "1"}, "/league/1": {"previous_league_id": None}}
    assert SleeperProvider("3", cache_dir=tmp_path, get=chain.get).earlier_league_ids() == ["2", "1"]
    loop = {"/league/3": {"previous_league_id": "2"}, "/league/2": {"previous_league_id": "3"}}
    assert SleeperProvider("3", cache_dir=tmp_path, get=loop.get).earlier_league_ids() == ["2"]


def test_in_the_offseason_the_coming_rookie_draft_keeps_its_picks(tmp_path):
    """Once Sleeper renews the league, that season's rookie draft is still ahead: its picks, traded ones too, still count."""
    from conftest import fake_routes
    from fantasybot.providers.sleeper import SleeperProvider
    r = fake_routes()
    r["/league/111"] = {**r["/league/111"], "season": "2027", "status": "pre_draft"}
    r["/league/111/traded_picks"] = [{"season": "2027", "round": 1, "roster_id": 4, "owner_id": 1}]
    picks = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: r[path]).future_picks()
    assert sorted({p.season for held in picks.values() for p in held}) == [2027, 2028, 2029]
    assert any((p.season, p.round, p.original_team_id) == (2027, 1, "4") for p in picks["1"])
    assert not any(p.season == 2027 and p.round == 1 for p in picks["4"])


def test_a_basketball_week_still_being_played_is_not_final(tmp_path):
    from conftest import fake_routes
    from fantasybot.providers.sleeper import SleeperProvider
    from fantasybot.season import default_week
    r = fake_routes()
    r["/league/111"] = {**r["/league/111"], "sport": "nba", "settings": {**r["/league/111"]["settings"], "leg": 3}}
    r["/state/nba"] = {"week": 3}
    r["/players/nba"] = r["/players/nfl"]
    p = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: r[path])
    sched = p.schedule()
    assert not any(m.final for m in sched if m.week == 3) and all(m.final for m in sched if m.week == 2)
    assert default_week("recap", p.info(), sched) == 2
