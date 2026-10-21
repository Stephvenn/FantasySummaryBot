"""Lineup efficiency, league records and position edges for the league posts."""

from fantasybot.analysis.insights import league_records, lineup_efficiency, optimal_points, position_edges, records_watch, season_efficiency
from fantasybot.history import HistoryStore
from fantasybot.models import Matchup, PlayerLine, Side, Team


def line(name, pos, pts, starter, slot="", proj=None):
    return PlayerLine(name=name, position=pos, points=pts, starter=starter, slot=slot, projected=proj)


def side(tid, players):
    return Side(team_id=tid, score=sum(p.points for p in players if p.starter), lineup=players)


TEAMS = {"1": Team("1", "Aces", "A"), "2": Team("2", "Bees", "B")}


def test_optimal_points_uses_slots_and_flex():
    s = side("1", [line("QB1", "QB", 20, True, "QB"), line("RB1", "RB", 5, True, "RB"), line("WR1", "WR", 8, True, "FLEX"),
                   line("RB2", "RB", 18, False), line("WR2", "WR", 30, False)])
    assert optimal_points(s) == 20 + 18 + 30  # WR2 takes the FLEX; RB2 takes the RB slot


def test_optimal_points_unknown_slots_is_none():
    assert optimal_points(side("1", [line("A", "PG", 10, True, "PG")])) is None


def test_lineup_efficiency_and_season_total():
    s1 = side("1", [line("QB1", "QB", 10, True, "QB"), line("QB2", "QB", 25, False)])
    s2 = side("2", [line("QB3", "QB", 20, True, "QB")])
    rows = lineup_efficiency([Matchup(week=1, home=s1, away=s2)], TEAMS)
    assert rows[0] == {"team": "Aces", "scored": 10.0, "best_possible": 25.0, "points_left": 15.0, "efficiency_pct": 40}
    season = season_efficiency([rows], rows)
    assert season[-1]["team"] == "Aces" and season[-1]["weeks"] == 2 and season[-1]["points_left"] == 30.0


def recap(season, week, score, margin):
    return {"report": "recap", "season": season, "week": week, "facts": {"awards": {
        "high_score": {"team": "Aces", "score": score}, "low_score": {"team": "Bees", "score": 50.0},
        "biggest_blowout": {"winner": "Aces", "loser": "Bees", "margin": margin}, "closest_game": {"winner": "Bees", "loser": "Aces", "margin": 5.0}}}}


def test_records_watch_flags_only_broken_records():
    past = [recap(2025, 3, 130.0, 40.0)]
    rw = records_watch(past, {"high_score": {"team": "Bees", "score": 141.5}, "low_score": {"team": "Aces", "score": 60.0},
                              "biggest_blowout": {"winner": "Aces", "loser": "Bees", "margin": 41.0}, "closest_game": {"winner": "Aces", "loser": "Bees", "margin": 5.0}})
    broken = {b["record"]: b for b in rw["broken_this_week"]}
    assert set(broken) == {"highest team score", "biggest blowout"}  # a lower low score or a tied margin isn't a record
    assert broken["highest team score"]["old"] == 130.0 and broken["highest team score"]["set_in"] == "2025 week 3"
    assert league_records([recap(2025, 3, 130.0, 40.0), recap(2026, 1, 150.0, 10.0)])["high_score"]["season"] == 2026


def test_history_context_adds_efficiency_and_records(tmp_path):
    store = HistoryStore(tmp_path)
    eff = [{"team": "Aces", "scored": 80.0, "best_possible": 100.0, "points_left": 20.0, "efficiency_pct": 80}]
    store.save({"league": "L", "season": 2026, "report": "recap", "week": 1, "label": "week01-recap", "message": "x",
                "facts": {"awards": recap(2026, 1, 120.0, 20.0)["facts"]["awards"], "lineup_efficiency_this_week": eff,
                          "standings": []}})
    facts = {"lineup_efficiency_this_week": eff, "awards": {"high_score": {"team": "Bees", "score": 150.0}}}
    ctx = store.context("L", 2026, "recap", 2, 0, facts)
    assert ctx["season_lineup_efficiency"][0]["weeks"] == 2
    assert ctx["records_watch"]["broken_this_week"][0]["record"] == "highest team score"


def test_position_edges():
    home = side("1", [line("Q", "QB", 0, True, "QB", 20), line("R", "RB", 0, True, "RB", 10), line("W", "WR", 0, True, "WR", 9), line("T", "TE", 0, True, "TE", 5)])
    away = side("2", [line("Q2", "QB", 0, True, "QB", 15), line("R2", "RB", 0, True, "RB", 14), line("W2", "WR", 0, True, "WR", 9), line("T2", "TE", 0, True, "TE", 5)])
    edge = position_edges(Matchup(week=1, home=home, away=away), TEAMS)
    assert edge["edges"][0] == "QB: Aces by 5.0 projected" and edge["edges"][1] == "RB: Bees by 4.0 projected"
    assert len(edge["edges"]) == 2  # WR and TE are even
    assert position_edges(Matchup(week=1, home=side("1", [line("Q", "QB", 0, True, "QB")]), away=away), TEAMS) is None  # no projections


def test_claim_checker_catches_wrong_streaks_and_luck():
    from fantasybot.writer.checks import unsupported_claims

    facts = {"standings": [{"team": "Aces", "streak": "W1"}, {"team": "Bees", "streak": "L3"}, {"team": "Cats", "streak": "W5"}],
             "luck": {"teams": [{"team": "Aces"}, {"team": "Cats"}, {"team": "Bees"}]}}
    text = ("Aces are riding a 3-game winning streak.\nBees have lost 3 in a row and are the unluckiest team.\n"
            "Cats are the luckiest team alive.\nCats have a 5-game win streak.")
    wrong = unsupported_claims(text, facts)
    assert len(wrong) == 2 and "Aces" in wrong[0] and "Cats" in wrong[1]  # wrong streak for Aces; Cats aren't the luckiest
    assert unsupported_claims("Bees have lost 3 straight; Aces are the luckiest team.", facts) == []


def test_style_checker_flags_ai_tells_but_not_tables():
    from fantasybot.writer.checks import strip_em_dashes, style_tells

    bad = "Biggie H won — and it wasn't just luck, it's a robust roster. Here's the thing: they truly leverage depth."
    tells = style_tells(bad)
    joined = " ".join(tells)
    assert "em dash" in joined and "robust" in joined and "leverage" in joined and "truly" in joined and "not X" in joined and "hook" in joined
    assert style_tells("Biggie H won 119.2 to 117.8. Matthew Golden scored 22.4.\n```\nA — B robust\n```") == []  # tables are ignored
    assert strip_em_dashes("a — b\n```\nx — y\n```") == "a, b\n```\nx — y\n```"


def test_claim_checker_catches_wrong_records():
    from fantasybot.writer.checks import unsupported_claims

    facts = {"standings": [{"team": "Aces", "record": "5-1", "streak": "W5"}, {"team": "Bees", "record": "1-5", "streak": "L1"}]}
    assert len(unsupported_claims("Aces keep the unbeaten run going.", facts)) == 1
    assert len(unsupported_claims("Bees are still winless.", facts)) == 1
    assert unsupported_claims("Aces are 5-1 and Bees are 1-5.", facts) == []
