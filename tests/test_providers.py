def test_espn_transactions_survive_a_record_with_no_status():
    """ESPN once returned a transaction without `status`; the library crashed and the whole period's moves were lost."""
    from fantasybot.providers.espn import EspnProvider

    class Request:
        def league_get(self, **kw):
            return {"transactions": [{"status": "EXECUTED", "id": 1}, {"id": 2}]}

    class League:
        espn_request = Request()

        def transactions(self, **kw):
            data = self.espn_request.league_get()
            return [t["status"] for t in data["transactions"]]

    p = EspnProvider.__new__(EspnProvider)
    p.__dict__["league"] = League()
    assert p._transactions(6) == ["EXECUTED"]
    assert "league_get" not in League.espn_request.__dict__


def test_a_failed_transactions_fetch_is_not_cached_as_no_moves(tmp_path):
    """A period that failed used to be saved as 'no moves' for a finished week, and the bot kept using it."""
    from fantasybot.models import LeagueInfo, Transaction
    from fantasybot.net import DiskCache
    from fantasybot.providers.base import CachingMixin

    class Fake(CachingMixin):
        platform, league_id = "espn", "1"
        broken = True

        def __init__(self):
            self.cache = DiskCache(tmp_path)

        def info(self):
            return LeagueInfo(name="L", platform="espn", sport="nba", season=2027, current_week=10, reg_season_weeks=20, playoff_teams=6, scoring="points")

        def _fetch_period(self, period):
            if self.broken:
                self.fetch_failed = True
                return []
            return [Transaction(kind="waiver", team_ids=["1"], adds=[("A Player", "1")])]

    p = Fake()
    assert p.transactions(6) == []
    p.broken = False
    assert [t.adds for t in p.transactions(6)] == [[("A Player", "1")]]
    assert [t.adds for t in p.transactions(6)] == [[("A Player", "1")]]
    p.broken = True
    assert len(p.transactions(6)) == 1


def test_a_recap_fetches_each_transactions_period_once(tmp_path):
    from fantasybot.models import LeagueInfo, Transaction
    from fantasybot.net import DiskCache
    from fantasybot.providers.base import CachingMixin

    class Fake(CachingMixin):
        platform, league_id = "sleeper", "1"

        def __init__(self):
            self.cache, self.fetched = DiskCache(tmp_path), []

        def info(self):
            return LeagueInfo(name="L", platform="sleeper", sport="nfl", season=2026, current_week=11, reg_season_weeks=14, playoff_teams=6, scoring="points")

        def _fetch_period(self, period):
            self.fetched.append(period)
            return [Transaction(kind="waiver", team_ids=["1"])]

    p = Fake()
    p.transactions(10), p.transactions(10), p.transactions(11)
    assert sorted(p.fetched) == [9, 10, 11]
