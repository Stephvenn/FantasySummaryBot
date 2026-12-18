from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import fantasybot.__main__ as cli
from fantasybot import board as boards, pickem
from fantasybot.analysis.odds import game_odds
from fantasybot.delivery import discord
from fantasybot.net import client
from fantasybot.writer.tables import pickem_table

PLAYERS = {"notkaag": "Owner 4", "george.clooney": "Owner 5", "ansrud": "Owner 11"}


def _posted():
    return {"polls": [
        {"channel_id": "c", "message_id": "m1", "sides": [
            {"owner": "Owner 4", "team": "Biggie H", "line": "-440", "pct": 81.5, "answer_id": 1},
            {"owner": "Owner 5", "team": "Patriots 2", "line": "+440", "pct": 18.5, "answer_id": 2}]},
        {"channel_id": "c", "message_id": "m2", "sides": [
            {"owner": "Owner 11", "team": "Trevor", "line": "+100", "pct": 50.0, "answer_id": 1},
            {"owner": "Owner 8", "team": "Tank", "line": "+100", "pct": 50.0, "answer_id": 2}]},
    ]}


def test_a_right_pick_pays_a_fair_100_dollar_bet():
    assert pickem.payout(81.5) == 123
    assert pickem.payout(18.5) == 541
    assert pickem.payout(50) == 200
    assert pickem.payout(0.2) == 10000


def test_polls_carry_each_sides_owner_line_and_chance():
    home = {"team": "Biggie H ", "owner": "Owner 4", "projected": 130.0}
    away = {"team": "A team name far too long to fit in a Discord poll answer", "owner": "Owner 5", "projected": 100.0}
    facts = {"matchups": [{"home": home, "away": away, "round": "Semifinals", "odds": game_odds(home, away, 25.0)},
                          {"home": {"team": "X", "owner": "o"}, "away": {"team": "Y", "owner": "p"}}]}
    [poll] = pickem.polls(facts, 16)
    assert poll["question"] == "Week 16 pick'em · Semifinals: who wins?"
    fav, dog = poll["sides"]
    assert (fav["owner"], fav["team"]) == ("Owner 4", "Biggie H")
    assert fav["pct"] > 50 > dog["pct"] and fav["line"].startswith("-")
    assert all(len(pickem.answer(s)) <= 55 for s in poll["sides"])
    assert pickem.answer(dog).endswith(f"({dog['line']})")


def test_polls_close_on_the_hour_before_kickoff():
    kick = datetime(2026, 12, 25, 1, 15, tzinfo=timezone.utc)
    assert pickem.hours_open(kick, kick - timedelta(hours=30, minutes=40)) == 30
    assert pickem.hours_open(kick, kick - timedelta(minutes=50)) == 0


def test_the_week_is_scored_by_owner_at_the_posted_odds():
    votes = [{1: ["notkaag"], 2: ["George.Clooney", "stranger"]}, {1: ["ansrud", "notkaag"], 2: []}]
    scores = {"Owner 4": 90.0, "Owner 5": 120.0, "Owner 11": 100.0, "Owner 8": 100.0}
    teams = {"Owner 4": "Biggie H", "Owner 5": "Patriots Rebrand", "Owner 11": "Trevor", "Owner 8": "Tank"}
    week = pickem.tally(_posted(), votes, PLAYERS, scores, teams)
    upset, tie = week["games"]
    assert upset == {"teams": ["Biggie H", "Patriots Rebrand"], "winner": "Patriots Rebrand", "winner_line": "+440", "pays": 541,
                     "picked_winner": ["Patriots Rebrand"]}
    assert tie["winner"] == "TIE" and tie["pays"] == 100
    rows = {r["owner"]: r for r in week["players"]}
    assert rows["Owner 5"] == {"team": "Patriots Rebrand", "owner": "Owner 5", "points": 541, "right": 1, "picked": 1,
                            "picks": [{"team": "Patriots Rebrand", "line": "+440", "result": "won", "paid": 541}]}
    assert [s["result"] for s in rows["Owner 4"]["picks"]] == ["lost", "push"]
    assert (rows["Owner 4"]["points"], rows["Owner 4"]["right"], rows["Owner 4"]["picked"]) == (100, 0, 2)
    assert rows["Owner 11"]["points"] == 100
    assert [r["owner"] for r in week["players"]] == ["Owner 5", "Owner 4", "Owner 11"]
    assert week["chalk"] == {"points": 100, "right": 0, "picked": 2}
    assert pickem.unmatched(votes, PLAYERS) == ["stranger"]
    assert pickem.picks(_posted(), votes, PLAYERS, teams)[0] == {"Biggie H": ["Biggie H"], "Patriots 2": ["Patriots Rebrand"]}


