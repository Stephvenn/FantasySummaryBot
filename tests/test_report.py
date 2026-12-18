import json

import pytest

from fantasybot.analysis.power import all_play
from fantasybot.report import build_facts
from fantasybot.season import default_week, past_weeks
from fantasybot.writer.fallback import write_fallback


def test_default_weeks(sleeper):
    info, sched = sleeper.info(), sleeper.schedule()
    assert default_week("recap", info, sched) == 3
    assert default_week("preview", info, sched) == 4
    assert past_weeks(info, sched) == [1, 2, 3]


def test_live_recap(sleeper):
    f = build_facts(sleeper, "recap")
    assert f["league"]["week"] == 3 and "historical" not in f["league"]
    assert f["awards"]["high_score"] == {"team": "Team 1", "score": 140.0}
    assert f["awards"]["closest_game"]["margin"] == 0.5
    assert f["transactions"] == ["Team 1 added Player 12, dropped Player 32 ($17 FAAB)"]
    assert f["injured_starters"][0]["player"] == "Player 20"
    assert len(f["next_week_matchups"]) == 2
    json.dumps(f)


def test_preview_story_hooks_see_the_injured_starters(sleeper, monkeypatch):
    seen = []
    monkeypatch.setattr("fantasybot.report.preview_hooks", lambda facts: seen.append(facts.get("injured_starters")) or [])
    build_facts(sleeper, "preview")
    assert seen and seen[0], "the hooks were built before the injury list"


def test_backfilled_week_uses_records_as_of_that_week(sleeper):
    f = build_facts(sleeper, "recap", week=1)
    assert f["league"]["historical"] is True
    records = {s["team"]: s["record"] for s in f["standings"]}
    assert records == {"Team 1": "1-0", "Team 2": "0-1", "Team 3": "0-1", "Team 4": "1-0"}
    assert "injured_starters" not in f
    assert "reminders" not in f


def test_playoff_odds_sum(sleeper):
    f = build_facts(sleeper, "recap")
    total = sum(r["playoff_pct"] for r in f["standings"])
    assert abs(total - 200) < 0.5
    assert all(0 <= r["playoff_pct"] <= 100 for r in f["standings"])


def test_standings_show_movement(sleeper):
    rows = {r["team"]: r for r in build_facts(sleeper, "recap")["standings"]}
    assert [rows[f"Team {n}"]["standing_move"] for n in (1, 2, 3, 4)] == [
        "no change in standings", "up 1 in standings", "up 1 in standings", "down 2 in standings"]


def test_all_play(sleeper):
    ap = all_play(sleeper.schedule(), 3)
    assert ap["1"] == (7, 2)


def test_preview(sleeper):
    f = build_facts(sleeper, "preview", reminders=["Set lineups"])
    assert f["league"]["week"] == 4
    assert f["matchups"][0]["home"]["record"] == "2-1"
    assert f["reminders"] == ["Set lineups"]


def test_a_rematch_lists_the_earlier_meeting(sleeper):
    games = {frozenset((g["home"]["team"], g["away"]["team"])): g for g in build_facts(sleeper, "preview")["matchups"]}
    assert games[frozenset(("Team 1", "Team 2"))]["earlier_meetings"] == [{"week": 1, "result": "Team 1 beat Team 2 120.5 to 100.0"}]
    assert games[frozenset(("Team 3", "Team 4"))]["earlier_meetings"] == [{"week": 1, "result": "Team 4 beat Team 3 130.0 to 90.0"}]
    recap = build_facts(sleeper, "recap", week=3)
    assert all(g.get("earlier_meetings") for g in recap["next_week_matchups"])


def test_draft_report(sleeper):
    f = build_facts(sleeper, "draft")
    d = f["draft"]
    assert d["total_picks"] == 8 and len(d["first_round"]) == 4
    assert d["positional_runs"] == ["8 straight RBs starting at pick #1"]
    assert all(s.startswith("R") for s in d["picks_by_team"]["Team 1"]["picks"])


def test_fallback_renders(sleeper):
    for report, kw in (("recap", {}), ("preview", {}), ("draft", {}), ("recap", {"week": 1})):
        text = write_fallback(build_facts(sleeper, report, **kw))
        assert text.startswith("# Test League")


def test_tables_fill_placeholders_and_fit_on_a_phone(sleeper):
    from fantasybot.writer.tables import render_tables

    facts = build_facts(sleeper, "recap")
    text = render_tables("Intro\n{{SCOREBOARD_TABLE}}\nMore", facts)
    import re

    assert "{{" not in text and re.search(r"Team 1\s+140\.0 - 70\.0", text)
    assert "## 📊 Standings" in text
    table_lines = [l for l in text.splitlines() if l and not l.startswith(("#", "Intro", "More", "```"))]
    assert max(map(len, table_lines)) <= 38


