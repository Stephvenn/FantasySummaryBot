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
    assert optimal_points(s) == 20 + 18 + 30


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
    assert set(broken) == {"highest team score", "biggest blowout"}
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
    assert len(edge["edges"]) == 2
    assert position_edges(Matchup(week=1, home=side("1", [line("Q", "QB", 0, True, "QB")]), away=away), TEAMS) is None


def test_claim_checker_catches_wrong_streaks_and_luck():
    from fantasybot.writer.checks import unsupported_claims

    facts = {"standings": [{"team": "Aces", "streak": "W1"}, {"team": "Bees", "streak": "L3"}, {"team": "Cats", "streak": "W5"}],
             "luck": {"teams": [{"team": "Aces"}, {"team": "Cats"}, {"team": "Bees"}]}}
    text = ("Aces are riding a 3-game winning streak.\nBees have lost 3 in a row and are the unluckiest team.\n"
            "Cats are the luckiest team alive.\nCats have a 5-game win streak.")
    wrong = unsupported_claims(text, facts)
    assert len(wrong) == 2 and "Aces" in wrong[0] and "Cats" in wrong[1]
    assert unsupported_claims("Bees have lost 3 straight; Aces are the luckiest team.", facts) == []


def test_style_checker_flags_ai_tells_but_not_tables():
    from fantasybot.writer.checks import strip_em_dashes, style_tells

    bad = "Biggie H won — and it wasn't just luck, it's a robust roster. Here's the thing: they truly leverage depth."
    tells = style_tells(bad)
    joined = " ".join(tells)
    assert "dashes" in joined and "robust" in joined and "leverage" in joined and "truly" in joined and "not X" in joined and "hook" in joined
    assert style_tells("Biggie H won 119.2 to 117.8. Matthew Golden scored 22.4.\n```\nA — B robust\n```") == []
    assert strip_em_dashes("a — b\n```\nx — y\n```") == "a, b\n```\nx — y\n```"


def test_claim_checker_catches_wrong_records():
    from fantasybot.writer.checks import unsupported_claims

    facts = {"standings": [{"team": "Aces", "record": "5-1", "streak": "W5"}, {"team": "Bees", "record": "1-5", "streak": "L1"}]}
    assert len(unsupported_claims("Aces keep the unbeaten run going.", facts)) == 1
    assert len(unsupported_claims("Bees are still winless.", facts)) == 1
    assert len(unsupported_claims("Aces survive to stay perfect in October.", facts)) == 1
    assert unsupported_claims("Aces posted a perfect lineup this week.", facts) == []
    assert unsupported_claims("Aces are 5-1 and Bees are 1-5.", facts) == []


def test_claim_checker_handles_curly_apostrophes():
    from fantasybot.writer.checks import unsupported_claims

    facts = {"standings": [{"team": "Huncho’s Henchmen", "record": "2-4"}, {"team": "Ethical Ball", "record": "1-5"}],
             "luck": {"teams": [{"team": "Ethical Ball"}, {"team": "Huncho’s Henchmen"}]}}
    assert unsupported_claims("Huncho's Henchmen are the unluckiest team, and their win over Ethical Ball only got them to 2-4.", facts) == []


def _game(week, a, b, sa, sb):
    return Matchup(week=week, home=Side(team_id=a, score=sa), away=Side(team_id=b, score=sb))


def test_fraud_alert_flags_winners_with_one_of_the_three_lowest_scores():
    from fantasybot.analysis.insights import fraud_alerts

    teams = {str(i): Team(str(i), n, "o") for i, n in enumerate(["Aces", "Bees", "Cats", "Dogs", "Eels", "Foxes"], 1)}
    alert = fraud_alerts([_game(1, "1", "2", 100.0, 50.0), _game(1, "3", "4", 120.0, 130.0), _game(1, "5", "6", 110.0, 105.0)], teams)
    assert len(alert) == 1 and alert[0]["team"] == "Aces" and alert[0]["beat"] == "Bees" and alert[0]["teams_that_outscored_them"] == 4
    assert "second-lowest" in alert[0]["note"]
    third = fraud_alerts([_game(1, "1", "2", 100.0, 50.0), _game(1, "3", "4", 120.0, 130.0), _game(1, "5", "6", 110.0, 95.0)], teams)
    assert [a["team"] for a in third] == ["Aces"] and third[0]["teams_that_outscored_them"] == 3 and "third-lowest" in third[0]["note"]
    assert fraud_alerts([_game(1, "1", "2", 100.0, 50.0), _game(1, "3", "4", 90.0, 95.0), _game(1, "5", "6", 110.0, 80.0)], teams) == []
    assert fraud_alerts([_game(1, "1", "2", 100.0, 50.0)], teams) == []


