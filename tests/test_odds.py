"""Fair betting odds from win chances, and how the tables show them."""

from fantasybot.analysis.odds import american, game_odds, pct_text
from fantasybot.writer.tables import matchups_table, odds_table


def test_odds_and_percentages_read_like_a_sportsbook():
    assert [american(p) for p in (50, 79.3, 20.7, 40.3, 2.61, 0.0)] == ["+100", "-383", "+383", "+148", "+3731", "+9900"]
    assert [pct_text(p) for p in (40.33, 9.418, 0.414, 100)] == ["40.3%", "9.42%", "0.41%", "100.0%"]


def test_a_game_gets_moneylines_a_spread_and_a_total_from_its_projections():
    o = game_odds({"team": "Spurs", "projected": 132.3}, {"team": "Dak", "projected": 131.6}, 25.0)
    assert o["favorite"] == "Spurs" and o["spread"] == 0.5 and o["over_under"] == 264.0
    assert o["moneyline"] == {"Spurs": "-103", "Dak": "+103"} and o["win_pct"] == {"Spurs": "50.8%", "Dak": "49.2%"}
    assert game_odds({"team": "A", "projected": 100.0}, {"team": "B", "projected": 100.0}, 25.0)["spread"] == "pick'em"
    assert game_odds({"team": "A"}, {"team": "B", "projected": 90.0}, 25.0) is None


def test_the_tables_show_the_odds():
    o = game_odds({"team": "St. Brown Town", "projected": 130.7}, {"team": "Patriots 2", "projected": 102.2}, 25.0)
    table = matchups_table({"matchups": [{"home": {"team": "St. Brown Town", "record": "9-5"}, "away": {"team": "Patriots 2", "record": "9-5"}, "odds": o}]})
    assert f"  {o['moneyline']['St. Brown Town']} / {o['moneyline']['Patriots 2']} · spread 28.5 · o/u 233" in table
    facts = {"bracket": {"title_odds_pct": [{"team": "Biggie H", "pct": 40.3, "odds": "+148"}, {"team": "Patriots 2", "pct": 2.61, "odds": "+3731"}]}}
    lines = odds_table(facts).splitlines()
    assert lines[2] == "Biggie H     40.3%  +148" and lines[3] == "Patriots 2   2.61% +3731"
    assert all(len(x) <= 38 for x in table.splitlines() + lines)
