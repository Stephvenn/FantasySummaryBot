"""The preview's upset candidates and dark horses."""

from fantasybot.analysis.upsets import dark_horses, upset_watch


def side(team, projected, streak="W1", rank=5):
    return {"team": team, "projected": projected, "streak": streak, "power_rank": rank}


def test_the_underdog_with_a_case_comes_first_and_the_toilet_bowl_is_left_out():
    facts = {
        "matchups": [
            {"home": side("Aces", 120.0), "away": side("Bees", 117.0)},
            {"home": side("Cats", 125.0, "L2"), "away": side("Dogs", 116.0, "W3")},
            {"home": side("Eels", 130.0), "away": side("Fish", 90.0)},
            {"round": "Toilet Bowl round 1", "home": side("Gnus", 100.0), "away": side("Hens", 99.9)},
        ],
        "position_edges": [{"home": "Cats", "away": "Dogs", "edges": ["RB: Dogs by 9.1 projected", "QB: Cats by 3.0 projected"]}],
        "injured_starters": [{"team": "Cats", "player": "Star", "position": "WR", "status": "QUESTIONABLE"}],
    }
    out = upset_watch(facts)
    assert [r["underdog"] for r in out] == ["Dogs", "Bees"]
    assert out[0]["case"] == ["RB: Dogs by 9.1 projected", "Cats's Star (WR) is questionable", "Dogs is on W3, Cats on L2"]
    assert out[0]["projected"] == "Dogs 116.0, Cats 125.0" and out[1]["case"] == []


def test_dark_horses_are_the_long_shots_to_win_it_all():
    odds = [{"team": t, "pct": p} for t, p in (("A", 40), ("B", 22), ("C", 19), ("D", 9), ("E", 7), ("F", 3), ("G", 0))]
    assert [r["team"] for r in dark_horses({"bracket": {"title_odds_pct": odds}})] == ["D", "E", "F"]
    standings = [{"team": "A", "record": "9-3", "power_rank": 1, "playoff_pct": 99.0}, {"team": "B", "record": "6-6", "power_rank": 3, "playoff_pct": 45.0},
                 {"team": "C", "record": "5-7", "power_rank": 2, "playoff_pct": 12.0}, {"team": "D", "record": "2-10", "power_rank": 9, "playoff_pct": 0.0}]
    assert [r["team"] for r in dark_horses({"standings": standings})] == ["C", "B"]
