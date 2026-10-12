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
    assert len(sched) == 10  # 5 weeks x 2 games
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
        {"type": "free_agent", "status": "complete", "roster_ids": [1], "adds": {"p12": 1}, "status_updated": ms(2026, 9, 20, 17)},  # Sun, week 2
        {"type": "trade", "status": "complete", "roster_ids": [1, 2], "adds": {"p13": 2, "p22": 1}, "status_updated": ms(2026, 9, 22, 21),  # Tue after week 2
         "draft_picks": [{"season": "2027", "round": 1, "roster_id": 1, "owner_id": 2}]},
    ]
    p = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path])
    assert [t.kind for t in p.transactions(2)] == ["free_agent"]
    week3 = [t for t in p.transactions(3) if t.kind == "trade"]
    assert len(week3) == 1 and week3[0].picks == [("2027 round 1 pick (originally Team 1)", "2")]
