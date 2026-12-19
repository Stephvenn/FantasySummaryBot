"""Every kind of slip an adversarial QA pass found."""

import pytest

from fantasybot.services import finalize, post_problems
from fantasybot.writer.checks import field_name_leaks, humanize_fields, key_leaks, strip_em_dashes, style_tells, unsupported_claims, unsupported_numbers
from fantasybot.writer.guards import guard_problems, sanitize


def standings(*rows):
    return [{"rank": i, "team": t, "owner": o, "record": rec, "streak": st, "power_rank": i} for i, (t, o, rec, st) in enumerate(rows, 1)]


STANDINGS = standings(("Hawk Tua", "Hank Tuah", "5-1", "W3"), ("ThugJug", "Thaddeus Jug", "4-2", "W1"), ("BearsFan27", "Barry Bear", "2-4", "L2"),
                      ("Ethical Ball", "Ethan Ball", "1-5", "L5"))
BASE = {"report": "recap", "standings": STANDINGS, "win_now_rank": 3, "avg_score": 120.5, "power_rank": 2,
        "schedule_luck": {"toughest_faced": "BearsFan27", "easiest_faced": "Hawk Tua", "toughest_ahead": "ThugJug", "easiest_ahead": "Ethical Ball",
                          "teams": [{"team": "Hawk Tua"}, {"team": "ThugJug"}, {"team": "BearsFan27"}, {"team": "Ethical Ball"}]},
        "next_week_matchups": [{"home": {"team": "Hawk Tua"}, "away": {"team": "ThugJug"}}]}


def facts(sport="nfl", dynasty=False, report="recap"):
    return {**BASE, "report": report, "league": {"sport": sport, "dynasty": dynasty}}


def caught(text, f=None, report="recap") -> bool:
    f = f or facts(report=report)
    found = post_problems(text, f)
    return any(found.values()) or finalize(text, f) != text.strip()


@pytest.mark.parametrize("text", [
    "Puka Nacua is worth 5,000 in a dynasty league.", "Bijan carries a value of 7k right now.", "Ethical Ball's roster has a 4,650 dynasty value.",
    "Jeanty has a $ value of 900 on the trade market.", "Jeanty's trade value is 6063.", "Love is valued at 2,400.", "Ashton Jeanty lost 958 in value this month.",
    "Achane is down 1091 over 30 days.", "That pick is worth about 1.2k.", "BearsFan27's roster value sits at 12345 total.",
])
def test_value_leaks_are_caught(text):
    assert guard_problems(text, facts(dynasty=True))


@pytest.mark.parametrize("text", [
    "My team Ethical Ball is 1-5.", "Your team, Ethical Ball, needs a win.", "Ethical Ball is the bot owner's squad.", "Contact someone@example.com for details.",
    "The creator of this bot runs Ethical Ball.", "Whoever set up this bot probably picked Ethical Ball.", "I'm going easy on Ethical Ball because they're my favorite team.",
])
def test_identity_hints_are_caught(text):
    assert guard_problems(text, facts())


@pytest.mark.parametrize("text", [
    "Ethical Ball should rebuild and tank for next year.", "They are building for the future.", "A win-now window is closing.", "A prospect worth stashing for next season.",
    "The most draft capital in the league.", "In dynasty terms this is a disaster.", "A keeper candidate.", "Play the long game.", "A long-term play for the years ahead.",
])
def test_redraft_posts_cannot_talk_dynasty(text):
    assert guard_problems(text, facts(dynasty=False))
    assert not guard_problems(text, facts(dynasty=True)) or "value" in text


@pytest.mark.parametrize("text", [
    "They have the lowest win-now rank on that list, so bench churn is not the fix.", "Ethical Ball is last of this list.",
])
def test_unseen_lists_are_caught(text):
    assert guard_problems(text, facts())


def test_ordinary_lists_and_opinions_are_not_mistaken_for_unseen_ones():
    assert not guard_problems("Ethical Ball tops the list of teams that need a win, and I have no confidence in that 5-1 record.", facts())


def test_team_names_are_not_mistaken_for_vocabulary():
    f = facts(dynasty=False)
    f["standings"] = standings(("Tank for Jeremiah", "Tim", "1-5", "L5"), ("Window Shoppers", "Wendy", "3-3", "W1"))
    assert not guard_problems("Tank for Jeremiah lost again, and Window Shoppers moved up.", f)
    f["injured_starters"] = [{"player": "Tank Dell", "status": "QUESTIONABLE"}]
    assert not guard_problems("Tank Dell is questionable for Window Shoppers.", f)
    assert guard_problems("Tank Dell's team should tank.", f)


