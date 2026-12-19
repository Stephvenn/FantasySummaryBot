"""board.json's tables and awards for /standings, /power, /luck, /matchup and /awards, and the awards behind them."""

from fantasybot import board as boards
from fantasybot.analysis.insights import bonus_awards, lineup_efficiency
from fantasybot.analysis.weekly import best_pickup
from fantasybot.models import Matchup, PlayerLine, Side, Team, Transaction


def _standing(tid, name, rank, record, pts, power, change, pct):
    return {"rank": rank, "team": name + " ", "team_id": tid, "record": record, "points_for": pts, "power_rank": power, "power_change": change,
            "all_play": "30-10", "avg_score": 118.4, "playoff_pct": pct}


STANDINGS = [_standing("1", "Biggie H", 1, "9-4", 1530.2, 2, -1, 99.7), _standing("2", "San Antonio Spurs", 2, "8-5", 1480.55, 1, 1, 71.0)]
SIDES = lambda: {"home": {"team": "Biggie H ", "team_id": "1", "record": "9-4", "projected": 121.5},
                 "away": {"team": "San Antonio Spurs", "team_id": "2", "record": "8-5", "projected": 117.0}}
ODDS = {"moneyline": {"Biggie H": "-130", "San Antonio Spurs": "+110"}, "win_pct": {"Biggie H": "56.5%", "San Antonio Spurs": "43.5%"}, "spread": "-4.5", "over_under": 238.5, "favorite": "Biggie H"}
LUCK = {"teams": [{"team": "Biggie H", "record": "9-4", "luck": 1.2, "faced_rank": 3}, {"team": "San Antonio Spurs", "record": "8-5", "luck": -0.9, "faced_rank": 9}]}
AWARDS = {"high_score": {"team": "Biggie H", "score": 151.2}, "low_score": {"team": "San Antonio Spurs", "score": 70.1},
          "closest_game": {"winner": "Biggie H", "loser": "San Antonio Spurs", "margin": 0.4}, "biggest_blowout": {"winner": "Biggie H", "loser": "X", "margin": 62.1},
          "player_of_the_week": {"player": "Star", "position": "WR", "points": 38.2, "team": "Biggie H"}, "bad_beat": {"team": "ignored"},
          "manager_of_the_week": {"team": "Biggie H", "efficiency_pct": 98, "scored": 151.2, "best_possible": 154.0}}


def _recap(week):
    return {"report": "recap", "season": 2026, "week": week, "platform": "sleeper", "league_id": 123,
            "facts": {"standings": STANDINGS, "schedule_luck": LUCK, "awards": AWARDS, "next_week_matchups": [SIDES()]}}


def _preview(week):
    return {"report": "preview", "season": 2026, "week": week, "platform": "sleeper", "league_id": 123,
            "facts": {"standings": STANDINGS, "matchups": [{**SIDES(), "odds": ODDS}]}}


def test_the_board_carries_the_tables_each_command_draws():
    data = boards.build([_recap(13), _preview(14)], {})
    assert data["platform"] == "sleeper" and data["league_id"] == "123"
    assert data["standings"]["from"] == "week 14 preview" and "99%" in data["standings"]["table"]
    assert data["power"]["table"].splitlines()[2].startswith(" 1 San Antoni…  ▲1")
    assert data["luck"]["from"] == "week 13 recap" and "+1.2" in data["luck"]["table"]
    tables = (data["standings"], data["power"], data["luck"])
    assert all(len(line) <= 38 for t in tables for line in t["table"].splitlines())


def test_matchups_come_from_the_newest_post_and_carry_lines_without_owner_names():
    data = boards.build([_recap(13), _preview(14)], {})["matchups"]
    assert data["week"] == 14
    assert data["games"][0] == {"home": {"team_id": "1", "team": "Biggie H", "record": "9-4", "projected": 121.5, "line": "-130"},
                                "away": {"team_id": "2", "team": "San Antonio Spurs", "record": "8-5", "projected": 117.0, "line": "+110"},
                                "spread": "-4.5", "over_under": 238.5}
    ahead = boards.build([_preview(13), _recap(13)], {})["matchups"]
    assert ahead["week"] == 14 and "line" not in ahead["games"][0]["home"] and "spread" not in ahead["games"][0]


