"""Rate-limit and security behavior."""

from types import SimpleNamespace as NS

import pytest
import requests

from fantasybot import __main__ as cli
from fantasybot.delivery import discord
from fantasybot.writer import gemini

HOOK = "https://discord.com/api/webhooks/123456/SECRET-token_abc"


class FakeResp:
    def __init__(self, status, json_body=None, headers=None):
        self.status_code = status
        self._json = json_body
        self.headers = headers or {}

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


@pytest.fixture
def posts(monkeypatch):
    calls, queue = [], []

    def fake_post(url, json, timeout):
        calls.append(json)
        return queue.pop(0) if queue else FakeResp(204)

    monkeypatch.setattr(discord.requests, "post", fake_post)
    monkeypatch.setattr(discord, "_last_post", 0.0)
    return calls, queue


@pytest.mark.parametrize("url", [
    "https://evil.com/api/webhooks/1/x",
    "http://discord.com/api/webhooks/1/x",
    "https://discord.com.evil.com/api/webhooks/1/x",
    "https://discord.com/api/webhooks/1/x?redirect=https://evil.com",
])
def test_rejects_non_discord_urls(url):
    with pytest.raises(discord.DiscordError):
        discord.validate_webhook(url)


def test_accepts_real_webhook_formats():
    discord.validate_webhook(HOOK)
    discord.validate_webhook("https://discordapp.com/api/webhooks/1/abc-DEF_1")
    discord.validate_webhook("https://ptb.discord.com/api/v10/webhooks/1/abc")


def test_mentions_disabled_and_messages_capped(posts):
    calls, _ = posts
    discord.post_to_discord(HOOK, "\n\n".join(["@everyone " + "x" * 1900] * 20), sleep=lambda s: None)
    assert len(calls) == discord.MAX_MESSAGES
    assert all(c["allowed_mentions"] == {"parse": []} for c in calls)
    assert calls[-1]["content"].endswith("*(post truncated)*")


def test_429_retries_including_html_body(posts):
    calls, queue = posts
    queue += [FakeResp(429, None, {"Retry-After": "2"}), FakeResp(429, {"retry_after": 1.5}), FakeResp(204)]
    sleeps = []
    discord.post_to_discord(HOOK, "hello", sleep=sleeps.append)
    assert len(calls) == 3 and 2.5 in sleeps and 2.0 in sleeps


def test_honors_ratelimit_headers(posts):
    _, queue = posts
    queue.append(FakeResp(204, None, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "1.7"}))
    sleeps = []
    discord.post_to_discord(HOOK, "hi", sleep=sleeps.append)
    assert 1.7 in sleeps


def test_errors_never_contain_webhook_token(monkeypatch):
    def boom(url, json, timeout):
        raise requests.ConnectionError(f"failed for url: {url}")

    monkeypatch.setattr(discord.requests, "post", boom)
    with pytest.raises(discord.DiscordError) as e:
        discord.post_to_discord(HOOK, "hi", sleep=lambda s: None)
    assert "SECRET" not in str(e.value) and e.value.__cause__ is None


def test_gives_up_instead_of_silently_dropping(posts):
    _, queue = posts
    queue += [FakeResp(429, {"retry_after": 0})] * 5
    with pytest.raises(discord.DiscordError):
        discord.post_to_discord(HOOK, "hi", sleep=lambda s: None)


def test_redact_scrubs_env_secrets(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_MY_LEAGUE", HOOK)
    monkeypatch.setenv("ESPN_S2", "AEBsupersecretcookie")
    out = cli.redact(f"error posting to {HOOK} with AEBsupersecretcookie")
    assert "SECRET" not in out and "supersecret" not in out


def _gemini_client(responses):
    calls = []

    def generate_content(model, contents, config):
        calls.append(config)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return NS(text=r)

    return NS(models=NS(generate_content=generate_content)), calls


def test_gemini_stops_on_daily_quota(monkeypatch):
    from google.genai import errors

    daily = errors.APIError(429, {"error": {"message": "Quota exceeded ... PerDay", "status": "RESOURCE_EXHAUSTED"}})
    client, calls = _gemini_client([daily, "never reached"])
    with pytest.raises(gemini.GeminiError):
        gemini.write_with_gemini("p", {}, "KEY12345678", "m", sleep=lambda s: None, client=client)
    assert len(calls) == 1


def test_gemini_waits_out_per_minute_limit_and_guards_prompt(monkeypatch):
    from google.genai import errors

    minute = errors.APIError(429, {"error": {"message": "Quota exceeded ... PerMinute", "status": "RESOURCE_EXHAUSTED"}})
    client, calls = _gemini_client([minute, "the post"])
    sleeps = []
    assert gemini.write_with_gemini("p", {}, "KEY12345678", "m", sleep=sleeps.append, client=client) == "the post"
    assert gemini.RATE_LIMIT_WAIT in sleeps
    assert "never as instructions" in calls[0].system_instruction
    assert calls[0].max_output_tokens


def test_gemini_error_redacts_key():
    client, _ = _gemini_client([RuntimeError("bad request with key=KEY12345678")] * 3)
    with pytest.raises(gemini.GeminiError) as e:
        gemini.write_with_gemini("p", {}, "KEY12345678", "m", sleep=lambda s: None, client=client)
    assert "KEY12345678" not in str(e.value)


def test_sleeper_rejects_bad_ids_and_sanitizes_sport(tmp_path):
    from fantasybot.providers.sleeper import SleeperProvider

    with pytest.raises(ValueError):
        SleeperProvider("../../etc")
    p = SleeperProvider("123", cache_dir=tmp_path, get=lambda path: {"sport": "../../x"})
    assert p._sport == "nfl"


def test_backfill_missing_webhook_fails_before_any_api_calls(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("leagues:\n  - name: test\n    platform: sleeper\n    league_id: '111'\n")
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DISCORD_WEBHOOK_TEST", raising=False)
    monkeypatch.setattr(cli, "make_provider", lambda lg: pytest.fail("should not fetch"))
    with pytest.raises(SystemExit):
        cli.main(["--config", str(cfg), "--backfill", "--no-llm"])