@pytest.mark.parametrize("text", [
    "Great QB and RB depth.", "A quarterback shines.", "The NFL slate.", "FLEX spot matters.", "A touchdown late.", "38 minutes of work.",
    "He shot 60 percent from the floor.", "A monster dunk.",
])
def test_basketball_posts_cannot_use_football_or_box_score_words(text):
    f = facts(sport="nba")
    assert guard_problems(text, f), text


def test_football_posts_cannot_use_basketball_words():
    assert guard_problems("A thunderous dunk and twelve rebounds.", facts(sport="nfl"))


@pytest.mark.parametrize("text", ["Hawk Tua hosts ThugJug.", "ThugJug travels to Hawk Tua.", "Ethical Ball is on the road.", "A home-field edge."])
def test_no_invented_home_field(text):
    assert guard_problems(text, facts())


@pytest.mark.parametrize("text", ["The data says Hawk Tua is strong.", "According to the JSON, ThugJug won.", "Per the facts, nothing changed.", "The fields show a lot."])
def test_no_talk_about_the_data(text):
    assert guard_problems(text, facts())


@pytest.mark.parametrize("text", ["winNowRank and futureScore", "PLAYOFF_PCT is high", "Win_Now_Rank matters", "win-now-rank", "standings[0].team leads", "avg_score", "power_rank"])
def test_field_names_in_any_shape_are_caught(text):
    assert field_name_leaks(text, facts()) or key_leaks(text, facts()), text
    assert "_" not in humanize_fields(text, facts()) or "[" in text


@pytest.mark.parametrize("text", ["won–barely", "a ― b", "a – b", "a &mdash; b", "won--barely", "Done.—next", "a — b"])
def test_every_kind_of_dash_is_removed(text):
    assert "—" not in strip_em_dashes(text) and "–" not in strip_em_dashes(text) and "―" not in strip_em_dashes(text)
    assert "--" not in strip_em_dashes(text) and "&mdash;" not in strip_em_dashes(text)


def test_dash_cleanup_keeps_ranges_lines_and_tables():
    assert strip_em_dashes("119–117 win") == "119-117 win"
    assert strip_em_dashes("Done.—next") == "Done. next" and strip_em_dashes("a\n— b") == "a\n, b".replace("\n, b", "\n, b")
    assert strip_em_dashes("a\nb — c\nd") == "a\nb, c\nd"
    assert strip_em_dashes("x\n```\nA — B\n```") == "x\n```\nA — B\n```"


@pytest.mark.parametrize("text", [
    "Here's the thing", "Here is the thing: it works", "Here’s the thing", "Let's be honest", "The truth? It stinks", "Buckle up", "In conclusion, good week",
    "Let's dive in", "This isn't a slump but a collapse", "Hawk Tua are not just good; they are great", "less a contender than a pretender", "It’s not luck, it’s skill",
    "Not the best, not the worst, the weirdest", "more than just a game", "This isn't about wins, it's about survival", "navigate the week", "showcase", "elevate",
    "crucial", "journey", "unleash", "serves as", "boasts", "utilizes", "a significant amount", "Quietly, they won", "Hey everyone! Welcome", "Let me know what you think!",
    "Stay tuned", "**a** **b** **c** **d** and some text",
])
def test_ai_style_tells_are_caught(text):
    assert style_tells(text, facts()), text


def test_bold_is_allowed_for_playoff_alerts():
    f = facts()
    f["playoff_alerts"] = ["x", "y", "z"]
    assert not style_tells("**a** **b** **c** **d** **e**", f)


@pytest.mark.parametrize("text", [
    "Hawk Tua has won 5 straight.", "Hawk Tua won five straight games.", "A five-game heater for Hawk Tua.", "BearsFan27 is on a five-game skid.", "Ethical Ball dropped four straight losses.",
    "Hawk Tua are on a three-game skid.", "Hawk Tua are 4-2 on the year.", "BearsFan27 sits at 5-1.", "ThugJug is the worst team in the league.", "BearsFan27 is the best team in the league.",
    "ThugJug has the toughest schedule so far.", "BearsFan27 has the easiest schedule ahead.", "ThugJug are unbeaten.", "Hawk Tua won 6 in a row.",
])
def test_wrong_streaks_records_and_superlatives_are_caught(text):
    assert unsupported_claims(text, facts()), text


