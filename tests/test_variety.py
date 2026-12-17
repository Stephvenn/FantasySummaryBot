"""The variety plan: a rotating bonus segment, optional sections, the season phase, and what earlier posts did."""

from fantasybot.analysis.variety import FEATURES, choose_feature, opening_of, plan_sections, plan_week, season_phase
from fantasybot.writer.checks import repetition_problems


def league(week, reg=14, playoffs=False, left=None, teams=6):
    return {"week": week, "regular_season_weeks": reg, "is_playoffs": playoffs, "weeks_left_in_regular_season": reg - week if left is None else left, "playoff_teams": teams}


def recap_facts(**extra):
    return {"report": "recap", "league": league(6), "awards": {"high_score": {}}, "story_hooks": [{"angle": "a"}, {"angle": "b"}],
            "standings": [{"team": "Team A", "playoff_pct": 50.0}, {"team": "Team B", "playoff_pct": 80.0}], **extra}


def preview_facts(n=4, **extra):
    game = lambda i: {"summary": f"G{i}", "home": {"team": f"H{i}", "projected": 100.0}, "away": {"team": f"A{i}", "projected": 90.0}}  # noqa: E731
    return {"report": "preview", "league": league(6), "matchups": [game(i) for i in range(n)], "story_hooks": [], "standings": [], **extra}


def test_phase_at_the_boundaries():
    assert season_phase(league(1)) == "opening" and season_phase(league(3)) == "opening"
    assert season_phase(league(4)) == "midseason" and season_phase(league(9)) == "midseason"
    assert season_phase(league(10)) == "stretch_run" and season_phase(league(14)) == "stretch_run"
    assert season_phase(league(15, playoffs=True)) == "playoffs"
    assert season_phase(league(17, playoffs=True)) == "championship"


def test_same_inputs_give_the_same_plan_and_different_weeks_vary():
    args = ("recap", recap_facts(), {}, [], "seed")
    assert choose_feature(*args) == choose_feature(*args)
    picked = {choose_feature("recap", recap_facts(), {}, [], f"League|2026|recap|{w}")["name"] for w in range(1, 15)}
    assert len(picked) >= 2


def test_only_segments_the_data_supports_are_ever_picked():
    thin = {"report": "recap", "awards": {"x": 1}}
    names = {choose_feature("recap", thin, {}, [], f"s{i}")["name"] for i in range(30)}
    assert names == {"by_the_numbers"}
    assert choose_feature("recap", {"report": "recap"}, {}, [], "x") is None
    assert {f["name"] for f in [choose_feature("preview", preview_facts(n=2), {}, [], f"s{i}") for i in range(30)]} <= {"lock", "over_under"}


def test_a_segment_used_in_the_last_three_posts_is_not_repeated():
    facts = recap_facts()
    for i in range(30):
        got = choose_feature("recap", facts, {}, ["by_the_numbers"], f"s{i}")["name"]
        assert got == "overreaction"
    got = choose_feature("recap", facts, {}, ["overreaction", "by_the_numbers"], "s")["name"]
    assert got == "overreaction"


def test_a_rematch_is_featured_when_there_is_one_and_it_has_evidence():
    facts = recap_facts(next_week_matchups=[{"summary": "A vs B", "earlier_meetings": [{"week": 2, "result": "A beat B 100.0 to 90.0"}]}])
    for i in range(10):
        f = choose_feature("recap", facts, {}, [], f"s{i}")
        assert f["name"] == "rematch" and "A beat B 100.0 to 90.0" in f["evidence"][0]


def test_stock_and_hot_seat_need_history():
    trends = {"Team A": {"week": [1, 2, 3], "power_rank": [1, 2, 3], "playoff_pct": [90.0, 70.0, 60.0]}}
    names = {choose_feature("recap", recap_facts(), {"trends_by_team": trends}, [], f"s{i}")["name"] for i in range(60)}
    assert "stock" in names and "hot_seat" in names
    assert not ({"stock", "hot_seat"} & {choose_feature("recap", recap_facts(), {}, [], f"s{i}")["name"] for i in range(60)})


def test_every_catalog_entry_is_well_formed():
    for report, rows in FEATURES.items():
        assert len({r[0] for r in rows}) == len(rows)
        assert all(r[1] and r[2] and callable(r[3]) for r in rows), report


def test_luck_and_needed_sections_skip_when_nothing_changed():
    luck = {"luckiest": "A", "unluckiest": "B", "toughest_ahead": "C"}
    earlier = [{"message": "## 🍀 Luck & Schedule\nx\n## 🎯 What They Needed\ny", "facts": {"schedule_luck": dict(luck)}}] * 2
    facts = {"schedule_luck": dict(luck), "free_agent_heroes": {"teams": [{"lost_by": 25.0}]}}
    assert plan_sections("recap", facts, [])["luck_and_schedule"] == "include"
    s = plan_sections("recap", facts, [{"message": "no luck section", "facts": {"schedule_luck": dict(luck)}}] * 2)
    assert s["luck_and_schedule"] == "include" and s["what_they_needed"] == "skip"
    s = plan_sections("recap", facts, earlier)
    assert s["luck_and_schedule"] == "skip" and s["what_they_needed"] == "skip"
    s = plan_sections("recap", {**facts, "schedule_luck": {**luck, "luckiest": "Z"}, "free_agent_heroes": {"teams": [{"lost_by": 1.2}]}}, earlier)
    assert s["luck_and_schedule"] == "include" and s["what_they_needed"] == "include"


