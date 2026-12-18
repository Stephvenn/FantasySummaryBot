from pathlib import Path
from types import SimpleNamespace

import pytest

import fantasybot.__main__ as cli
from fantasybot import trade_court
from fantasybot.config import Config, LeagueConfig
from fantasybot.delivery import discord
from fantasybot.history import HistoryStore
from fantasybot.models import Transaction
from fantasybot.net import client

HOOK = "https://discord.com/api/webhooks/1/tok"
TEAMS = [SimpleNamespace(id="1", name="Biggie H"), SimpleNamespace(id="2", name="Patriots 2"), SimpleNamespace(id="3", name="Trevor")]


def trade(a="A. Brown", b="B. Hall", pending=False, picks=()):
    return Transaction(kind="trade", team_ids=["1", "2"], adds=[(a, "1"), (b, "2")], picks=list(picks), pending=pending)


def provider(txs):
    return SimpleNamespace(teams=lambda: TEAMS, transactions=lambda week: txs)


def lg(name="L"):
    return SimpleNamespace(name=name, webhook_url=lambda report: HOOK)


class Posts:
    """A fake webhook that answers each poll with ids and can fail on the nth poll."""

    def __init__(self, monkeypatch, fail_on=None):
        self.polls, self.fail_on = [], fail_on
        monkeypatch.setattr(cli, "post_poll", self.post)

    def post(self, url, question, answers, hours, *a, **kw):
        if self.fail_on == len(self.polls) + 1:
            self.fail_on = None
            raise discord.DiscordError("down")
        self.polls.append((question, answers, hours))
        n = len(self.polls)
        return {"channel_id": "c", "message_id": f"m{n}", "answer_ids": list(range(1, len(answers) + 1))}


def recap(week=7):
    return {"league": "L", "season": 2026, "report": "recap", "week": week, "label": f"week{week:02d}-recap", "posted_at": "t"}


def test_only_settled_trades_get_a_poll_with_each_side_and_even():
    swaps = [trade(), trade("C", "D", pending=True), Transaction(kind="waiver", team_ids=["1"], adds=[("X", "1")])]
    [poll] = trade_court.polls(swaps, {"1": "Biggie H", "2": "Patriots 2"}, 7)
    assert poll["question"] == "Trade court, week 7: who won this trade?"
    assert [trade_court.answer(s) for s in poll["sides"]] == ["Biggie H got A. Brown", "Patriots 2 got B. Hall"]
    assert all(len(trade_court.answer({"team": "T" * 80, "got": ["P"]})) <= 55 for _ in poll["sides"])


def test_a_retry_after_a_failed_poll_never_posts_a_trade_twice(monkeypatch):
    txs = [trade(), trade("C. Doe", "D. Poe")]
    store = SimpleNamespace(save=lambda r: None)
    posts = Posts(monkeypatch, fail_on=2)
    record = recap()
    with pytest.raises(discord.DiscordError):
        cli.post_trade_court(Config.__new__(Config), lg(), record, SimpleNamespace(test=False), store, provider(txs))
    assert len(record["trade_court"]["polls"]) == 1
    cli.post_trade_court(Config.__new__(Config), lg(), record, SimpleNamespace(test=False), store, provider(txs))
    assert len(posts.polls) == 2 and len(record["trade_court"]["polls"]) == 2
    cli.post_trade_court(Config.__new__(Config), lg(), record, SimpleNamespace(test=False), store, provider(txs))
    assert len(posts.polls) == 2
    assert posts.polls[0][1][-1] == "Even" and posts.polls[0][2] == 48
    assert record["trade_court"]["polls"][0]["even_answer_id"] == 3


def test_a_week_with_no_trades_posts_nothing_and_saves_nothing(monkeypatch):
    posts = Posts(monkeypatch)
    record = recap()
    cli.post_trade_court(Config.__new__(Config), lg(), record, SimpleNamespace(test=False), SimpleNamespace(save=lambda r: None), provider([]))
    assert not posts.polls and "trade_court" not in record


def _poll(key="k"):
    return {"key": key, "channel_id": "c", "message_id": "m1", "even_answer_id": 3,
            "sides": [{"team_id": "1", "team": "Biggie H", "got": ["A. Brown"], "answer_id": 1}, {"team_id": "2", "team": "Patriots 2", "got": ["B. Hall"], "answer_id": 2}]}


def test_the_verdict_is_the_most_voted_side_or_split_or_nothing():
    names = {"1": "Biggie H", "2": "Patriots 2"}
    v = trade_court.verdict(_poll(), {1: ["a", "b", "c"], 2: ["d"], 3: ["e"]}, names, 7)
    assert v["verdict"] == "Biggie H" and v["votes"] == {"Biggie H": 3, "Patriots 2": 1, "Even": 1}
    assert v["received"] == {"Biggie H": ["A. Brown"], "Patriots 2": ["B. Hall"]}
    assert trade_court.verdict(_poll(), {1: ["a"], 2: ["b"], 3: []}, names, 7)["verdict"] == "split"
    assert trade_court.verdict(_poll(), {3: ["a", "b"]}, names, 7)["verdict"] == "Even"
    assert trade_court.verdict(_poll(), {1: [], 2: [], 3: []}, names, 7) is None


