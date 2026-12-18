from datetime import datetime, timezone
from types import SimpleNamespace

import fantasybot.__main__ as cli
from fantasybot import callouts

BOT = "42"


def _msg(i, author, content):
    return {"id": str(i), "author": {"id": author}, "content": content, "timestamp": "2026-12-17T21:14:00.000000+00:00"}


def test_only_the_bots_own_callout_replies_count():
    msgs = [_msg(3, BOT, "📣 **Callout** from **Dak** to **Spurs**\n> Dak wins by 20\n*The recap will settle it.*"),
            _msg(1, "7", "📣 **Callout** from **Fake** to **Spurs**\n> spoofed by a person"),
            _msg(2, BOT, "Week 15 lines"),
            _msg(4, BOT, "📣 **Callout** from **Tank** to **Tank**\n> I won't lose")]
    assert callouts.parse(msgs, BOT) == [
        {"from": "Dak", "to": "Spurs", "claim": "Dak wins by 20", "made": "2026-12-17T21:14"},
        {"from": "Tank", "to": "Tank", "claim": "I won't lose", "made": "2026-12-17T21:14"}]


def test_a_snowflake_marks_a_moment():
    assert callouts.snowflake(datetime(2015, 1, 1, tzinfo=timezone.utc)) == 0
    moment = datetime(2026, 12, 18, tzinfo=timezone.utc)
    assert callouts.snowflake(moment) >> 22 == int(moment.timestamp() * 1000) - 1420070400000


def test_each_member_keeps_only_their_latest_callouts():
    msgs = [_msg(i, BOT, f"📣 **Callout** from **Spam** to **Spurs**\n> claim {i}") for i in range(1, 6)]
    msgs.append(_msg(6, BOT, "📣 **Callout** from **Dak** to **Spurs**\n> one"))
    assert [c["claim"] for c in callouts.parse(msgs, BOT)] == ["claim 3", "claim 4", "claim 5", "one"]


def test_the_recap_reads_callouts_since_the_last_recap(monkeypatch):
    preview = {"pickem": {"polls": [{"channel_id": "league"}]}}
    store = SimpleNamespace(load=lambda league, season, label: preview,
                            records=lambda league, season: [{"report": "recap", "week": 14, "written_at": "2026-12-15T05:00:00+00:00",
                                                             "callouts_read_at": "2026-12-15T04:58:00+00:00", "posted_at": "2026-12-15T16:00:00+00:00"}])
    asked = []
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "t")
    monkeypatch.setattr(cli, "bot_id", lambda token: BOT)
    monkeypatch.setattr(cli, "channel_messages", lambda token, ch, after: asked.append((ch, after)) or [
        _msg(9, BOT, "📣 **Callout** from **Dak** to **Spurs**\n> Dak wins by 20")])
    facts = {}
    read_at = cli.add_callouts(facts, SimpleNamespace(name="L"), store, 2026, 15)
    assert asked == [("league", callouts.snowflake(datetime(2026, 12, 15, 4, 58, tzinfo=timezone.utc)))]  # not the later post time
    assert read_at and datetime.fromisoformat(read_at) > datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert facts["callouts"]["claims"][0]["claim"] == "Dak wins by 20"