def test_schedule_luck_and_strength_of_schedule():
    from fantasybot.analysis.insights import schedule_luck

    teams = {str(i): Team(str(i), n, "o") for i, n in enumerate(["Aces", "Bees", "Cats", "Dogs"], 1)}
    sched = [_game(1, "1", "2", 100.0, 90.0), _game(1, "3", "4", 120.0, 60.0),
             _game(2, "1", "3", 100.0, 110.0), _game(2, "2", "4", 95.0, 70.0),
             _game(3, "1", "4", 0.0, 0.0), _game(3, "2", "3", 0.0, 0.0)]
    sched[4].home.score = sched[4].away.score = sched[5].home.score = sched[5].away.score = 0.0
    out = schedule_luck(teams, sched, 2, 3)
    rows = {r["team"]: r for r in out["teams"]}
    assert set(rows) == {"Aces", "Bees", "Cats", "Dogs"} and out["luckiest"] == out["teams"][0]["team"]
    assert rows["Aces"]["record"] == "1-1"
    assert abs(rows["Aces"]["faced_avg"] - (92.5 + 115.0) / 2) < 0.06
    assert sorted(r["faced_rank"] for r in out["teams"]) == [1, 2, 3, 4]
    assert rows["Aces"]["ahead_avg"] is not None
    assert out["easiest_ahead"] in rows and out["toughest_ahead"] in rows

    over = schedule_luck(teams, sched, 3, 3)
    assert all(r["ahead_avg"] is None for r in over["teams"])
    assert over["easiest_ahead"] is None and over["toughest_ahead"] is None


def test_free_agent_heroes_pick_obscure_unrostered_players_who_flip_the_loss(monkeypatch):
    from fantasybot.analysis import pickups

    rows = [{"id": "g1", "pos": "WR", "week": 1, "team": "DAL", "receptions": 6, "fantasy_points": 10.0},
            {"id": "g2", "pos": "WR", "week": 1, "team": "DAL", "receptions": 8, "fantasy_points": 14.0},
            {"id": "g3", "pos": "WR", "week": 1, "team": "DAL", "receptions": 7, "fantasy_points": 9.0}]
    ros = {"g1": {"name": "Nobody Special", "draft_pick": None, "sleeper_id": "11"}, "g2": {"name": "Star Guy", "draft_pick": 5, "sleeper_id": "22"},
           "g3": {"name": "Taken Guy", "draft_pick": None, "sleeper_id": "33"}}
    monkeypatch.setattr(pickups, "weekly_stats", lambda season, cache: rows)
    monkeypatch.setattr(pickups, "week1_rosters", lambda season, cache: ros)
    loser = Side(team_id="1", score=100.0, lineup=[PlayerLine(name="Bust", position="WR", points=2.0, starter=True, slot="WR"),
                                                     PlayerLine(name="QB1", position="QB", points=98.0, starter=True, slot="QB")])
    game = Matchup(week=1, home=loser, away=Side(team_id="2", score=110.0))
    out = pickups.free_agent_heroes([game], {"1": Team("1", "Aces", "a"), "2": Team("2", "Bees", "b")}, 1, 2026, 1.0, "sleeper", {"33"}, None)
    assert len(out) == 1 and out[0]["free_agent"] == "Nobody Special" and out[0]["team"] == "Aces" and out[0]["lost_by"] == 10.0
    assert out[0]["would_have_won_by"] == 4.0 and out[0]["replaces"].startswith("Bust")


