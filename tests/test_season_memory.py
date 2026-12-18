"""Wrapped and the preview read the league's own saved records: all-time rivalries, the season's pick'em and its callouts."""

from season_data import NAMES, provider

from fantasybot import pickem, season_memory
from fantasybot.history import HistoryStore
from fantasybot.writer.fallback import write_fallback


def recap(league, season, week, games, names=NAMES, **facts):
    """A saved recap record shaped like the real one: standings with team ids, and games by team name."""
    return {"league": league, "season": season, "report": "recap", "week": week, "label": f"week{week:02d}-recap",
            "facts": {"standings": [{"team": n, "team_id": i} for i, n in names.items()],
                      "games": [{"home": {"team": names[a], "score": sa}, "away": {"team": names[b], "score": sb}, "playoff": False,
                                 "winner": names[a] if sa > sb else names[b] if sb > sa else "TIE"} for a, sa, b, sb in games] + [{"bye": "Nobody"}],
                      **facts}}


def history(tmp_path, league="Alpha"):
    store = HistoryStore(tmp_path / "history")
    store.save(recap(league, 2024, 4, [("2", 80, "1", 70), ("3", 90, "4", 60)]))
    store.save(recap(league, 2024, 5, [("3", 91, "4", 61)]))
    renamed = {**NAMES, "1": "Ace Reborn"}
    store.save(recap(league, 2025, 1, [("1", 100, "2", 90), ("3", 95, "4", 50)], renamed))
    store.save(recap(league, 2025, 2, [("3", 99, "4", 40)], renamed))
    return store


def wrapped_facts_for(store, league="Alpha", **kw):
    from fantasybot.wrapped import wrapped_facts
    facts = wrapped_facts(provider(**kw))
    season_memory.add_to_facts(facts, provider(**kw), store, league)
    return facts


def test_wrapped_has_an_all_time_ledger_across_seasons(tmp_path):
    ledger = wrapped_facts_for(history(tmp_path))["all_time_rivalries"]
    assert ledger["seasons"] == [2024, 2025, 2026]
    played = {tuple(r["teams"]): r for r in ledger["most_played"]}
    assert played[("Cobra", "Dune")]["record"] == "Cobra 6-0 Dune" and played[("Cobra", "Dune")]["meetings"] == 6
    ace_bolt = played[("Ace", "Bolt")]
    assert ace_bolt["record"] == "Ace 2-2 Bolt" and ace_bolt["meetings"] == 4
    assert ace_bolt["last_meeting"] == {"season": 2026, "week": 3, "playoff": False, "result": "Bolt beat Ace 95.0 to 70.0"}
    assert ledger["most_lopsided"]["record"] == "Cobra 6-0 Dune"


def test_a_team_is_matched_across_a_rename_by_its_team_id(tmp_path):
    ledger = wrapped_facts_for(history(tmp_path))["all_time_rivalries"]
    assert all("Ace Reborn" not in r["teams"] for r in ledger["most_played"]) and any("Ace" in r["teams"] for r in ledger["most_played"])


def test_the_current_season_alone_is_not_an_all_time_ledger(tmp_path):
    assert "all_time_rivalries" not in wrapped_facts_for(HistoryStore(tmp_path / "history"))


def test_a_recap_without_team_ids_or_with_a_repeated_name_adds_no_meetings():
    old = {"season": 2024, "report": "recap", "week": 1, "facts": {"standings": [{"team": "Ace"}], "games": [
        {"home": {"team": "Ace", "score": 1}, "away": {"team": "Bolt", "score": 0}, "winner": "Ace"}]}}
    twins = recap("L", 2024, 1, [("1", 100, "2", 90)], {"1": "Same", "2": "Same", "3": "Cobra", "4": "Dune"})
    assert season_memory.recap_meetings(2024, old) == [] and season_memory.recap_meetings(2024, twins) == []


def test_a_preview_matchup_carries_the_rivalry_from_earlier_seasons_only(tmp_path):
    store = history(tmp_path)
    store.save(recap("Alpha", 2026, 1, [("2", 120, "1", 10)]))
    side = lambda i: {"team_id": i, "team": NAMES[i]}  # noqa: E731
    facts = {"report": "preview", "league": {"season": 2026}, "matchups": [{"home": side("1"), "away": side("2")}, {"home": side("1"), "away": side("4")}]}
    season_memory.add_to_facts(facts, None, store, "Alpha")
    assert facts["matchups"][0]["rivalry"] == {"all_time": "Ace 1-1 Bolt", "meetings": 2, "seasons": [2024, 2025],
                                               "last_meeting": {"season": 2025, "week": 1, "playoff": False, "result": "Ace beat Bolt 100.0 to 90.0"}}
    assert "rivalry" not in facts["matchups"][1]


def test_ties_show_in_the_record_and_the_last_meeting():
    meetings = [season_memory.Meeting(2024, 1, "1", "2", 80, 80, False), season_memory.Meeting(2025, 2, "2", "1", 90, 70, True)]
    found = season_memory.rivalry(meetings, "1", "2", NAMES)
    assert found["all_time"] == "Ace 0-1 Bolt (1 tie)"
    assert found["last_meeting"] == {"season": 2025, "week": 2, "playoff": True, "result": "Bolt beat Ace 90.0 to 70.0"}


