"""Dynasty outlook and the trade tool, on the fake league + fake FantasyCalc values (conftest)."""

import pytest

from fantasybot.analysis.trade import evaluate_trade, find_asset, package_value, suggest_trades
from fantasybot.dynasty_report import dynasty_assets
from fantasybot.report import build_facts
from fantasybot.writer.tables import render_tables


def test_detects_dynasty_settings(sleeper):
    info = sleeper.info()
    assert info.dynasty and info.superflex and info.ppr == 0.5 and info.starter_slots == 4


def test_future_picks_follow_trades(sleeper):
    picks = sleeper.future_picks()
    team1 = [(p.season, p.round, p.original_team_id) for p in picks["1"]]
    assert (2027, 1, "4") in team1 and (2027, 1, "1") in team1  # own 1st + Team 4's
    assert not any(p.season == 2027 and p.round == 1 for p in picks["4"])
    assert {p.season for p in picks["2"]} == {2027, 2028, 2029}


def test_outlook(sleeper):
    f = build_facts(sleeper, "dynasty")
    rows = {r["team"]: r for r in f["outlook"]}
    assert rows["Team 1"]["future_rank"] == 1 and rows["Team 1"]["window"] == "🏆 Juggernaut"
    assert rows["Team 4"]["avg_age"] == 22.0 and "young_value" not in rows["Team 4"]
    # Team 4 has the worst record, so its 2027 1st (now Team 1's) is valued as an early pick.
    assert any(p.startswith("2027 1st (Early) (from Team 4)") for p in rows["Team 1"]["picks"])
    assert f["league_notes"]["top_young_players"] and not any("value" in x for x in f["league_notes"]["top_young_players"])
    assert "```" in render_tables("{{DYNASTY_TABLE}}", f)


def test_league_posts_carry_no_value_numbers(sleeper):
    """League posts may say a player is trending up or down, but never a value."""
    import json
    import re

    from fantasybot.dynasty_report import HIDDEN_VALUE_KEYS

    for facts in (build_facts(sleeper, "dynasty"), build_facts(sleeper, "recap", dynasty=True)):
        text = json.dumps(facts)
        assert not any(f'"{k}"' in text for k in HIDDEN_VALUE_KEYS)
        assert not re.search(r"value \d|: \d{3,}\"|, [+-]\d{2,}", text)
    rows = build_facts(sleeper, "dynasty")["outlook"]
    assert all(r["roster_trend_30d"] in ("trending up", "trending down", "steady") for r in rows)


def test_recap_gets_dynasty_watch_only_for_live_weeks(sleeper):
    assert "dynasty_watch" in build_facts(sleeper, "recap", dynasty=True)
    assert "dynasty_watch" not in build_facts(sleeper, "recap", week=1, dynasty=True)
    assert "dynasty_watch" not in build_facts(sleeper, "recap")


def test_package_value_favors_consolidation():
    from fantasybot.analysis.dynasty import Asset

    two_halves = [Asset("A", 5000, position="RB"), Asset("B", 5000, position="WR")]
    assert package_value(two_halves) == package_value([Asset("Stud", 9000, position="RB")])  # 5000 + 0.8 * 5000


def test_find_asset_fuzzy(sleeper):
    _, _, assets = dynasty_assets(sleeper)
    t1 = assets["1"]
    assert find_asset(t1, "player 10").label == "Player 10"
    assert find_asset(t1, "2027 1st").label.startswith("2027 1st (Early)")  # the better of two 2027 1sts
    with pytest.raises(LookupError):
        find_asset(t1, "Nobody Special")


def test_evaluate_trade_from_your_side(sleeper):
    info, _, assets = dynasty_assets(sleeper)
    r = evaluate_trade(assets, "Team 1", ["Player 10"], "Team 4", ["Player 40", "Player 41"], info.starter_slots)
    assert r["you"] == "Team 1" and r["partner"] == "Team 4"
    assert r["fairness"]["verdict"] == "clearly favors Team 4" and r["fairness"]["your_edge"].startswith("-")
    assert r["your_side"]["sends"][0].startswith("Player 10") and len(r["their_side"]["sends"]) == 2
    assert r["your_side"]["after"]["future_rank"] >= r["your_side"]["before"]["future_rank"]
    assert "Team 4" in r["counter_material"]


def test_suggest_trades_are_fair(sleeper):
    info, _, assets = dynasty_assets(sleeper)
    ideas = suggest_trades(assets, "Team 2", info.starter_slots)
    assert ideas and all(abs(int(i["edge_for_you"].rstrip("%"))) <= 8 for i in ideas)


def test_trade_cli(cli_main, sleeper, monkeypatch, capsys):
    from fantasybot import trade

    monkeypatch.setattr(trade, "make_provider", lambda lg: sleeper)
    trade.main(["--config", "config.yaml", "--team", "Team 1", "--with", "Team 2", "--give", "player 12", "--get", "player 22", "--no-llm"])
    out = capsys.readouterr().out
    assert "Fairness (dynasty value)" in out and "Team 1" in out and "Team 2" in out