def test_banter_facts():
    from fantasybot.analysis.weekly import lineup_blunders, move_impact, swing_factors
    from fantasybot.models import Matchup, PlayerLine, Side, Team, Transaction

    teams = {i: Team(id=i, name=f"T{i}", owner="o") for i in ("1", "2")}
    win = Side("1", 100.0, lineup=[PlayerLine("Star", "WR", points=40.0), PlayerLine("Pickup", "RB", points=12.0)])
    lose = Side("2", 96.0, lineup=[
        PlayerLine("Dud", "RB", points=2.0, projected=15.0),
        PlayerLine("Benchwarmer", "RB", points=20.0, starter=False),
        PlayerLine("Dropped Guy", "WR", points=9.0),
    ])
    games = [Matchup(week=3, home=win, away=lose)]

    blunder = lineup_blunders(games, teams)[0]
    assert blunder["team"] == "T2" and blunder["points_left"] == 18.0 and blunder["cost_them_the_game"]

    swing = swing_factors(games, teams)[0]
    assert swing["carried_by"].startswith("Star (40.0)")
    assert "Benchwarmer" in swing["loser_would_have_won_by_starting"]
    assert swing["loser_sunk_by"].startswith("Dud scored 2.0 vs 15.0")

    tx = Transaction(kind="waiver", team_ids=["1", "1"], adds=[("Pickup", "1")], drops=[("Dropped Guy", "1")])
    impact = move_impact([tx], games, teams)
    assert {i["move"] for i in impact} == {"added Pickup", "dropped Dropped Guy"}
    assert any("for T2" in i["result"] for i in impact)


def test_a_settled_team_shows_no_playoff_odds(sleeper, monkeypatch):
    from fantasybot import report

    real = report.clinch_status
    monkeypatch.setattr(report, "clinch_status", lambda info, table, schedule, through: {**real(info, table, schedule, through), "1": "clinched", "2": "eliminated"})
    f = build_facts(sleeper, "preview")
    rows = {r["team"]: r for r in f["standings"]}
    assert "playoff_pct" not in rows["Team 1"] and "top_seed_pct" in rows["Team 1"]
    assert "playoff_pct" not in rows["Team 2"] and "top_seed_pct" not in rows["Team 2"]
    assert "playoff_pct" in rows["Team 3"]
    sides = [s for g in f["matchups"] for s in (g["home"], g["away"]) if s["team"] in ("Team 1", "Team 2")]
    assert sides and all("playoff_pct" not in s for s in sides)


def _boom(*args, **kwargs):
    raise RuntimeError("boom")


@pytest.mark.parametrize("report, name, key", [
    ("recap", "awards", "awards"),
    ("recap", "swing_factors", "what_decided_each_game"),
    ("recap", "lineup_blunders", "lineup_blunders"),
    ("recap", "schedule_luck", "schedule_luck"),
    ("recap", "last_player_needs", "last_player_needs"),
    ("recap", "move_impact", "roster_move_impact"),
    ("recap", "injured_starters", "injured_starters"),
    ("recap", "recap_hooks", "story_hooks"),
    ("preview", "game_odds", None),
    ("preview", "upset_watch", "upset_watch"),
    ("preview", "dark_horses", "dark_horses"),
    ("preview", "injured_starters", "injured_starters"),
    ("preview", "preview_hooks", "story_hooks"),
])
def test_a_broken_optional_section_is_left_out_and_logged(sleeper, monkeypatch, capsys, report, name, key):
    expected = build_facts(sleeper, report)
    monkeypatch.setattr(f"fantasybot.report.{name}", _boom)
    facts = build_facts(sleeper, report)
    assert key is None or key in expected
    assert key not in facts
    left = {key, "story_hooks"}
    assert {k: v for k, v in facts.items() if k not in left} == {k: v for k, v in expected.items() if k not in left}
    assert "unavailable: RuntimeError: boom" in capsys.readouterr().err
    json.dumps(facts)


def test_the_log_line_names_the_section_and_hides_secrets(sleeper, monkeypatch, capsys):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.test/hook/s3cretvalue")

    def leak(*args, **kwargs):
        raise RuntimeError("failed at https://example.test/hook/s3cretvalue")
    monkeypatch.setattr("fantasybot.report.awards", leak)
    build_facts(sleeper, "recap")
    err = capsys.readouterr().err
    assert "[awards] unavailable: RuntimeError: failed at ***" in err
    assert "s3cretvalue" not in err


@pytest.mark.parametrize("report, name", [
    ("recap", "game_summaries"),
    ("recap", "_describe"),
    ("recap", "_standings"),
    ("preview", "_upcoming"),
    ("preview", "_describe"),
    ("preview", "league_facts"),
])
def test_a_broken_core_section_still_raises(sleeper, monkeypatch, report, name):
    monkeypatch.setattr(f"fantasybot.report.{name}", _boom)
    with pytest.raises(RuntimeError, match="boom"):
        build_facts(sleeper, report)