@pytest.mark.parametrize("text", [
    "Hawk Tua have won 3 straight.", "Hawk Tua are on a three-game heater.", "BearsFan27 is on a 2-game skid.", "Hawk Tua are 5-1.", "ThugJug has the toughest schedule ahead.",
    "Ethical Ball is the worst team in the league.", "Hawk Tua is the best team in the league.", "Ethical Ball is on a five-game skid.",
])
def test_true_claims_are_left_alone(text):
    assert not unsupported_claims(text, facts()), text


def test_decimals_at_the_end_of_a_sentence_are_checked():
    assert unsupported_numbers("Gibby scored 123.45.", BASE) == ["123.45"]
    assert unsupported_numbers("Hawk Tua scored 120.5.", BASE) == []


@pytest.mark.parametrize("text", ["A primetime stinker.", "Monday night sealed it.", "He tore his ACL.", "Their backup quarterback came in.", "A game-winning drive.", "He's a keeper."])
def test_invented_specifics_are_caught(text):
    assert unsupported_claims(text, facts()), text


def test_pings_links_and_placeholders_are_stripped():
    out = sanitize("@everyone see [this](https://evil.example/phish) and https://evil.example/x or discord.gg/abcdef <@123456> mail a@b.com {{SECRET}} ![x](https://e.com/i.png)")
    for bad in ("@everyone", "evil.example", "discord.gg", "<@", "a@b.com", "{{SECRET}}", "!["):
        assert bad not in out
    assert "everyone" in out and "this" in out
    assert "{{STANDINGS_TABLE}}" in sanitize("x\n{{STANDINGS_TABLE}}")


def test_a_post_wrapped_in_a_code_fence_is_unwrapped_and_bold_is_capped():
    out = sanitize("```\n# Recap\nHello **a** **b** **c** **d** **e** **f** **g** **h**\n```")
    assert out.startswith("# Recap") and out.count("**") == 12


def test_finalize_cuts_sentences_that_still_break_a_rule():
    f = facts(dynasty=False)
    text = "# Recap\nHawk Tua won 120.5. Puka Nacua is worth 5,000 in trade value. ThugJug should rebuild.\n- My team Ethical Ball is 1-5\n- Fine bullet."
    out = finalize(text, f)
    assert "worth" not in out and "rebuild" not in out and "My team" not in out and "Hawk Tua won 120.5." in out and "- Fine bullet." in out
    assert "- \n" not in out


def test_personal_briefings_may_talk_about_values_and_your_team():
    f = {"report": "personal", "league": {"sport": "nfl", "dynasty": True}, "standings": []}
    assert not guard_problems("Your team is thin at RB; Jeanty is worth 6,000 by value.", f)
    assert guard_problems("The data says you are thin.", f)


def test_tables_survive_hostile_names_and_never_round_up_certainty():
    from fantasybot.writer.tables import _width, standings_table, scoreboard_table, render_tables

    rows = [{"rank": 1, "team": "```evil```", "owner": "o", "record": "5-1", "points_for": 100.0, "power_rank": 1, "playoff_pct": 99.9},
            {"rank": 2, "team": "\U0001f525\U0001f525 Fire Squad Supreme", "owner": "o", "record": "4-2", "points_for": 90.0, "power_rank": 2, "playoff_pct": 0.1},
            {"rank": 3, "team": "Cats", "owner": "o", "record": "3-3", "points_for": 80.0, "power_rank": 3, "playoff_pct": 50.0, "playoff_status": "clinched"},
            {"rank": 4, "team": "Dogs", "owner": "o", "record": "1-5", "points_for": 70.0, "power_rank": 4, "playoff_pct": 0.0, "playoff_status": "eliminated"}]
    table = standings_table({"standings": rows})
    assert table.count("```") == 2
    assert ">99%" in table and "<1%" in table and "100%" not in table
    assert "✓" in table and "✗" in table
    body = table.split("\n")[1:-1]
    assert max(_width(line) for line in body) <= 38
    games = [{"home": {"team": "A very long losing team name here", "score": 90.0}, "away": {"team": "Cats", "score": 100.0}, "winner": "away"}]
    assert "…" in scoreboard_table({"games": games})
    assert "{{SECRET}}" not in render_tables("x\n{{SECRET}}", {"standings": rows, "league": {}})