def test_the_season_adds_up_every_week():
    w1 = {"players": [{"team": "Old", "owner": "Owner 5", "points": 541, "right": 1, "picked": 2}],
          "chalk": {"points": 123, "right": 1, "picked": 2}}
    w2 = {"players": [{"team": "Biggie H", "owner": "Owner 4", "points": 600, "right": 2, "picked": 2},
                      {"team": "New", "owner": "Owner 5", "points": 0, "right": 0, "picked": 2}],
          "chalk": {"points": 246, "right": 2, "picked": 2}}
    season = pickem.leaderboard([w1, w2], {"Owner 5": "New", "Owner 4": "Biggie H"})
    assert [(r["team"], r["points"], r["right"], r["picked"], r["weeks"]) for r in season["players"]] == [
        ("Biggie H", 600, 2, 2, 1), ("New", 541, 1, 4, 2)]
    assert season["chalk"] == {"points": 369, "right": 3, "picked": 4, "bankroll": 1000 + 369 - 400}
    assert [r["bankroll"] for r in season["players"]] == [1000 + 600 - 200, 1000 + 541 - 400]
    table = pickem_table({"pickem": {"this_week": w2, "season": season}})
    lines = table.strip("`\n").splitlines()
    assert lines[1].startswith(" 1 Biggie H") and "1,400" in lines[1] and "+400" in lines[1]
    assert "-200" in lines[2]
    assert lines[-1].lstrip().startswith("The chalk") and "969" in lines[-1] and "+46" in lines[-1]
    assert max(map(len, lines)) <= 38


def test_the_recap_and_leaderboard_rank_by_bankroll_so_extra_picks_cost_money():
    week = {"players": [{"team": "Picky", "owner": "A", "points": 300, "right": 2, "picked": 2},
                        {"team": "Spray", "owner": "B", "points": 400, "right": 3, "picked": 5}],
            "chalk": {"points": 0, "right": 0, "picked": 5}}
    season = pickem.leaderboard([week], {})
    assert [r["owner"] for r in season["players"]] == ["A", "B"]


class FakeResp:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.headers = status, body or {}, {}

    def json(self):
        return self._body


def test_a_poll_posts_through_the_webhook_and_votes_are_read_page_by_page(monkeypatch):
    sent = []

    def fake_post(url, json, timeout):
        sent.append((url, json))
        return FakeResp(200, {"id": "m9", "channel_id": "c9", "poll": {"answers": [{"answer_id": 1}, {"answer_id": 2}]}})

    monkeypatch.setattr(client("discord").session, "post", fake_post)
    hook = "https://discord.com/api/webhooks/1/tok"
    where = discord.post_poll(hook, "Week 16 pick'em: who wins?", ["A (-440)", "B (+440)"], 30, sleep=lambda s: None)
    assert where == {"channel_id": "c9", "message_id": "m9", "answer_ids": [1, 2]}
    url, body = sent[0]
    assert url == hook + "?wait=true" and body["allowed_mentions"] == {"parse": []}
    assert body["poll"]["duration"] == 30 and [a["poll_media"]["text"] for a in body["poll"]["answers"]] == ["A (-440)", "B (+440)"]

    pages = {None: [{"id": str(i), "username": f"u{i}"} for i in range(100)], "99": [{"id": "100", "username": "last"}]}
    asked = []

    def fake_get(url, headers, params, timeout):
        asked.append((url, headers["Authorization"], params.get("after")))
        return FakeResp(200, {"users": pages[params.get("after")] if url.endswith("/1") else []})

    monkeypatch.setattr(client("discord").session, "get", fake_get)
    votes = discord.poll_votes("bot-token", "c9", "m9", [1, 2])
    assert len(votes[1]) == 101 and votes[1][-1] == "100" and votes[2] == []  # ids, which survive a rename
    assert asked[0] == ("https://discord.com/api/v10/channels/c9/polls/m9/answers/1", "Bot bot-token", None)


def test_a_recap_scores_the_previews_polls_and_adds_the_season(monkeypatch):
    preview = {"pickem": _posted()}
    earlier = {"report": "recap", "week": 15, "facts": {"pickem": {"this_week": {
        "players": [{"team": "Biggie H", "owner": "Owner 4", "points": 200, "right": 1, "picked": 1}], "chalk": {"points": 0, "right": 0, "picked": 1}}}}}
    store = SimpleNamespace(load=lambda league, season, label: preview if label == "week16-preview" else None,
                            records=lambda league, season: [earlier])
    teams = [SimpleNamespace(id=i, owner=o, name=n) for i, o, n in
             (("1", "Owner 4", "Biggie H"), ("2", "Owner 5", "Patriots 2"), ("3", "Owner 11", "Trevor"), ("4", "Owner 8", "Tank"))]
    scores = {"1": 130.0, "2": 100.0, "3": 110.0, "4": 90.0}
    provider = SimpleNamespace(teams=lambda: teams, lineups=lambda week: {t: SimpleNamespace(score=s) for t, s in scores.items()})
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "x")
    monkeypatch.setattr(cli, "poll_votes", lambda token, ch, mid, ids: {1: ["notkaag", "ansrud"], 2: []})
    lg = SimpleNamespace(name="L", pickem=PLAYERS)
    facts = {}
    cli.add_pickem(facts, lg, store, provider, 2026, 16, "recap")
    rows = {r["owner"]: r for r in facts["pickem"]["season"]["players"]}
    assert rows["Owner 4"]["points"] == 200 + 123 + 200 and rows["Owner 4"]["weeks"] == 2
    assert rows["Owner 11"]["points"] == 123 + 200
    gameday = {}
    cli.add_pickem(gameday, lg, store, provider, 2026, 16, "gameday")
    assert gameday["pickem_picks"][1] == {"Trevor": ["Biggie H", "Trevor"], "Tank": []}


