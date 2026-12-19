"""Leagues must never be mixed up: webhooks, secret names, history folders, and saved records."""

import json
from types import SimpleNamespace

import pytest

from fantasybot import __main__ as cli
from fantasybot.config import load_config
from fantasybot.history import HistoryStore


def make(tmp_path, monkeypatch, leagues):
    monkeypatch.chdir(tmp_path)
    for k in list(__import__("os").environ):
        if k.startswith("DISCORD_WEBHOOK"):
            monkeypatch.delenv(k)
    body = "leagues:\n" + "".join(f"  - name: {n}\n    platform: {p}\n    league_id: '{i}'\n    sport: {s}\n" for n, p, i, s in leagues)
    (tmp_path / "config.yaml").write_text(body)
    return load_config("config.yaml")


TWO = [("Alpha League", "sleeper", "1", "nfl"), ("Beta League", "espn", "2", "nfl")]


def test_a_league_without_its_own_webhook_never_posts_to_the_shared_one(tmp_path, monkeypatch):
    cfg = make(tmp_path, monkeypatch, TWO)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/9/shared")
    monkeypatch.setenv("DISCORD_WEBHOOK_ALPHA_LEAGUE", "https://discord.com/api/webhooks/1/alpha")
    monkeypatch.setenv("DISCORD_WEBHOOK_BETA_LEAGUE", "")
    alpha, beta = cfg.leagues
    assert alpha.webhook_url("recap").endswith("/alpha")
    assert beta.webhook_url("recap") is None
    with pytest.raises(cli.DiscordError, match="each league needs its own webhook"):
        cli.check_webhook(beta, SimpleNamespace(dry_run=False, out_dir=None, write_only=False, review_only=False, test=False), "recap")


def test_a_single_league_may_still_use_the_shared_webhook(tmp_path, monkeypatch):
    cfg = make(tmp_path, monkeypatch, TWO[:1])
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/9/shared")
    assert cfg.leagues[0].webhook_url("recap").endswith("/shared")


def test_test_and_personal_posts_never_use_a_league_webhook(tmp_path, monkeypatch):
    cfg = make(tmp_path, monkeypatch, TWO)
    monkeypatch.setenv("DISCORD_WEBHOOK_ALPHA_LEAGUE", "https://discord.com/api/webhooks/1/alpha")
    monkeypatch.setenv("DISCORD_WEBHOOK_PERSONAL", "https://discord.com/api/webhooks/7/mine")
    monkeypatch.setenv("FANTASYBOT_TEST", "1")
    assert cfg.leagues[0].webhook_url("recap").endswith("/mine")
    assert cfg.leagues[0].webhook_url("personal").endswith("/mine")


@pytest.mark.parametrize("bad", ["Personal", "Test", "Personal Alpha", "URL"])
def test_config_rejects_league_names_that_collide_with_private_secrets(tmp_path, monkeypatch, bad):
    with pytest.raises(SystemExit, match="reserved"):
        make(tmp_path, monkeypatch, [(bad, "sleeper", "1", "nfl")])


def test_config_rejects_two_leagues_that_look_alike(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="secret name"):
        make(tmp_path, monkeypatch, [("My League", "sleeper", "1", "nfl"), ("my-league", "sleeper", "2", "nfl")])
    with pytest.raises(SystemExit, match="same league"):
        make(tmp_path, monkeypatch, [("One", "sleeper", "1", "nfl"), ("Two", "sleeper", "1", "nfl")])


def test_history_folder_is_bound_to_the_league_itself(tmp_path, monkeypatch):
    cfg = make(tmp_path, monkeypatch, TWO)
    store = HistoryStore(tmp_path / "history")
    store.bind(cfg.leagues[0])
    store.bind(cfg.leagues[0])
    renamed = SimpleNamespace(name="Alpha League", platform="sleeper", sport="nfl", league_id="999")
    with pytest.raises(RuntimeError, match="different league"):
        store.bind(renamed)


def test_a_renewed_league_keeps_its_history_only_when_the_platform_links_the_two(tmp_path, monkeypatch):
    cfg = make(tmp_path, monkeypatch, TWO)
    store = HistoryStore(tmp_path / "history")
    store.bind(cfg.leagues[0])
    stranger = SimpleNamespace(name="Alpha League", platform="sleeper", sport="nfl", league_id="999")
    with pytest.raises(RuntimeError, match="different league"):
        store.bind(stranger, lambda: ["555"])
    renewed = SimpleNamespace(name="Alpha League", platform="sleeper", sport="nfl", league_id="2027")
    store.bind(renewed, lambda: [cfg.leagues[0].league_id])
    store.bind(renewed)
    with pytest.raises(RuntimeError, match="different league"):
        store.bind(cfg.leagues[0])


def test_one_leagues_history_never_feeds_anothers_context(tmp_path, monkeypatch):
    store = HistoryStore(tmp_path / "history")

    def rec(league, team):
        return {"league": league, "season": 2026, "report": "recap", "week": 1, "label": "week01-recap", "posted_at": "x", "message": f"{team} won",
                "facts": {"standings": [{"team": team, "record": "1-0", "rank": 1, "power_rank": 1, "playoff_pct": 50}]}, "writer": "claude"}

    store.save(rec("Alpha League", "Alpha Team"))
    store.save(rec("Beta League", "Beta Team"))
    ctx = json.dumps(store.context("Alpha League", 2026, "preview", 2, 2))
    assert "Alpha Team" in ctx and "Beta" not in ctx
    assert all(r["league"] == "Beta League" for r in store.records("Beta League", 2026))