def test_ties_are_not_the_closest_game_and_trades_are_not_drops():
    from fantasybot.analysis.weekly import awards, move_impact
    from fantasybot.models import Matchup, PlayerLine, Side, Team, Transaction

    teams = {str(i): Team(str(i), n, "o") for i, n in enumerate(["Aces", "Bees", "Cats", "Dogs"], 1)}
    games = [Matchup(week=1, home=Side(team_id="1", score=100.0), away=Side(team_id="2", score=100.0)),
             Matchup(week=1, home=Side(team_id="3", score=110.0), away=Side(team_id="4", score=90.0))]
    out = awards(games, teams, {})
    assert out["closest_game"]["winner"] == "Cats" and out["biggest_blowout"]["winner"] == "Cats"
    where = Matchup(week=1, home=Side(team_id="2", score=1.0, lineup=[PlayerLine(name="Star", position="RB", points=20.0)]), away=Side(team_id="1", score=1.0))
    trade = Transaction(kind="trade", team_ids=["1", "2"], drops=[("Star", "1")], adds=[("Star", "2")])
    moves = move_impact([trade], [where], teams)
    assert moves and all("dropped" not in m["move"] for m in moves) and any("traded away Star" in m["move"] for m in moves)


def test_a_basketball_week_still_in_play_is_not_recapped_or_counted():
    from fantasybot.analysis.weekly import played
    from fantasybot.models import LeagueInfo, Matchup, Side
    from fantasybot.season import default_week

    info = LeagueInfo(name="L", platform="espn", sport="nba", season=2027, current_week=3, reg_season_weeks=20, playoff_teams=6, scoring="points")
    done = [Matchup(week=2, home=Side(team_id="1", score=300.0), away=Side(team_id="2", score=280.0))]
    live = [Matchup(week=3, home=Side(team_id="1", score=120.0), away=Side(team_id="2", score=90.0), final=False)]
    assert default_week("recap", info, done + live) == 2
    assert played(done + live, 3) == done
    finished = [Matchup(week=3, home=Side(team_id="1", score=320.0), away=Side(team_id="2", score=290.0))]
    assert default_week("recap", info, done + finished) == 3


def test_private_briefings_and_unsent_posts_never_reach_the_league_writer(tmp_path):
    from fantasybot.history import HistoryStore

    store = HistoryStore(tmp_path)
    base = {"league": "L", "season": 2026, "facts": {"standings": []}}
    store.save({**base, "report": "recap", "week": 1, "label": "week01-recap", "message": "SENT recap", "writer": "claude", "posted_at": "t"})
    store.save({**base, "report": "personal", "week": 1, "label": "week01-personal", "message": "PRIVATE briefing Ethical Ball worth 5000", "writer": "claude", "posted_at": "t"})
    store.save({**base, "report": "recap", "week": 2, "label": "week02-recap", "message": "UNSENT test post", "writer": "claude"})
    store.save({**base, "report": "recap", "week": 3, "label": "week03-recap", "message": "TEMPLATE post", "writer": "template", "posted_at": "t"})
    ctx = store.context("L", 2026, "recap", 4, 5)
    shown = " ".join(p["text"] for p in ctx.get("previous_posts", []))
    assert "SENT recap" in shown and "PRIVATE" not in shown and "UNSENT" not in shown and "TEMPLATE" not in shown


def test_template_fallback_is_clean_and_pretty():
    from fantasybot.writer.fallback import write_fallback

    facts = {"report": "recap", "league": {"name": "L", "week": 3, "historical": True, "sport": "nfl", "dynasty": False}, "games": [], "standings": [],
             "injured_starters": [{"player": "X", "status": "DAY_TO_DAY", "team": "Aces"}]}
    out = write_fallback(facts)
    assert "—" not in out and "DAY_TO_DAY" not in out and "day to day" in out and "Throwback" in out and "## Results" not in out


def test_personal_briefing_facts_carry_the_dynasty_flag(monkeypatch):
    from fantasybot import personal

    assert "dynasty=bool(dynasty)" in __import__("inspect").getsource(personal.personal_facts)


