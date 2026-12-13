from fantasybot.analysis import losers_bracket as lb
from fantasybot.writer.tables import render_tables

SEEDS = ["t12", "t11", "t10", "t9", "t8", "t7"]
NAMES = {t: f"Team {t[1:]}" for t in SEEDS}


def run(scores: dict[int, dict[str, float]], over: set[int]) -> dict:
    flat = {(w, t): s for w, row in scores.items() for t, s in row.items()}
    b = lb.play(SEEDS, 15, flat, over)
    return lb.facts(b, NAMES, {t: "3-10" for t in SEEDS})


def teams(game: dict) -> list[str]:
    return [s.get("seed") or s["short"] for s in game["teams"]]


def test_bracket_mirrors_the_winners_bracket_with_byes_for_the_worst_seeds():
    f = run({}, set())
    assert [e["seed"] for e in f["round_one_byes"]] == ["L1", "L2"]
    assert [teams(g) for g in f["games"] if g["round"] == 1] == [["L4", "L5"], ["L3", "L6"]]
    assert [teams(g) for g in f["games"] if g["round"] == 2] == [["L1", "loser L4/L5"], ["L2", "loser L3/L6"]]
    assert f["games"][-1]["is_final_round"] and f["games"][-1]["week"] == 17
    assert f["still_alive"] == list(NAMES.values()) and "last_place" not in f


def test_the_loser_advances_and_the_loser_of_the_final_is_last():
    wk15 = {"t9": 90, "t8": 110, "t10": 120, "t7": 80}
    wk16 = {"t12": 100, "t9": 95, "t11": 70, "t7": 130}
    wk17 = {"t9": 101, "t11": 99}
    f = run({15: wk15, 16: wk16, 17: wk17}, {15, 16, 17})
    r1 = [g for g in f["games"] if g["round"] == 1]
    assert [(g["advances"], g["safe"]) for g in r1] == [("Team 9", "Team 8"), ("Team 7", "Team 10")]
    r2 = [g for g in f["games"] if g["round"] == 2]
    assert [teams(g) for g in r2] == [["L1", "L4"], ["L2", "L6"]]
    assert [g["advances"] for g in r2] == ["Team 9", "Team 11"]
    assert f["last_place"] == "Team 11" and f["still_alive"] == []
    assert sorted(f["safe"]) == ["Team 10", "Team 12", "Team 7", "Team 8", "Team 9"]


def test_an_exact_tie_sends_the_worse_seed_on():
    f = run({15: {"t9": 100, "t8": 100, "t10": 100, "t7": 100}}, {15})
    assert [g["advances"] for g in f["games"] if g["round"] == 1] == ["Team 9", "Team 10"]


def test_a_week_that_is_not_over_decides_nothing_and_unplayed_games_show_no_score():
    f = run({15: {"t9": 40, "t8": 0, "t10": 0, "t7": 0}, 16: {"t12": 0, "t11": 0}}, set())
    first = f["games"][0]
    assert first["status"] == "in progress" and "advances" not in first
    assert first["teams"][1]["score"] == 0
    assert f["games"][1]["status"] == "upcoming" and "score" not in f["games"][1]["teams"][0]
    assert f["games"][2]["status"] == "waiting on an earlier round"


def test_table_fits_a_phone_and_is_added_once_when_the_writer_forgets_it():
    f = {"report": "recap", "losers_bracket": run({15: {"t9": 90, "t8": 110, "t10": 120, "t7": 80}}, {15})}
    for text in ("Post body", "Body\n{{LOSERS_TABLE}}\nmore"):
        out = render_tables(text, f)
        assert out.count("Round 1 · Wk 15") == 1
        block = out.split("```")[1]
        assert max(len(line) for line in block.splitlines()) <= 38
        assert "▼ adv" in block and "safe" in block and "bye" in block


def test_the_final_names_the_seeds_each_side_can_still_be():
    final = run({}, set())["games"][-1]
    assert [s["short"] for s in final["teams"]] == ["loser L1/L4/L5", "loser L2/L3/L6"]
    assert final["teams"][0]["from"] == "loser of week 16: L1 Team 12 vs (loser of week 15: L4 Team 9 vs L5 Team 8)"