def _store(tmp_path):
    store = HistoryStore(tmp_path)
    for league, key in (("L", "k"), ("Other", "other")):
        r = {**recap(), "league": league, "trade_court": {"hours": 48, "polls": [{**_poll(key), "channel_id": f"chan-{league}"}]}}
        store.save(r)
    return store


def test_the_next_recap_reads_the_votes_back_into_trade_court_facts(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot")
    asked = []
    monkeypatch.setattr(cli, "poll_votes", lambda token, ch, mid, ids: asked.append((ch, mid, ids)) or {1: ["a", "b"], 2: ["c"], 3: []})
    facts = {}
    cli.add_trade_court(facts, SimpleNamespace(name="L"), _store(tmp_path), provider([]), 2026, 8, "recap")
    assert facts["trade_court"]["verdicts"][0]["verdict"] == "Biggie H"
    assert asked == [("chan-L", "m1", [1, 2, 3])]


def test_a_league_never_reads_another_leagues_polls_and_a_recap_waits_for_next_week(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot")
    monkeypatch.setattr(cli, "poll_votes", lambda token, ch, mid, ids: {1: ["a"], 2: [], 3: []})
    store = _store(tmp_path)
    store.save({**recap(week=9), "league": "Third"})
    third = {}
    cli.add_trade_court(third, SimpleNamespace(name="Third"), store, provider([]), 2026, 12, "recap")
    assert third == {}
    same_week = {}
    cli.add_trade_court(same_week, SimpleNamespace(name="L"), store, provider([]), 2026, 7, "recap")
    assert same_week == {}


def test_no_bot_token_skips_cleanly(monkeypatch, tmp_path):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    facts = {}
    cli.add_trade_court(facts, SimpleNamespace(name="L"), _store(tmp_path), provider([]), 2026, 8, "recap")
    assert facts == {}


def test_wrapped_puts_the_verdict_on_the_matching_trade(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot")
    monkeypatch.setattr(cli, "poll_votes", lambda token, ch, mid, ids: {1: ["a", "b"], 2: ["c"], 3: []})
    facts = {"trades": [{"week": 7, "sides": [{"team": "Patriots 2"}, {"team": "Biggie H"}], "won_by": "Biggie H"},
                        {"week": 3, "sides": [{"team": "Patriots 2"}, {"team": "Biggie H"}]}]}
    cli.add_trade_court(facts, SimpleNamespace(name="L"), _store(tmp_path), provider([]), 2026, 99, "wrapped")
    assert facts["trades"][0]["league_verdict"] == {"verdict": "Biggie H", "votes": {"Biggie H": 2, "Patriots 2": 1, "Even": 0}}
    assert "league_verdict" not in facts["trades"][1] and "trade_court" not in facts


def test_a_bot_that_cannot_read_the_polls_skips_cleanly(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot")

    def refuse(*a):
        raise discord.DiscordError("no")

    monkeypatch.setattr(cli, "poll_votes", refuse)
    facts = {}
    cli.add_trade_court(facts, SimpleNamespace(name="L"), _store(tmp_path), provider([]), 2026, 8, "recap")
    assert facts == {}


def test_the_trade_court_prompt_is_added_only_when_the_data_has_it():
    cfg = Config(leagues=[], prompt_dir=str(Path(__file__).parent.parent / "prompts"))
    league = LeagueConfig(name="L", platform="espn", league_id="1")
    with_it = cfg.prompt_for(league, "recap", dynasty=False, facts={"trade_court": {}})
    without = cfg.prompt_for(league, "recap", dynasty=False, facts={})
    assert "Trade court" in with_it and "Trade court" not in without


def test_a_webhook_post_asks_for_the_message_id_and_reports_each_one(monkeypatch):
    seen = []

    def fake_post(url, json, timeout):
        seen.append(url)
        return SimpleNamespace(status_code=200, headers={}, json=lambda: {"id": f"m{len(seen)}", "channel_id": "c9"})

    monkeypatch.setattr(client("discord").session, "post", fake_post)
    got = []
    discord.post_to_discord(HOOK, "\n\n".join(["x" * 1900] * 3), sleep=lambda s: None, on_sent=lambda n, m: got.append((n, m)))
    assert all(u == HOOK + "?wait=true" for u in seen)
    assert got == [(1, {"id": "m1", "channel_id": "c9"}), (2, {"id": "m2", "channel_id": "c9"}), (3, {"id": "m3", "channel_id": "c9"})]
    got.clear()
    discord.post_to_discord(HOOK, "\n\n".join(["x" * 1900] * 3), sleep=lambda s: None, start=2, on_sent=lambda n, m: got.append(n))
    assert got == [3]