def test_the_board_shows_the_locked_lines_open_polls_and_bankrolls():
    standings = [{"team": "Biggie H ", "owner": "Owner 4"}]
    preview = {"report": "preview", "season": 2026, "week": 16, "facts": {"standings": standings},
               "pickem": {"first_kickoff": "2026-12-26T18:00:00+00:00", **_posted()}}
    season = {"players": [{"team": "Biggie H", "owner": "Owner 4", "points": 323, "right": 2, "picked": 2, "weeks": 1, "bankroll": 1123}],
              "chalk": {"points": 0, "right": 0, "picked": 2, "bankroll": 800}}
    week15 = {"players": [{"owner": "Owner 4", "points": 323, "right": 2, "picked": 2, "picks": [{"team": "Biggie H", "line": "-440", "result": "won", "paid": 123}]}]}
    recap = {"report": "recap", "season": 2026, "week": 15,
             "facts": {"standings": standings, "pickem": {"season": season, "this_week": week15}, "bracket": {}}}
    board = boards.build([recap, preview], PLAYERS)
    assert board["week"] == 16 and board["locks_at"] == "2026-12-26T18:00:00+00:00"
    assert board["games"][0]["sides"][1] == {"team": "Patriots 2", "line": "+440", "pct": 18.5}
    assert len(board["open_polls"]) == 2 and board["graded_through"] == 15
    assert board["leaderboard"]["players"][0]["bankroll"] == 1123 and board["teams"] == {"Owner 4": "Biggie H"}
    assert board["pick_history"]["Owner 4"] == [{"week": 15, "points": 323, "picked": 2, "right": 2, "picks": week15["players"][0]["picks"]}]
    assert board["tables"]["from"] == "week 15 recap"
    graded16 = {"report": "recap", "season": 2026, "week": 16, "facts": {"standings": standings, "pickem": {"season": season, "this_week": {"players": []}}}}
    assert boards.build([recap, preview, graded16], PLAYERS)["open_polls"] == []
    assert boards.build([], PLAYERS) is None


def test_older_posts_tiny_odds_still_draw():
    from fantasybot.writer.tables import odds_table
    table = odds_table({"losers_bracket": {"last_place_odds_pct": [{"team": "Trevor", "pct": "under 1"}, {"team": "Tank", "pct": 33}]}})
    assert "<1%" in table and "33.0%" in table


def test_the_preview_quotes_the_lines_its_polls_locked():
    home = {"team": "Biggie H ", "owner": "Owner 4", "projected": 120.0}
    away = {"team": "Patriots 2", "owner": "Owner 5", "projected": 118.0}
    facts = {"matchups": [{"home": home, "away": away, "odds": game_odds(home, away, 25.0)}]}
    pickem.lock_lines(facts, _posted())
    odds = facts["matchups"][0]["odds"]
    assert odds["moneyline"] == {"Biggie H": "-440", "Patriots 2": "+440"}
    assert odds["win_pct"] == {"Biggie H": "81.5%", "Patriots 2": "18.5%"} and odds["favorite"] == "Biggie H"


def test_next_weeks_polls_go_out_after_the_recap_on_next_weeks_preview(monkeypatch):
    saved, posted = {}, []
    store = SimpleNamespace(load=lambda league, season, label: saved.get(label), save=lambda r: saved.__setitem__(r["label"], r))
    provider = SimpleNamespace(info=lambda: SimpleNamespace(last_week=17))
    lg = SimpleNamespace(name="L", league_id=1, platform="espn", context="", reminders=[], is_dynasty=lambda p: False)
    monkeypatch.setattr(cli, "build_facts", lambda *a, **k: {"matchups": []})
    monkeypatch.setattr(cli, "post_pickem", lambda cfg, lg, record, args, store, provider: posted.append(record["label"]))
    cli.post_next_polls(None, lg, {"week": 15, "season": 2026}, None, store, provider)
    assert posted == ["week16-preview"]
    saved["week17-preview"] = {"label": "week17-preview", "pickem": {"polls": []}}
    cli.post_next_polls(None, lg, {"week": 16, "season": 2026}, None, store, provider)
    cli.post_next_polls(None, lg, {"week": 17, "season": 2026}, None, store, provider)
    assert posted == ["week16-preview"]