def test_each_league_posts_to_its_own_channel(tmp_path, monkeypatch):
    cfg = make(tmp_path, monkeypatch, TWO)
    monkeypatch.setenv("DISCORD_WEBHOOK_ALPHA_LEAGUE", "https://discord.com/api/webhooks/1/alpha")
    monkeypatch.setenv("DISCORD_WEBHOOK_BETA_LEAGUE", "https://discord.com/api/webhooks/2/beta")
    sent = []
    monkeypatch.setattr(cli, "post_to_discord", lambda url, text, *a, **kw: sent.append((url, text)))
    store = HistoryStore(tmp_path / "history")
    args = SimpleNamespace(test=False)
    for lg in cfg.leagues:
        record = {"league": lg.name, "season": 2026, "label": "week01-recap", "message": f"hello {lg.name}", "report": "recap", "week": 1}
        cli.send_saved(cfg, lg, "recap", "week01-recap", record, args, store)
    assert sent == [("https://discord.com/api/webhooks/1/alpha", "hello Alpha League"), ("https://discord.com/api/webhooks/2/beta", "hello Beta League")]


def test_parallel_writes_give_each_league_its_own_process(tmp_path, monkeypatch):
    import subprocess

    from fantasybot.__main__ import main

    body = "leagues:\n" + "".join(f"  - name: {n}\n    platform: sleeper\n    league_id: '{i}'\n    reports: [recap]\n" for n, i in (("One", 1), ("Two", 2), ("Three", 3)))
    body += "  - name: Hoops\n    platform: sleeper\n    league_id: '4'\n    reports: [preview]\n"
    (tmp_path / "config.yaml").write_text(body)
    started = []

    class Child:
        def __init__(self, cmd, env):
            started.append(cmd)
            self.code = 1 if "Two" in cmd else 0

        def wait(self):
            return self.code

    monkeypatch.setattr(subprocess, "Popen", Child)
    with pytest.raises(SystemExit) as done:
        main(["--config", str(tmp_path / "config.yaml"), "--league", "all", "--report", "recap", "--write-only", "--parallel"])
    assert done.value.code == 1
    assert [cmd[cmd.index("--league") + 1] for cmd in started] == ["One", "Two", "Three"]
    assert all(cmd.count("--league") == 1 and "--parallel" not in cmd and "--write-only" in cmd for cmd in started)


def private_config(tmp_path, monkeypatch, in_config="", file=None, env=None):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LEAGUE_PRIVATE", raising=False)
    body = "".join(f"  - name: {n}\n    platform: sleeper\n    league_id: '{i}'\n{in_config if n == 'Alpha League' else ''}" for n, i in (("Alpha League", "1"), ("Beta League", "2")))
    (tmp_path / "config.yaml").write_text("leagues:\n" + body)
    if file:
        (tmp_path / "private.yaml").write_text(file)
    if env:
        monkeypatch.setenv("LEAGUE_PRIVATE", env)
    return load_config("config.yaml")


def test_each_league_gets_only_its_own_private_pickem(tmp_path, monkeypatch):
    cfg = private_config(tmp_path, monkeypatch, file='Alpha League:\n  pickem:\n    "111": 1\nBeta League:\n  pickem:\n    "222": 2\n')
    assert [lg.pickem for lg in cfg.leagues] == [{"111": "1"}, {"222": "2"}]


def test_a_league_with_no_private_entry_has_no_pickem(tmp_path, monkeypatch):
    cfg = private_config(tmp_path, monkeypatch, file='Alpha League:\n  pickem:\n    "111": 1\n')
    assert cfg.leagues[1].pickem == {}


def test_the_secret_wins_over_the_file(tmp_path, monkeypatch):
    cfg = private_config(tmp_path, monkeypatch, file='Alpha League:\n  pickem:\n    "111": 1\n', env='Alpha League:\n  pickem:\n    "999": 5\n')
    assert cfg.leagues[0].pickem == {"999": "5"}


@pytest.mark.parametrize("text, message", [
    ('Gamma League:\n  pickem:\n    "1": 1\n', "not a league"),
    ('alpha league:\n  pickem:\n    "1": 1\n', "not a league"),
    ('Alpha League:\n  context: hi\n', "may only set pickem"),
    ('Alpha League:\n  nope: 1\n', "may only set pickem"),
])
def test_bad_private_settings_are_refused(tmp_path, monkeypatch, text, message):
    with pytest.raises(SystemExit, match=message):
        private_config(tmp_path, monkeypatch, env=text)


def test_a_pickem_in_both_places_is_refused(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="Keep it in one place"):
        private_config(tmp_path, monkeypatch, in_config='    pickem:\n      "1": 1\n', file='Alpha League:\n  pickem:\n    "2": 2\n')


def test_a_pickem_in_config_alone_still_works(tmp_path, monkeypatch):
    assert private_config(tmp_path, monkeypatch, in_config='    pickem:\n      "1": 1\n').leagues[0].pickem == {"1": "1"}
