from types import SimpleNamespace

import fantasybot.__main__ as cli
from fantasybot.analysis import reactions
from fantasybot.analysis.variety import choose_feature, plan_week
from fantasybot.delivery import discord
from fantasybot.history import HistoryStore
from fantasybot.net import client
from tests.test_variety import recap_facts

POST = "# Week 7\n\nHook.\n\n## 🏆 Game Recaps\n\n" + "a" * 1800 + "\n\n## 🔢 By the Numbers\n\n- one\n\n## 🌡️ Overreaction Corner\n\n" + "b" * 1700 + "\n\n## 🔁 Roster Moves\n\n" + "c" * 500


def test_a_section_takes_the_reactions_on_the_messages_it_sits_in():
    chunks = discord.messages_for(POST)
    assert len(chunks) == 3
    got = reactions.signal(chunks, [1, 4, 0])
    assert got["liked"] == ["🌡️ Overreaction Corner"]
    assert got["ignored"] == ["🔁 Roster Moves"]


def test_nothing_reacted_to_gives_no_signal_and_a_few_reactions_rate_no_one_ignored():
    chunks = discord.messages_for(POST)
    assert reactions.signal(chunks, [0, 0, 0]) is None
    assert reactions.signal(chunks, [0, 1, 0]) is None


def test_headings_match_through_emoji_and_case():
    assert reactions.matches("🌡️ Overreaction Corner", ["🌡 overreaction corner!"])
    assert not reactions.matches("📈 Stock Up, Stock Down", ["🌡️ Overreaction Corner"])


def test_a_liked_segment_runs_again_and_an_ignored_one_is_passed_over():
    facts = recap_facts()
    for i in range(20):
        assert choose_feature("recap", facts, {}, ["by_the_numbers"], f"s{i}", {"liked": ["🔢 By the Numbers"]})["name"] in {"by_the_numbers", "overreaction"}
    names = {choose_feature("recap", facts, {}, [], f"s{i}", {"ignored": ["🔢 By the Numbers"]})["name"] for i in range(30)}
    assert "by_the_numbers" not in names
    only = {"report": "recap", "awards": {"x": 1}}
    assert choose_feature("recap", only, {}, [], "s", {"ignored": ["By the Numbers"]})["name"] == "by_the_numbers"
    assert {choose_feature("recap", facts, {}, [], "s")["name"]} == {choose_feature("recap", facts, {}, [], "s", {})["name"]}


def test_the_plan_carries_the_signal_only_when_there_is_one():
    assert "reactions" not in plan_week("recap", 7, recap_facts(), [], "L", 2026, {})
    signal = {"note": "n", "liked": ["x"], "ignored": []}
    assert plan_week("recap", 7, recap_facts(), [], "L", 2026, {}, signal)["reactions"] == signal


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.headers = status, body, {}

    def json(self):
        return self._body


def test_reactions_are_read_from_the_message_with_the_bot_token(monkeypatch):
    asked = []

    def fake_get(url, headers, timeout):
        asked.append((url, headers["Authorization"]))
        return Resp(200, {"reactions": [{"count": 3, "emoji": {"name": "🔥"}}, {"count": 2, "emoji": {"name": "😂"}}]})

    monkeypatch.setattr(client("discord").session, "get", fake_get)
    assert discord.reaction_count("bot", "c9", "m4") == 5
    assert asked == [("https://discord.com/api/v10/channels/c9/messages/m4", "Bot bot")]
    monkeypatch.setattr(client("discord").session, "get", lambda url, headers, timeout: Resp(200, {}))
    assert discord.reaction_count("bot", "c9", "m4") == 0


def _saved_recap(store, league, channel):
    chunks = discord.messages_for(POST)
    store.save({"league": league, "season": 2026, "report": "recap", "week": 6, "label": "week06-recap", "posted_at": "t",
                "message": POST, "message_ids": [f"{league}{i}" for i in range(len(chunks))], "channel_id": channel})


def test_the_next_recap_reads_only_its_own_leagues_last_recap(monkeypatch, tmp_path):
    store = HistoryStore(tmp_path)
    _saved_recap(store, "A", "chan-a")
    _saved_recap(store, "B", "chan-b")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot")
    asked = []
    monkeypatch.setattr(cli, "reaction_count", lambda token, ch, mid: asked.append((ch, mid)) or (4 if mid.endswith("1") else 0))
    got = cli.read_reactions(SimpleNamespace(name="A"), store, 2026, 7)
    assert asked == [("chan-a", "A0"), ("chan-a", "A1"), ("chan-a", "A2")]
    assert got["liked"] and cli.read_reactions(SimpleNamespace(name="A"), store, 2026, 6) is None
    assert cli.read_reactions(SimpleNamespace(name="C"), store, 2026, 7) is None


def test_reactions_skip_cleanly_without_a_token_ids_or_access(monkeypatch, tmp_path):
    store = HistoryStore(tmp_path)
    _saved_recap(store, "A", "chan-a")
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    assert cli.read_reactions(SimpleNamespace(name="A"), store, 2026, 7) is None
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot")

    def refuse(*a):
        raise discord.DiscordError("no")

    monkeypatch.setattr(cli, "reaction_count", refuse)
    assert cli.read_reactions(SimpleNamespace(name="A"), store, 2026, 7) is None
    store.save({"league": "A", "season": 2026, "report": "recap", "week": 6, "label": "week06-recap", "posted_at": "t", "message": POST})
    assert cli.read_reactions(SimpleNamespace(name="A"), store, 2026, 7) is None


def test_send_saved_keeps_each_sent_message_id(monkeypatch):
    saved = []
    record = {"message": "x", "league": "L", "season": 2026, "label": "week07-recap", "report": "recap", "season_": 1}

    def fake_post(url, text, *a, start=0, on_sent=None, **kw):
        for n, mid in ((1, "m1"), (2, "m2")):
            if n > start:
                on_sent(n, {"id": mid, "channel_id": "c"})

    monkeypatch.setattr(cli, "post_to_discord", fake_post)
    store = SimpleNamespace(save=lambda r: saved.append(dict(r)), records=lambda *a: [])
    lg = SimpleNamespace(name="L", pickem={}, webhook_url=lambda r: "u")
    cfg = SimpleNamespace(discord_username=None, discord_avatar_url=None)
    cli.send_saved(cfg, lg, "recap", "week07-recap", record, SimpleNamespace(test=False), store)
    assert record["message_ids"] == ["m1", "m2"] and record["channel_id"] == "c" and "sent_chunks" not in record and record["posted_at"]
    record.pop("posted_at")
    record["sent_chunks"] = 1
    cli.send_saved(cfg, lg, "recap", "week07-recap", record, SimpleNamespace(test=False), store)
    assert record["message_ids"] == ["m1", "m2"]
