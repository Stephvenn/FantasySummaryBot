"""Saved history (no double posts, reuse instead of new AI calls, context for the AI) and API limits."""

from pathlib import Path

import pytest

from conftest import fake_routes
from fantasybot import __main__ as cli
from fantasybot.history import HistoryStore, sort_key
from fantasybot.net import Budget, BudgetExceeded, DiskCache, budget
from fantasybot.providers.sleeper import SleeperProvider

HOOK = "https://discord.com/api/webhooks/1/abc"


@pytest.fixture
def run(cli_main, monkeypatch):
    """The CLI with a webhook and AI key set, recording AI calls and Discord posts."""
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", HOOK)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-123456")
    ai_calls, posts = [], []

    def fake_write(cfg, lg, report, facts, writers):
        ai_calls.append(facts)
        return f"post for {report} {facts['league'].get('week')}", writers[0]

    monkeypatch.setattr(cli, "write_message", fake_write)
    monkeypatch.setattr(cli, "post_to_discord", lambda url, text, *a: posts.append(text))
    return cli_main, ai_calls, posts


def test_never_posts_the_same_report_twice(run):
    main, ai_calls, posts = run
    main("--report", "recap")
    main("--report", "recap")
    assert len(posts) == 1 and len(ai_calls) == 1


def test_repost_resends_saved_text_without_new_ai_call(run):
    main, ai_calls, posts = run
    main("--report", "recap")
    main("--report", "recap", "--repost")
    assert len(posts) == 2 and len(ai_calls) == 1


def test_dry_run_text_is_reused_for_the_real_post(run):
    main, ai_calls, posts = run
    main("--report", "recap", "--dry-run")
    main("--report", "recap")
    assert len(ai_calls) == 1 and posts == ["post for recap 3"]


def test_regenerate_forces_a_new_ai_call(run):
    main, ai_calls, _ = run
    main("--report", "recap", "--dry-run")
    main("--report", "recap", "--dry-run", "--regenerate")
    assert len(ai_calls) == 2


def test_backfill_skips_posted_and_feeds_history_forward(run):
    main, ai_calls, posts = run
    main("--backfill")
    assert len(posts) == 4  # draft + weeks 1-3
    week3 = ai_calls[-1]
    trends = week3["history"]["trends_by_team"]["Team 1"]
    assert trends["week"] == [1, 2] and trends["record"] == ["1-0", "1-1"]  # lost 110-111 in week 2
    assert [p["report"] for p in week3["history"]["previous_posts"]] == ["week01-recap", "week02-recap"]
    assert "history" not in ai_calls[0]  # the draft comes first, nothing before it

    main("--backfill")  # everything already posted: no AI calls, no posts
    assert len(posts) == 4 and len(ai_calls) == 4


def test_history_records_are_saved(run, tmp_path):
    main, _, _ = run
    main("--report", "recap")
    rec = HistoryStore(tmp_path / "history").load("Test League", 2026, "week03-recap")
    assert rec["posted_at"] and rec["message"] == "post for recap 3" and rec["facts"]["league"]["week"] == 3


def test_chronological_order():
    keys = [sort_key("recap", 2), sort_key("draft", None), sort_key("preview", 2), sort_key("recap", 1)]
    assert sorted(keys) == [sort_key("draft", None), sort_key("recap", 1), sort_key("preview", 2), sort_key("recap", 2)]


def test_finished_weeks_fetched_once_across_runs(tmp_path):
    routes, calls = fake_routes(), []

    def get(path):
        calls.append(path)
        return routes[path]

    for _ in range(2):  # two separate runs sharing the disk cache
        p = SleeperProvider("111", cache_dir=tmp_path / "c", get=get)
        p.schedule()
        p.transactions(3)
    assert calls.count("/league/111/matchups/1") == 1  # week 1 is finished: cached
    assert calls.count("/league/111/transactions/3") == 1
    assert calls.count("/league/111/matchups/4") == 2  # current week: always fresh


def test_budget_caps_calls():
    b = Budget({"sleeper": {"max_calls": 2, "min_interval": 0}})
    b.spend("sleeper")
    b.spend("sleeper")
    with pytest.raises(BudgetExceeded):
        b.spend("sleeper")
    assert "sleeper 2/2" in b.summary()


def test_gemini_budget_exhaustion_falls_back_to_template(sleeper, monkeypatch):
    from fantasybot.config import Config, LeagueConfig
    from fantasybot.report import build_facts

    budget.configure({"gemini": {"max_calls": 0, "min_interval": 0}})
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-123456")
    lg = LeagueConfig(name="x", platform="sleeper", league_id="111")
    cfg = Config(leagues=[lg], prompt_dir=str(Path(__file__).parents[1] / "prompts"))
    text, used = cli.write_message(cfg, lg, "recap", build_facts(sleeper, "recap"), ["gemini"])
    assert used == "template" and text.startswith("# Test League")


def test_disk_cache_expiry(tmp_path):
    c = DiskCache(tmp_path)
    c.put("k", {"a": 1})
    assert c.get("k") == {"a": 1}
    assert c.get("k", max_age=-1) is None
