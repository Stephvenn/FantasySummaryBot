from fantasybot.analysis import bracket as lb
from fantasybot.writer.tables import render_tables

SEEDS = ["t12", "t11", "t10", "t9", "t8", "t7"]
NAMES = {t: f"Team {t[1:]}" for t in SEEDS}


def run(scores: dict[int, dict[str, float]], over: set[int]) -> dict:
    flat = {(w, t): s for w, row in scores.items() for t, s in row.items()}
    b = lb.play("losers", SEEDS, 15, flat, over)
    return lb.facts(b, NAMES, {t: "3-10" for t in SEEDS})


def teams(game: dict) -> list[str]:
    return [s.get("seed") or s["from"] for s in game["teams"]]


def test_bracket_mirrors_the_winners_bracket_with_byes_for_the_worst_seeds():
    f = run({}, set())
    assert [e["seed"] for e in f["round_one_byes"]] == ["L1", "L2"]
    assert [teams(g) for g in f["games"] if g["round"] == 1] == [["L4", "L5"], ["L3", "L6"]]
    assert [teams(g) for g in f["games"] if g["round"] == 2] == [["L1", "loser of week 15: L4 Team 9 vs L5 Team 8"], ["L2", "loser of week 15: L3 Team 10 vs L6 Team 7"]]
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
        assert out.count("ROUND 1 · WK 15") == 1
        block = out.split("```")[1]
        assert max(len(line) for line in block.splitlines()) <= 38
        assert "─── bye" in block and "─┐" in block and "─┴─ Team 9" in block


def test_the_final_names_the_seeds_each_side_can_still_be():
    final = run({}, set())["games"][-1]
    assert [s["from"] for s in final["teams"]] == ["loser of week 16: L1 Team 12 vs (loser of week 15: L4 Team 9 vs L5 Team 8)",
                                                  "loser of week 16: L2 Team 11 vs (loser of week 15: L3 Team 10 vs L6 Team 7)"]


def winners(scores: dict[int, dict[str, float]], over: set[int]) -> lb.Bracket:
    flat = {(w, t): s for w, row in scores.items() for t, s in row.items()}
    return lb.play("winners", ["t1", "t2", "t3", "t4", "t5", "t6"], 15, flat, over)


def test_the_winners_bracket_gives_the_top_seeds_byes_and_moves_the_winner_on():
    b = winners({15: {"t4": 100, "t5": 120, "t3": 90, "t6": 90}}, {15})
    r1 = b.games_in(15)
    assert [g.moves_on.team for g in r1] == ["t5", "t3"]  # t3 and t6 tied: the better seed goes through
    assert [[e.team for e in g.teams] for g in b.games_in(16)] == [["t1", "t5"], ["t2", "t3"]]
    assert {e.team for e in b.done} == {"t4", "t6"} and b.end is None


def test_title_odds_follow_the_live_game_and_a_finished_game_stays_finished():
    b = winners({15: {"t4": 100, "t5": 120, "t3": 90, "t6": 80}}, {15})
    even = {t: 100.0 for t in ["t1", "t2", "t3", "t4", "t5", "t6"]}
    odds = lb.end_odds(b, lambda g: None, even, 20)
    assert odds["t4"] == odds["t6"] == 0 and abs(sum(odds.values()) - 100) < 0.5
    assert all(20 < odds[t] < 30 for t in ["t1", "t2", "t3", "t5"])
    sure = lb.end_odds(b, lambda g: 1.0 if g.week == 16 else None, even, 20)  # side a (the bye teams) wins week 16
    assert sure["t5"] == sure["t3"] == 0 and abs(sure["t1"] - 50) < 2


def test_a_spot_not_yet_filled_names_the_game_that_fills_it_never_its_teams():
    """Two cut-off names in one slot read as if a team had already advanced; the slot names the feeding game instead."""
    f = {"report": "recap", "losers_bracket": run({}, set())}
    block = render_tables("", f).split("```")[1]
    lines = [" ".join(line.split()) for line in block.splitlines()]
    assert "L4 Team 9 ─┐ rd 1 game 1" in lines and "L3 Team 10 ─┐ rd 1 game 2" in lines
    assert "Loser of rd 1 game 1 ─┴─" in lines and "Loser of rd 2 game 2 ─┴─" in lines
    assert " or " not in block and max(len(line) for line in block.splitlines()) <= 38
