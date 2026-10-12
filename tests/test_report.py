import json

from fantasybot.analysis.power import all_play
from fantasybot.report import build_facts, default_week, past_weeks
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
    json.dumps(f)  # must be serializable for the LLM


def test_backfilled_week_uses_records_as_of_that_week(sleeper):
    f = build_facts(sleeper, "recap", week=1)
    assert f["league"]["historical"] is True
    records = {s["team"]: s["record"] for s in f["standings"]}
    assert records == {"Team 1": "1-0", "Team 2": "0-1", "Team 3": "0-1", "Team 4": "1-0"}
    assert "injured_starters" not in f  # today's injuries would leak into the past
    assert "reminders" not in f


def test_playoff_odds_sum(sleeper):
    f = build_facts(sleeper, "recap")
    total = sum(r["playoff_pct"] for r in f["playoff_odds"])
    assert abs(total - 200) < 0.5  # 2 playoff spots
    assert all(0 <= r["playoff_pct"] <= 100 for r in f["playoff_odds"])


def test_all_play(sleeper):
    ap = all_play(sleeper.schedule(), 3)
    assert ap["1"] == (7, 2)  # lost to 130 (wk 1) and 111 (wk 2)


def test_preview(sleeper):
    f = build_facts(sleeper, "preview", reminders=["Set lineups"])
    assert f["league"]["week"] == 4
    assert f["matchups"][0]["home"]["record"] == "2-1"
    assert f["reminders"] == ["Set lineups"]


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