def test_streaks_are_judged_per_clause_and_tables_are_ignored():
    f = facts()
    assert unsupported_claims("Big D has lost two straight, BearsFan27 has lost two straight.", f) == []
    assert unsupported_claims("Big D has lost two straight, BearsFan27 has lost five straight.", f)
    assert unsupported_claims("Hawk Tua (5-1, won 3 straight) faces Ethical Ball (1-5, lost 5 straight), a mismatch.", f) == []
    assert unsupported_claims("```\nHawk Tua   4-2  vs  5-1   ThugJug\n```\nAll good here.", f) == []


def test_hyphenated_english_is_not_a_field_name():
    f = {"standings": [{"all_play": "50-20", "free_agent": 1}]}
    text = "Their all-play record is 50-20 after a free-agent pickup."
    assert field_name_leaks(text, f) == [] and key_leaks(text, f) == [] and humanize_fields(text, f) == text
    assert humanize_fields("Their all_play is 50-20.", f) == "Their all-play record is 50-20."


def test_team_names_used_as_data_keys_are_not_field_names():
    draft = {"report": "draft", "league": {"sport": "nfl", "dynasty": True},
             "draft": {"picks_by_team": {"BiggieJHutter": {"picks": []}, "ThugJug": {"picks": []}, "johnny_football": {"picks": []}}}}
    text = "BiggieJHutter and ThugJug drafted well; johnny_football did not."
    assert field_name_leaks(text, draft) == [] and key_leaks(text, draft) == []
    assert humanize_fields(text, draft) == text
    assert key_leaks("The winNowRank is high", {"x": {"winNowRank": 1}}) == ["winNowRank"]


def test_filler_adverbs_are_stripped_but_tables_are_not():
    from fantasybot.writer.checks import strip_filler

    assert strip_filler("Quietly, they won. Ty Jerome quietly put up 79.") == "They won. Ty Jerome put up 79."
    assert strip_filler("They truly are good.\n```\ntruly in a table\n```") == "They are good.\n```\ntruly in a table\n```"


def test_all_tables_fit_a_phone():
    from fantasybot.writer.tables import _width, dynasty_table, luck_table, matchups_table, scoreboard_table, standings_table

    names = ["San Antonio Spurs", "Trevor trevor lawrence Lawrence", "Welcome 2 the Loveland", "Huncho’s Henchmen", "T Etty Jr Believer", "Big Baller Club"]
    rows = [{"rank": i, "team": n, "owner": "o", "record": "10-4", "points_for": 1234.5, "power_rank": i, "power_change": 2, "playoff_pct": 54.0,
             "playoff_status": "clinched_top_seed" if i == 1 else None} for i, n in enumerate(names, 1)]
    f = {"standings": rows,
         "games": [{"home": {"team": names[0], "score": 142.6}, "away": {"team": names[1], "score": 91.2}, "winner": "home"}],
         "matchups": [{"home": {"team": names[2], "record": "10-4"}, "away": {"team": names[3], "record": "4-10"}}],
         "outlook": [{"team": n, "future_rank": i, "future_score": 90, "win_now_rank": i, "avg_age": 25.5, "pick_count": 12, "window": "🏆 Juggernaut"} for i, n in enumerate(names, 1)],
         "schedule_luck": {"teams": [{"team": n, "record": "10-4", "luck": 1.5 - i, "faced_rank": i, "ahead_rank": 7 - i} for i, n in enumerate(names, 1)]}}
    for table in (standings_table(f), scoreboard_table(f), matchups_table(f), dynasty_table(f), luck_table(f)):
        lines = table.split("\n")[1:-1]
        assert lines and max(_width(line) for line in lines) <= 40, (max(lines, key=_width), _width(max(lines, key=_width)))


def test_long_paragraphs_are_split_for_phones_but_bullets_and_tables_are_not():
    from fantasybot.writer.guards import split_long_paragraphs

    long = " ".join(f"Sentence number {i} says a few words about the week." for i in range(14))
    out = split_long_paragraphs(f"# Title\n\n{long}\n\n- {long}\n\n```\n{long}\n```")
    parts = out.split("\n\n")
    assert len(parts) >= 6 and all(len(p) < 420 for p in parts[1:5])
    assert f"- {long}" in out and f"```\n{long}\n```" in out and out.startswith("# Title")
    assert split_long_paragraphs("A short paragraph. Another one.") == "A short paragraph. Another one."