def test_luck_table_draws_every_team():
    from fantasybot.writer.tables import luck_table

    t = luck_table({"schedule_luck": {"teams": [{"team": "Aces", "record": "5-1", "luck": 1.1, "faced_rank": 6, "ahead_rank": 3},
                                                 {"team": "Bees", "record": "1-5", "luck": -1.9, "faced_rank": 2, "ahead_rank": 1}]}})
    assert "Aces" in t and "+1.1" in t and "░░░|" in t and "|██" in t and t.startswith("```") and "Nxt" in t


def test_luck_table_drops_the_next_schedule_column_once_no_games_are_left():
    from fantasybot.writer.tables import luck_table

    t = luck_table({"schedule_luck": {"teams": [{"team": "Aces", "record": "9-5", "luck": 1.1, "faced_rank": 6, "ahead_rank": None}]}})
    assert "Pst" in t and "Nxt" not in t and t.splitlines()[2].endswith(" 6")


def test_ungrounded_terms_flag_things_the_data_cannot_know():
    from fantasybot.writer.checks import ungrounded_terms, unsupported_claims

    facts = {"standings": [{"team": "Aces", "record": "5-1"}], "injured_starters": [{"player": "X", "status": "hamstring"}]}
    text = "Aces head into their bye week. A touchdown was called back. His hamstring is sore."
    assert ungrounded_terms(text, facts) == ["bye week", "touchdown"]
    assert any("bye week" in c for c in unsupported_claims(text, facts))
    assert ungrounded_terms("Plain recap of the scores.", facts) == []


def test_editor_returns_exact_edits_and_bad_ones_are_rejected():
    from fantasybot.services import fact_check
    from fantasybot.writer.verify import SEPARATOR, parse_review

    post = "# Recap\n\n## Scores\n{{SCOREBOARD_TABLE}}\n\nAces won 100-90 in the game of the week. They rode a bye week boost. Bees lost to a team that scored 90.\n\n## Wrap\nBees are 0-1 and need a win."
    edit = lambda old, new="": f"<<<<\n{old}\n====\n{new + chr(10) if new else ''}>>>>"  # noqa: E731
    raw = f"CHANGES:\n- removed the invented bye week\n- fixed the record\n{SEPARATOR}\n" + edit("They rode a bye week boost.") + "\n" + edit("Bees are 0-1", "Bees are 0-2")
    fixed = post.replace("They rode a bye week boost. ", "").replace("0-1", "0-2")
    assert parse_review(raw, post) == (["removed the invented bye week", "fixed the record"], fixed)
    assert parse_review("NO_CHANGES", post) == ([], None)
    assert parse_review("some chatter without a separator", post) == ([], None)
    assert parse_review(f"CHANGES:\n- x\n{SEPARATOR}\n" + edit("text that is not in the post", "y"), post) == ([], None)
    assert parse_review(f"CHANGES:\n- x\n{SEPARATOR}\n" + edit("{{SCOREBOARD_TABLE}}"), post) == ([], None)
    assert parse_review(f"CHANGES:\n- x\n{SEPARATOR}\n" + edit("## Wrap\n"), post) == ([], None)
    assert parse_review(f"CHANGES:\n- x\n{SEPARATOR}\n" + edit("Aces won 100-90 in the game of the week. They rode a bye week boost. Bees lost to a team that scored 90."), post) == ([], None)
    assert parse_review(f"CHANGES:\n- x\n{SEPARATOR}\n" + edit("0", "1"), post) == ([], None)

    seen = []

    def write(prompt, system=None):
        seen.append((system is not None, "Fix every one" in prompt))
        return raw

    assert fact_check(write, "L", "claude", {"standings": []}, post, "\n\nThe draft uses these numbers") == fixed and seen == [(True, True)]
    assert fact_check(lambda p, system=None: "NO_CHANGES", "L", "claude", {}, post) == post

    def broken(prompt, system=None):
        raise RuntimeError("reviewer down")

    assert fact_check(broken, "L", "claude", {}, post) == post