def test_injuries_are_split_into_new_and_repeat():
    old = [{"team": "A", "player": "P1", "status": "Out"}]
    now = [{"team": "A", "player": "P1", "status": "Out"}, {"team": "B", "player": "P2", "status": "Doubtful"}]
    s = plan_sections("preview", {"injured_starters": now}, [{"facts": {"injured_starters": old}}])
    assert s["injuries"] == {"new": [now[1]], "repeat": [now[0]]}


def post(label, text, report, feature=None, posted=True):
    return {"report": report, "label": label, "message": text, "posted_at": "t" if posted else None, "writer": "claude", "variety": {"feature": {"name": feature}}}


def test_plan_remembers_openings_and_spotlights_from_this_leagues_posts():
    before = [post("week04-recap", "# 🏈 Week 4 Recap\nTeam A is the story.\n\n## 🎬 The Big Story\nTeam A did it.\n\n## 🏆 Awards\nTeam B", "recap", "by_the_numbers"),
              post("week05-recap", "# 🏈 Week 5 Recap\nTeam B again.\n\n## 🎬 The Big Story\nTeam B did.", "recap", "overreaction", posted=False)]
    plan = plan_week("recap", 6, recap_facts(), before, "L", 2026, {})
    assert plan["phase"] == "midseason" and plan["feature"]["name"] not in ("by_the_numbers",)
    assert plan["recent_openings"] == [{"post": "week04-recap", "opening": "Team A is the story."}]
    assert plan["recent_spotlight"] == [{"post": "week04-recap", "teams": ["Team A"]}]
    assert plan_week("recap", 6, recap_facts(), before, "L", 2026, {}) == plan
    assert plan_week("draft", None, {}, before, "L", 2026, {}) == {}


def test_opening_is_the_line_after_the_title():
    assert opening_of("Preamble\n# 🔮 Week 3 Preview\n\nThree teams sit at 7-2.\n\n## 🔥 Game") == "Three teams sit at 7-2."
    assert opening_of("# Title\n## Section only") == ""


def history_facts(prev_text, opening):
    return {"report": "preview", "standings": [{"team": "Team A"}, {"team": "Team B"}],
            "history": {"variety": {"recent_openings": [{"post": "week05-preview", "opening": opening}]}, "previous_posts": [{"report": "week05-preview", "text": prev_text}]}}


def test_a_repeated_opening_is_flagged_and_a_new_one_is_not():
    old = "# 🔮 Week 5 Preview\nThree teams sit at 7-2, but the real fight is on the bubble.\n\n## 🔥 Game of the Week\nSomething."
    facts = history_facts(old, "Three teams sit at 7-2, but the real fight is on the bubble.")
    same_shape = "# 🔮 Week 6 Preview\nFour teams sit at 6-3, but the real fight is on the bubble."
    assert any("opening" in p for p in repetition_problems(same_shape, facts))
    assert not repetition_problems("# 🔮 Week 6 Preview\nTeam A can finally exhale, and Team B cannot.", facts)


def test_repeated_long_phrases_are_flagged_but_reminders_and_tables_are_not():
    phrase1, phrase2 = "the team nobody wanted to face in january just keeps winning ugly", "everyone in the league is quietly waiting for that bubble to finally burst"
    old = f"# 🔮 W5\nHook.\n\n## 🔥 G\nTeam A: {phrase1}.\n\n## 🎯 Stakes\n{phrase2}.\n\n## ⏰ Reminders\nSet your lineups before the first game of the week starts."
    facts = history_facts(old, "Hook.")
    new = f"# 🔮 W6\nA new hook.\n\n## 🔥 G\nTeam B: {phrase1}.\n\n## 🎯 Stakes\n{phrase2}.\n\n## ⏰ Reminders\nSet your lineups before the first game of the week starts."
    found = repetition_problems(new, facts)
    assert len(found) == 1 and "phrases" in found[0]
    only_reminders = "# 🔮 W6\nA new hook.\n\n## 🔥 G\nFresh words entirely here.\n\n## ⏰ Reminders\nSet your lineups before the first game of the week starts."
    assert not repetition_problems(only_reminders, facts)
    assert not repetition_problems(new, {"standings": []})


def test_once_the_bracket_is_set_no_bonus_section_repeats_the_bracket_games():
    rematch = [{"summary": "A vs B", "earlier_meetings": [{"week": 6, "result": "A won 119.2-117.8"}]}]
    facts = recap_facts(next_week_matchups=rematch)
    assert choose_feature("recap", facts, {}, [], "s")["name"] == "rematch"
    picked = {choose_feature("recap", {**facts, "bracket": {"games": []}}, {}, [], f"s{i}")["name"] for i in range(30)}
    assert not picked & {"rematch", "hot_seat"}


def test_the_over_under_gives_each_game_its_line():
    games = [{"home": {"team": "A", "projected": 118.8}, "away": {"team": "B", "projected": 131.7}}]
    f = choose_feature("preview", {"matchups": games}, {}, ["lock", "upset", "confidence"], "x")
    assert f["name"] == "over_under" and f["evidence"] == ["A vs B: line 250.5"]