def test_awards_come_from_the_latest_recap():
    awards = boards.build([_recap(12), _recap(13), _preview(14)], {})["awards"]
    assert awards["week"] == 13 and awards["manager_of_the_week"]["efficiency_pct"] == 98
    assert "bad_beat" not in awards and "best_pickup" not in awards
    assert boards.build([_preview(14)], {})["awards"] is None


def _line(name, pos, pts, starter=True, slot=""):
    return PlayerLine(name=name, position=pos, points=pts, starter=starter, slot=slot)


TEAMS = {"1": Team("1", "Aces", "A"), "2": Team("2", "Bees ", "B")}


def test_manager_of_the_week_is_the_most_efficient_lineup_and_the_best_pickup_is_a_starting_add():
    s1 = Side("1", 52, lineup=[_line("QB1", "QB", 30, True, "QB"), _line("Ace Add", "WR", 22, True, "WR")])
    s2 = Side("2", 35, lineup=[_line("QB2", "QB", 20, True, "QB"), _line("Bee Add", "WR", 15, True, "WR"), _line("Bench", "QB", 25, False)])
    games = [Matchup(week=3, home=s1, away=s2)]
    txs = [Transaction(kind="waiver", team_ids=["1"], adds=[("Ace Add", "1")], bid=7), Transaction(kind="free_agent", team_ids=["2"], adds=[("Bee Add", "2")]),
           Transaction(kind="trade", team_ids=["1", "2"], adds=[("QB2", "1")])]
    out = bonus_awards(lineup_efficiency(games, TEAMS), txs, games, TEAMS)
    assert out["manager_of_the_week"]["team"] == "Aces" and out["manager_of_the_week"]["efficiency_pct"] == 100
    assert out["best_pickup"] == {"team": "Aces", "player": "Ace Add", "position": "WR", "points": 22.0, "faab": 7}
    assert best_pickup(txs[2:], games, TEAMS) is None
    assert bonus_awards([], [Transaction(kind="waiver", team_ids=["1"], adds=[("Nobody", "1")])], games, TEAMS) == {}


def test_a_pickem_preview_gives_matchup_its_lines_from_the_polls():
    preview = _preview(14)
    preview["facts"]["matchups"] = [SIDES()]  # the odds now live on the polls
    preview["pickem"] = {"polls": [{"channel_id": "c", "message_id": "m", "sides": [{"team_id": "1", "team": "Biggie H", "line": "-130", "pct": 56.5, "answer_id": 1},
                                              {"team_id": "2", "team": "San Antonio Spurs", "line": "+110", "pct": 43.5, "answer_id": 2}]}]}
    game = boards.build([_recap(13), preview], {})["matchups"]["games"][0]
    assert game["home"]["line"] == "-130" and game["away"]["line"] == "+110" and "spread" not in game


def test_a_team_name_with_backticks_stays_inside_its_table():
    standings = [_standing("1", "```Hax", 1, "9-4", 1530.2, 1, 0, 99.0)]
    table = boards.build([{**_recap(13), "facts": {**_recap(13)["facts"], "standings": standings}}], {})["standings"]["table"]
    assert table.count("```") == 2


def test_board_players_are_keyed_hashes_never_discord_ids(monkeypatch):
    import hashlib
    import hmac

    monkeypatch.setenv("PICKEM_ID_KEY", "k" * 64)
    hidden = boards.hidden_players({"7171c0343a7e05edb475900d751670b5": "3"})
    assert hidden == {hmac.new(b"k" * 64, b"7171c0343a7e05edb475900d751670b5", hashlib.sha256).hexdigest()[:32]: "3"}
    assert "7171c0343a7e05edb475900d751670b5" not in str(boards.build([_recap(13), _preview(14)], hidden))


def test_board_leaves_out_players_without_the_key(monkeypatch, capsys):
    monkeypatch.delenv("PICKEM_ID_KEY", raising=False)
    assert boards.hidden_players({"7171c0343a7e05edb475900d751670b5": "3"}) is None
    assert "PICKEM_ID_KEY is not set" in capsys.readouterr().out
    assert "players" not in boards.build([_recap(13), _preview(14)], None)


def test_the_hash_matches_the_workers(monkeypatch):
    monkeypatch.setenv("PICKEM_ID_KEY", "test-key")
    assert boards.hidden_players({"111": "6"}) == {"029fc7499f1e1705bf6a95c6cba3e3cd": "6"}