def test_write_message_runs_the_whole_pipeline_with_a_fake_writer(cfg, monkeypatch):
    """Writer -> style/claim retry -> fact-check -> tidy."""
    from fantasybot import services

    class Fake:
        calls = 0
        DEFAULT_MODEL = "fake"

        @staticmethod
        def write(system, user, model, temperature=None):
            Fake.calls += 1
            if "fact-checker" in system:
                return "[]"
            return "# Recap\n\n\n\nAces won 100.0 to 90.0 \u2014 a close one."

    monkeypatch.setitem(services.WRITERS, "claude", Fake)
    monkeypatch.setattr(type(cfg), "prompt_for", lambda self, lg, report, dynasty=None, facts=None: "PROMPT")
    text, used, _ = services.write_message(cfg, cfg.leagues[0], "recap", {"report": "recap", "standings": [{"rank": 1, "team": "Aces", "record": "1-0", "points_for": 100.0}], "league": {}}, ["claude"])
    assert used == "claude" and "Aces won 100.0 to 90.0, a close one." in text and "\n\n\n" not in text
    assert Fake.calls >= 2


def test_a_flagged_draft_is_fixed_by_one_editor_pass_of_edits(cfg, monkeypatch):
    from fantasybot import services
    from fantasybot.writer.verify import SEPARATOR

    draft = "# Recap\n\nAces won 100.0 to 90.0, a pivotal result for the whole league this week. Bees will want that one back."
    asks = []

    class Fake:
        DEFAULT_MODEL = "fake"

        @staticmethod
        def write(system, user, model, temperature=None):
            asks.append(user)
            if "fact-checking editor" not in system:
                return draft
            return f"CHANGES:\n- dropped a banned word\n{SEPARATOR}\n<<<<\na pivotal result\n====\na big result\n>>>>"

    monkeypatch.setitem(services.WRITERS, "claude", Fake)
    monkeypatch.setattr(type(cfg), "prompt_for", lambda self, lg, report, dynasty=None, facts=None: "PROMPT")
    facts = {"report": "recap", "standings": [{"rank": 1, "team": "Aces", "record": "1-0", "points_for": 100.0}, {"rank": 2, "team": "Bees", "record": "0-1", "points_for": 90.0}], "league": {}}
    text, used, _ = services.write_message(cfg, cfg.leagues[0], "recap", facts, ["claude"])
    assert "a big result" in text and "pivotal" not in text
    assert len(asks) == 2 and 'the word "pivotal"' in asks[1]