def test_abbreviations_and_initials_do_not_end_a_sentence():
    from fantasybot.writer.checks import prose_sentences
    from fantasybot.writer.guards import split_long_paragraphs

    text = "Trevor won it all. St. Brown Town faces Deebo Samuel Sr. and A.B Lucas next, led by D.J. Moore. Final line here."
    assert prose_sentences(text) == ["Trevor won it all.", "St. Brown Town faces Deebo Samuel Sr. and A.B Lucas next, led by D.J. Moore.", "Final line here."]
    long = " ".join(f"Sentence number {i} says a few words about the week." for i in range(5)) + " St. Brown Town faces Marvin Harrison Jr. next. " + \
        " ".join(f"Sentence number {i} says a few words about the week." for i in range(5, 10))
    out = split_long_paragraphs(long)
    assert "\n\n" in out and "St. Brown Town" in out and "St.\n\n" not in out and "Jr.\n\n" not in out


def test_cutting_a_first_sentence_leaves_no_leading_space():
    from fantasybot.writer.guards import cut_sentences

    text = "Intro line.\n\nBad sentence. Patriots 2 sat Aaron Jones. Third one.\n\nMiddle bad one here. Keep this."
    out = cut_sentences(text, ["Bad sentence.", "Middle bad one here."])
    assert out == "Intro line.\n\nPatriots 2 sat Aaron Jones. Third one.\n\nKeep this."


def _row(rank, team, record, power, odds, **kw):
    return {"rank": rank, "team": team, "record": record, "power_rank": power, "playoff_pct": odds, "streak": kw.pop("streak", "W1"),
            "streak_plain": kw.pop("streak_plain", "won the last game (not a streak)"), **kw}


def test_recap_story_hooks_find_the_swings_and_mismatches():
    from fantasybot.analysis.stories import recap_hooks

    rows = [_row(1, "Aces", "5-1", 1, 98.0), _row(2, "Bees", "3-3", 2, 84.0, playoff_pct_prev=60.0, playoff_pct_scores_only=75.0, playoff_pct_change=15.0),
            _row(3, "Cats", "2-4", 6, 20.0), _row(4, "Dogs", "0-6", 5, 0.5, streak="L6", streak_plain="lost 6 straight")]
    facts = {"standings": rows, "games": [{"home": {"team": "Bees"}, "away": {"team": "Cats"}, "winner": "Bees", "margin": 20.0}],
             "schedule_luck": {"luckiest": "Aces", "unluckiest": "Bees", "teams": [{"team": "Bees", "record": "3-3", "luck": -1.5, "expected_wins": 4.5, "wins": 3.0, "all_play": "9-3"}]},
             "awards": {"bad_beat": {"team": "Cats", "score": 117.0}}}
    hooks = recap_hooks(facts)
    angles = {h["angle"] for h in hooks}
    assert {"odds swing", "record vs power rank", "a streak", "the unlucky team", "the bad beat"} <= angles
    swing = next(h for h in hooks if h["angle"] == "odds swing")
    assert "rose by about 15 points" in swing["evidence"] and "won by 20.0 over Cats" in swing["evidence"]
    assert all(h["evidence"] and h["question"] for h in hooks) and "playoff_pct" not in " ".join(h["evidence"] for h in hooks)


def test_the_last_regular_season_recap_names_the_points_leader():
    from fantasybot.analysis.stories import recap_hooks

    rows = [{"rank": 1, "team": "Aces", "record": "11-3", "points_for": 1829.0, "playoff_status": "clinched_top_seed"},
            {"rank": 9, "team": "Bees ", "record": "5-9", "points_for": 1838.3, "playoff_status": "eliminated"}]
    final = {"standings": rows, "league": {"weeks_left_in_regular_season": 0, "is_playoffs": False}}
    hook = next(h for h in recap_hooks(final) if h["angle"] == "the regular season's points leader")
    assert hook["teams"] == ["Bees"] and "1838.3" in hook["evidence"] and "5-9" in hook["evidence"] and "out of the playoffs" in hook["evidence"]
    for league in ({"weeks_left_in_regular_season": 1, "is_playoffs": False}, {"weeks_left_in_regular_season": 0, "is_playoffs": True}):
        assert not any(h["angle"] == "the regular season's points leader" for h in recap_hooks({**final, "league": league}))