def pickem_week(week, polls, votes, scores):
    posted = {"polls": [{"sides": [{"team_id": a, "team": NAMES[a], "line": "x", "pct": pa, "answer_id": 1},
                                   {"team_id": b, "team": NAMES[b], "line": "x", "pct": 100 - pa, "answer_id": 2}]} for a, b, pa in polls]}
    return pickem.tally(posted, votes, {"u1": "1", "u2": "2"}, scores, NAMES)


def pickem_season(tmp_path, league="Alpha"):
    store = HistoryStore(tmp_path / "history")
    w1 = pickem_week(1, [("1", "2", 70), ("3", "4", 60)], [{1: ["u1"], 2: ["u2"]}, {1: ["u1"], 2: ["u2"]}],
                     {"1": 100, "2": 80, "3": 90, "4": 65})
    w2 = pickem_week(2, [("1", "3", 80), ("2", "4", 75)], [{1: ["u2"], 2: ["u1"]}, {1: ["u1", "u2"]}],
                     {"1": 120, "3": 55, "2": 110, "4": 50})
    calls = {"note": "n", "claims": [{"from": "Sam", "to": "Dune", "claim": "Dune goes winless", "made": "2026-09-10T12:00"}]}
    store.save(recap(league, 2026, 1, [("1", 100, "2", 80)], pickem={"this_week": w1}, callouts=calls))
    store.save(recap(league, 2026, 2, [("1", 120, "3", 55)], pickem={"this_week": w2},
                     callouts={"note": "n", "claims": calls["claims"] + [{"from": "Kim", "to": "Kim", "claim": "I make the playoffs", "made": "2026-09-17T12:00"}]}))
    return store


def test_the_wrapped_pickem_names_the_champion_the_chalk_and_the_best_and_worst_weeks(tmp_path):
    review = wrapped_facts_for(pickem_season(tmp_path))["pickem_season"]
    assert review["weeks_graded"] == 2
    assert review["champion"] == {"team": "Ace", "bankroll": 1043, "right": 3, "picked": 4, "weeks": 2}
    assert [(p["team"], p["bankroll"]) for p in review["final_bankrolls"]] == [("Ace", 1043), ("Bolt", 858)]
    assert review["chalk"] == {"bankroll": 1168, "right": 4, "picked": 4, "players_who_beat_the_chalk": [], "players_the_chalk_beat": ["Ace", "Bolt"]}
    assert review["best_week"] == {"week": 1, "team": "Ace", "net": 110, "right": 2, "picked": 2}
    assert review["worst_week"] == {"week": 1, "team": "Bolt", "net": -200, "right": 0, "picked": 2}


def test_the_wrapped_lists_each_callout_once_with_its_week(tmp_path):
    record = wrapped_facts_for(pickem_season(tmp_path))["callout_record"]
    assert [(c["week"], c["from"], c["claim"]) for c in record["claims"]] == [(1, "Sam", "Dune goes winless"), (2, "Kim", "I make the playoffs")]


def test_the_template_wrapped_shows_the_new_sections(tmp_path):
    store = pickem_season(tmp_path)
    for rec in history(tmp_path).records("Alpha", 2025) + history(tmp_path).records("Alpha", 2024):
        store.save(rec)
    out = write_fallback(wrapped_facts_for(store))
    assert "## All-time rivalries" in out and "Cobra 6-0 Dune" in out
    assert "Champion: Ace ($1043)" in out and "The chalk finished with $1168, ahead of 2 of 2 players" in out
    assert "Best week: Ace in week 1 (+110)" in out and 'Week 2: Kim on Kim: "I make the playoffs"' in out


def test_one_leagues_history_never_reaches_another_leagues_wrapped_or_preview(tmp_path):
    store = pickem_season(tmp_path, "Alpha")
    for rec in history(tmp_path).records("Alpha", 2025) + history(tmp_path).records("Alpha", 2024):
        store.save(rec)
    store.save(recap("Beta", 2025, 1, [("2", 100, "1", 90)]))
    beta = wrapped_facts_for(store, "Beta")
    assert beta["all_time_rivalries"]["seasons"] == [2025, 2026]
    ace_bolt = next(r for r in beta["all_time_rivalries"]["most_played"] if r["teams"] == ["Ace", "Bolt"])
    assert ace_bolt["meetings"] == 3 and ace_bolt["record"] == "Ace 1-2 Bolt"
    assert not any(r["teams"] == ["Cobra", "Dune"] and r["meetings"] > 2 for r in beta["all_time_rivalries"]["most_played"])
    assert "pickem_season" not in beta and "callout_record" not in beta
    side = lambda i: {"team_id": i, "team": NAMES[i]}  # noqa: E731
    preview = {"report": "preview", "league": {"season": 2026}, "matchups": [{"home": side("3"), "away": side("4")}]}
    season_memory.add_to_facts(preview, None, store, "Beta")
    assert "rivalry" not in preview["matchups"][0]