def test_move_analysis_gives_context_for_each_move(monkeypatch):
    """Roster moves arrive with the team's window and needs and each player's position and age, so a post can analyse them."""
    from fantasybot import dynasty_report
    from fantasybot.analysis.dynasty import Asset, TeamAssets
    from fantasybot.models import LeagueInfo, Transaction

    info = LeagueInfo(name="L", platform="sleeper", sport="nfl", season=2026, current_week=3, reg_season_weeks=14, playoff_teams=6, scoring="points",
                      starter_slots=4)
    teams = {"1": Team("1", "Aces", "a"), "2": Team("2", "Bees", "b")}
    assets = {"1": TeamAssets("1", "Aces", "a", [Asset("QB One", 5000, 5000, "QB", 28.0), Asset("WR One", 4000, 4000, "WR", 25.0)]),
              "2": TeamAssets("2", "Bees", "b", [Asset("QB Two", 5000, 5000, "QB", 30.0), Asset("RB Two", 4000, 4000, "RB", 25.0), Asset("WR Two", 4000, 4000, "WR", 26.0)])}
    monkeypatch.setattr(dynasty_report, "dynasty_assets", lambda provider, dynasty=None, source="fantasycalc": (info, teams, assets))
    monkeypatch.setattr(dynasty_report, "projections", lambda ppr, cache: [{"name": "Some Back", "pos": "RB", "age": 22.0, "rookie": True},
                                                                         {"name": "Old Back", "pos": "RB", "age": 31.0}])

    class P:
        cache = None

    txs = [Transaction(kind="waiver", team_ids=["1"], adds=[("Some Back", "1")], drops=[("Old Back", "1")], bid=12),
           Transaction(kind="free_agent", team_ids=["2"], adds=[("Kansas City D/ST", "2")], drops=[("Chicago D/ST", "2")])]
    out = dynasty_report.move_analysis(P(), txs, teams)
    assert out["defense_and_kicker_moves_skipped"] == 1 and len(out["moves"]) == 1
    side = out["moves"][0]["sides"][0]
    assert out["moves"][0]["type"] == "waiver claim" and out["moves"][0]["faab_spent"] == 12
    assert side["team"] == "Aces" and side["gets"] == [{"name": "Some Back", "position": "RB"}]
    assert "age" not in side["gives_up"][0] and "age_move" not in side
    assert isinstance(side["needs"], list) and side["fills_a_need"] == sorted(set(side["needs"]) & {"RB"})
    assert "window" not in side and "future_rank" not in side and "redraft" in out["note"]
    import dataclasses

    info_dyn = dataclasses.replace(info, dynasty=True)
    monkeypatch.setattr(dynasty_report, "dynasty_assets", lambda provider, dynasty=None, source="fantasycalc": (info_dyn, teams, assets))
    dyn = dynasty_report.move_analysis(P(), txs, teams, dynasty=True)["moves"][0]["sides"][0]
    assert "window" in dyn and "future_rank" in dyn and "roster_age" in dyn
    assert dyn["gets"] == [{"name": "Some Back", "position": "RB", "age": 22, "rookie": True}] and dyn["age_move"] == "younger"


def test_streak_check_skips_sentences_about_a_pronoun():
    from fantasybot.writer.checks import unsupported_claims

    facts = {"standings": [{"team": "Aces", "record": "5-1", "streak": "W3"}, {"team": "Bees", "record": "2-4", "streak": "L2"}]}
    assert unsupported_claims("Bees need a win. They're on a 2-game losing streak and face a 5-1 Aces team.", facts) == []
    assert len(unsupported_claims("Aces are on a 5-game win streak.", facts)) == 1