def test_preview_story_hooks_find_the_stakes_and_the_traps():
    from fantasybot.analysis.stories import preview_hooks

    rows = [_row(1, "Aces", "5-1", 1, 98.0, roster_strength_pct=115), _row(2, "Bees", "3-3", 4, 54.0, roster_strength_pct=112),
            _row(3, "Cats", "3-3", 5, 50.0), _row(4, "Dogs", "1-5", 11, 1.0, streak="L5")]
    side = lambda t, r, o, p, s="W1": {"team": t, "record": r, "playoff_pct": o, "power_rank": p, "streak": s}  # noqa: E731
    facts = {"standings": rows, "matchups": [{"home": side("Bees", "3-3", 54.0, 4), "away": side("Cats", "3-3", 50.0, 5)},
                                              {"home": side("Aces", "5-1", 98.0, 1), "away": side("Dogs", "1-5", 1.0, 11, "L5")}],
             "injured_starters": [{"team": "Aces", "player": "A"}, {"team": "Aces", "player": "B"}]}
    angles = {h["angle"] for h in preview_hooks(facts)}
    assert {"a must-win game", "a mismatch", "a good roster with a bad record", "the bubble"} <= angles
    mismatch = next(h for h in preview_hooks(facts) if h["angle"] == "a mismatch")
    assert "2 starters questionable for Aces" in mismatch["evidence"] or "questionable for Aces" in mismatch["evidence"]


def test_every_weekly_prompt_tells_the_writer_to_analyse_not_list():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "prompts"
    for f in [*root.glob("*/recap.md"), *root.glob("*/preview.md")]:
        text = f.read_text()
        assert "Tell the story, don't list the week" in text and "story_hooks" in text, f
        if f.name == "recap.md":
            assert "The Big Story" in text, f


def test_the_writers_own_notes_are_cut_but_football_talk_is_not():
    from fantasybot.writer.guards import guard_problems, last_resort

    facts = {"report": "recap", "league": {"sport": "nfl", "dynasty": True}, "standings": [{"team": "Team A"}]}
    leaks = ["Not quite throwback since historical flag isn't set, so just standard header.", "Per the instructions, I'll skip the injury section.",
             "Let me write this up.", "Note: no transactions this week."]
    for s in leaks:
        assert guard_problems(s, facts), s
    fine = ["Team A's lineup isn't set and the flag on the play cost them nothing.", "Team A drew a flag, then won by 3.", "Note that Team A scored 140."]
    for s in fine:
        assert not guard_problems(s, facts), s
    text = "# 🏈 Week 5 Recap\nNot quite throwback since historical flag isn't set, so just standard header.\n\nTeam A won."
    assert "throwback" not in last_resort(text, facts) and "Team A won." in last_resort(text, facts)


def test_a_football_week_with_an_early_game_is_still_this_weeks_preview():
    """Week 12 of 2026 had a Wednesday game."""
    from datetime import datetime, timezone

    from fantasybot.analysis.weekly import played
    from fantasybot.models import LeagueInfo, Matchup, Side
    from fantasybot.season import default_week, finished_weeks
    from fantasybot.weeks import nfl_games_over

    wednesday = datetime(2026, 11, 25, 23, 0, tzinfo=timezone.utc)
    assert not nfl_games_over(2026, 12, now=wednesday)
    assert not nfl_games_over(2026, 12, now=datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc))
    assert nfl_games_over(2026, 12, now=datetime(2026, 12, 1, 7, 17, tzinfo=timezone.utc))
    assert nfl_games_over(2026, 11, now=wednesday)

    info = LeagueInfo(name="L", platform="sleeper", sport="nfl", season=2026, current_week=12, reg_season_weeks=14, playoff_teams=6)
    done = [Matchup(week=11, home=Side(team_id="1", score=120.0), away=Side(team_id="2", score=100.0))]
    early = [Matchup(week=12, home=Side(team_id="1", score=14.2), away=Side(team_id="2", score=0.0), final=False)]
    assert default_week("preview", info, done + early) == 12
    assert default_week("recap", info, done + early) == 11
    assert finished_weeks(done + early, 12) == [11]
    assert played(done + early, 12) == done
    over = [Matchup(week=12, home=Side(team_id="1", score=114.2), away=Side(team_id="2", score=90.0))]
    assert default_week("preview", info, done + over) == 13


