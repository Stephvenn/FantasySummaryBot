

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
            return [t["status"] for t in data["transactions"]]  # KeyError on the incomplete record, like the library

    p = EspnProvider.__new__(EspnProvider)
    p.__dict__["league"] = League()
    assert p._transactions(6) == ["EXECUTED"]
    assert "league_get" not in League.espn_request.__dict__  # the library's own method is restored