def test_prompts_follow_the_leagues_sport_and_format(tmp_path):
    from fantasybot.config import Config, LeagueConfig

    root = tmp_path / "prompts"
    for rel in ("recap.md", "nfl-dynasty/recap.md", "nfl-redraft/recap.md", "nba/recap.md", "preview.md"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(rel)
    cfg = Config.__new__(Config)
    cfg.prompt_dir = str(root)

    def lg(sport, **kw):
        out = LeagueConfig.__new__(LeagueConfig)
        out.sport, out.prompts = sport, kw
        return out

    name = lambda league, report, dynasty=None: cfg.prompt_path(league, report, dynasty).relative_to(root).as_posix()  # noqa: E731
    assert name(lg("nfl"), "recap", True) == "nfl-dynasty/recap.md"
    assert name(lg("nfl"), "recap", False) == "nfl-redraft/recap.md" and name(lg("nfl"), "recap") == "nfl-redraft/recap.md"
    assert name(lg("nba"), "recap", False) == "nba/recap.md"
    assert name(lg("mlb"), "recap", False) == "recap.md"
    assert name(lg("nfl"), "preview", True) == "preview.md"
    assert str(cfg.prompt_path(lg("nfl", recap="custom.md"), "recap", True)) == "custom.md"


def test_field_names_never_reach_readers():
    from fantasybot.writer.checks import field_name_leaks, humanize_fields, style_tells

    text = "Biggie H has a `roster_strength_pct` of 118 and a bad avg_score. Their win_now_rank is 8 and fills_a_need is true.\n```\nfaced_rank in a table stays\n```"
    assert set(field_name_leaks(text)) >= {"avg_score", "win_now_rank", "fills_a_need", "`roster_strength_pct`"}
    assert any("field names" in t for t in style_tells(text))
    clean = humanize_fields(text)
    assert "roster strength of 118" in clean and "bad average score" in clean and "win-now rank is 8" in clean and "fills a need is true" in clean
    assert "`" not in clean.split("```")[0] and "faced_rank in a table stays" in clean
    assert field_name_leaks("Plain text from johnny_football, a state-of-the-art idea") == [] and humanize_fields("johnny_football won") == "johnny_football won"
    assert style_tells("Biggie H has a high roster strength and a bad average score.") == []


def test_every_recap_prompt_asks_for_one_storyline_per_line():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "prompts"
    files = sorted(root.glob("*/recap.md"))
    assert len(files) >= 3
    for f in files:
        text = f.read_text()
        assert "own line as a bullet" in text and "Never merge storylines" in text, f


def test_last_player_needs_only_keeps_large_losses_with_absurd_stat_lines():
    from fantasybot.analysis.statline import last_player_needs, needed_line

    def game(a, b, lineup):
        return Matchup(week=1, home=Side(team_id=a[0], score=a[1], lineup=lineup), away=Side(team_id=b[0], score=b[1]))

    teams = {"1": Team("1", "Aces", "a"), "2": Team("2", "Bees", "b"), "3": Team("3", "Cats", "c"), "4": Team("4", "Dogs", "d")}
    wr = lambda pts: PlayerLine(name="Dud", position="WR", points=pts, starter=True, slot="WR")  # noqa: E731
    dst = PlayerLine(name="Hawks D", position="D/ST", points=2.0, starter=True, slot="DEF")
    close = game(("1", 100.0), ("2", 105.0), [wr(2.0)])
    plausible = game(("1", 100.0), ("2", 114.0), [wr(10.0)])
    absurd = game(("3", 90.0), ("4", 150.0), [wr(2.0), dst])
    out = last_player_needs([close, plausible, absurd], teams, 1.0)
    assert [r["team"] for r in out] == ["Cats"] and out[0]["last_player"] == "Hawks D (DEF)" and out[0]["scored"] == 2.0
    assert out[0]["lost_by"] == 60.0 and out[0]["needed_stat_line"] == "11 defensive touchdowns" and "_absurdity" not in out[0]
    assert needed_line("DEF", 20, 1.0) == "4 defensive touchdowns" and needed_line("K", 7, 1.0) == "3 field goals" and needed_line("QB", 20, 0) == "2 touchdown passes and 300 passing yards"


def test_last_player_needs_picks_three_games_each_with_a_different_position():
    from fantasybot.analysis.statline import last_player_needs

    teams = {str(i): Team(str(i), str(i), str(i)) for i in range(1, 15)}
    mk = lambda pos, slot=None: PlayerLine(name=f"{pos} guy", position=pos, points=1.0, starter=True, slot=slot or pos)  # noqa: E731
    lineups = [[mk("K"), mk("WR")], [mk("K"), mk("WR")], [mk("K"), mk("WR"), mk("RB")], [mk("K")], [mk("WR")]]
    games = [Matchup(week=1, home=Side(team_id=str(2 * i + 1), score=60.0 - i, lineup=lu), away=Side(team_id=str(2 * i + 2), score=130.0)) for i, lu in enumerate(lineups)]
    out = last_player_needs(games, teams, 1.0)
    assert [r["last_player"] for r in out] == ["WR guy (WR)", "K guy (K)", "RB guy (RB)"]
    assert len({r["team"] for r in out}) == 3


def test_schedule_ahead_uses_current_rosters_when_available_and_scoring_averages_otherwise():
    from fantasybot.analysis.insights import schedule_luck

    teams = {str(i): Team(str(i), n, "o") for i, n in enumerate(["Aces", "Bees", "Cats", "Dogs"], 1)}
    sched = [_game(1, "1", "2", 100.0, 90.0), _game(1, "3", "4", 120.0, 60.0),
             _game(2, "1", "3", 100.0, 110.0), _game(2, "2", "4", 95.0, 70.0),
             _game(3, "1", "4", 0.0, 0.0), _game(3, "2", "3", 0.0, 0.0)]
    plain = schedule_luck(teams, sched, 2, 3)
    assert plain["ahead_basis"] == "scoring average" and all("ahead_strength_pct" not in r for r in plain["teams"])
    ratio = {"1": {3: 1.0}, "2": {3: 1.0}, "3": {3: 1.0}, "4": {3: 1.5}}
    out = schedule_luck(teams, sched, 2, 3, {"ratio": ratio})
    rows = {r["team"]: r for r in out["teams"]}
    assert out["ahead_basis"] == "current rosters" and rows["Aces"]["ahead_strength_pct"] == 150 and rows["Aces"]["ahead_rank"] == 1
    assert rows["Bees"]["ahead_strength_pct"] == 100 and rows["Aces"]["faced_avg"] == 103.8
    partial = schedule_luck(teams, sched, 2, 3, {"ratio": {"4": {3: 1.5}}})
    assert partial["ahead_basis"] == "scoring average"


def test_the_season_notebook_is_cut_off_the_post_and_returned(cfg, monkeypatch):
    from fantasybot import services

    class Fake:
        DEFAULT_MODEL = "fake"

        @staticmethod
        def write(system, user, model, temperature=None):
            if "fact-checking" in system:
                return "NO_CHANGES"
            return "# Recap\n\nAces won 100.0 to 90.0.\n\n===NOTEBOOK===\nPicks:\n- (week 1) Aces over Bees, right"

    monkeypatch.setitem(services.WRITERS, "claude", Fake)
    monkeypatch.setattr(type(cfg), "prompt_for", lambda self, lg, report, dynasty=None, facts=None: "PROMPT")
    facts = {"report": "recap", "standings": [{"rank": 1, "team": "Aces", "record": "1-0", "points_for": 100.0}], "league": {}}
    text, used, notebook = services.write_message(cfg, cfg.leagues[0], "recap", facts, ["claude"])
    assert "NOTEBOOK" not in text and "Picks" not in text and "Aces won 100.0 to 90.0." in text
    assert notebook == "Picks:\n- (week 1) Aces over Bees, right"


def test_a_number_only_in_the_notebook_is_not_proof():
    from fantasybot.writer.checks import unsupported_numbers

    facts = {"standings": [{"points_for": 100.0}], "history": {"notebook": {"from": "week01-recap", "text": "- (week 1) the 187.3 heater"}}}
    assert unsupported_numbers("They dropped 187.3 again.", facts) == ["187.3"]


def _long_recap(n):
    return "# Recap\n\n{{SCOREBOARD_TABLE}}\n\n" + "\n\n".join(f"Aces won 100.0 to 90.0 in story number {i} of a long week." for i in range(n))


def _trim_writer(monkeypatch, cfg, trimmed):
    from fantasybot import services
    asks = []

    class Fake:
        DEFAULT_MODEL = "fake"

        @staticmethod
        def write(system, user, model, temperature=None):
            asks.append(user)
            if "fact-checking editor" in system:
                return "NO_CHANGES"
            return trimmed if user.startswith("This is your finished post") else _long_recap(120)

    monkeypatch.setitem(services.WRITERS, "claude", Fake)
    monkeypatch.setattr(type(cfg), "prompt_for", lambda self, lg, report, dynasty=None, facts=None: "PROMPT")
    facts = {"report": "recap", "standings": [{"rank": 1, "team": "Aces", "record": "1-0", "points_for": 100.0}], "league": {}}
    return services.write_message(cfg, cfg.leagues[0], "recap", facts, ["claude"])[0], asks


def test_an_overlong_post_is_cut_by_the_writer_and_kept_when_it_keeps_its_headings_and_tables(cfg, monkeypatch):
    text, asks = _trim_writer(monkeypatch, cfg, _long_recap(40))
    assert sum(a.startswith("This is your finished post") for a in asks) == 1
    assert "story number 39 " in text and "story number 40 " not in text


def test_a_trim_that_drops_a_table_is_thrown_away(cfg, monkeypatch):
    text, _ = _trim_writer(monkeypatch, cfg, _long_recap(40).replace("{{SCOREBOARD_TABLE}}\n\n", ""))
    assert "story number 119 " in text