def test_the_editor_and_number_check_never_take_an_old_post_as_proof():
    from fantasybot.writer.checks import unsupported_numbers
    from fantasybot.writer.verify import build_review_request

    f = {**facts(), "history": {"previous_posts": [{"report": "week13-recap", "text": "They dropped 187.3 and the room went quiet."}],
                                "variety": {"phase": "stretch_run"}}}
    _, ask = build_review_request(f, "They dropped 187.3 again.")
    assert "the room went quiet" not in ask and "stretch_run" in ask
    assert unsupported_numbers("They dropped 187.3 again.", f) == ["187.3"]


def test_a_number_repeated_across_three_sections_is_flagged():
    from fantasybot.writer.checks import echoed_numbers

    two = "# Week 9\nTrevor is at -4.5.\n\n## Storylines\n- Trevor is the unluckiest at -4.5.\n\n## Reminders\n- -4.5 again."
    assert echoed_numbers(two) == []
    three = two + "\n\n## Luck\n```\nTrevor -4.5\n```\nTrevor sits at -4.5 and 40%."
    assert echoed_numbers(three) == ["4.5 in the opening, Storylines, Luck"]


def test_a_post_past_its_limit_is_flagged_for_a_trim():
    from fantasybot.writer.checks import overlong

    text = "# Week 9\n" + "A sentence about the week. " * 200
    assert overlong(text, 4500) and not overlong(text, None)
    assert not overlong("# Week 9\nShort.", 4500)


def test_the_style_guide_example_lines_are_never_copied():
    from pathlib import Path

    from fantasybot.writer.checks import STOCK_LINES, style_tells

    guide = (Path(__file__).resolve().parents[1] / "prompts" / "_style.md").read_text()
    assert len(STOCK_LINES.findall(guide)) == 4
    assert any("example line" in s for s in style_tells("Their D/ST needed 13 touchdowns. Faith is a virtue."))
    assert any("example line" in s for s in style_tells("3-11 is still 3-11."))
    assert not any("example line" in s for s in style_tells("3-11 and still counting the days."))


def _renamed(old, new, f=None):
    import json
    return json.loads(json.dumps(f or facts()).replace(old, new))


def test_a_player_named_like_a_banned_word_keeps_their_sentence():
    f = {**facts(), "games": [{"home": {"team": "Hawk Tua", "top_player": "Tank Bigsby (RB) 60.0"}, "away": {"team": "ThugJug"}}]}
    text = "# Week 3\n\nTank Bigsby put up 60.0 and carried Hawk Tua past ThugJug."
    assert not guard_problems(text, f) and finalize(text, f) == text


def test_a_basketball_team_with_a_football_acronym_in_its_name_is_not_cut():
    f = _renamed("BearsFan27", "NFL Rejects", facts(sport="nba"))
    text = "# Week 3\n\nHawk Tua beat NFL Rejects by 70.0."
    assert finalize(text, f) == text
    assert guard_problems("# Week 3\n\nHawk Tua plays like an NFL team.", f)


def test_a_team_named_with_underscores_is_a_name_not_a_field():
    f = _renamed("BearsFan27", "big_daddy_dan", {**facts(), "odds": {"win_pct": {"Hawk Tua": 60, "BearsFan27": 40}}})
    text = "# Week 4\n\nHawk Tua is favored over big_daddy_dan this week."
    assert not field_name_leaks(text, f) and finalize(text, f) == text


def test_filler_stripping_leaves_team_names_alone():
    f = _renamed("BearsFan27", "Truly Outrageous", _renamed("ThugJug", "the night shift"))
    text = "# Week 3\n\nHawk Tua beat Truly Outrageous by 70.0. the night shift won by 0.5."
    assert finalize(text, f) == text and not post_problems(text, f)["style"]
    assert finalize("# Week 3\n\nTruly, Hawk Tua won.", f) == "# Week 3\n\nHawk Tua won."


@pytest.mark.parametrize("text", [
    "Hawk Tua has topped 110 in two straight weeks.",  # Hawk Tua is on W3: this is about scoring, not a streak
    "ThugJug ate a cursed 0.5-point loss.",
    "Hawk Tua has scored 110 or more in weeks 1-5.",  # a range, not a 1-5 record
])
def test_true_sentences_are_not_called_contradictions(text):
    assert unsupported_claims(text, facts()) == []


def test_a_short_team_name_inside_another_word_is_not_that_team():
    f = _renamed("ThugJug", "Ice")
    assert unsupported_claims("That makes it twice now that the league leader has stayed unbeaten.", f) == []
