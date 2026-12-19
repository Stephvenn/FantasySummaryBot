"""Live draft posts: graded round posts, one league's webhook, and no round ever posted twice."""

import json

import pytest

from fantasybot import draft_live
from fantasybot.config import load_config
from fantasybot.delivery.discord import DiscordError
from fantasybot.history import HistoryStore
from fantasybot.models import Draft, DraftBoard, DraftPick

HOOK = "https://discord.com/api/webhooks/1/abc"
NAMES = {f"p{r}{i}": (f"Player {r}{i}", "RB" if i < 2 else "WR") for r in range(1, 5) for i in range(3)}
# Value ranks from the fake FantasyCalc rows: p10=1, p11=2, p12=3, p20=4, p21=5, p22=6, p30=7, p31=8, p32=9, p40=10.
ROUND1 = [(1, "1", "p30"), (2, "2", "p10"), (3, "3", "p21"), (4, "4", "p20")]
ROUND2 = [(5, "4", "p11"), (6, "3", "p12"), (7, "2", "p40"), (8, "1", "p22")]
ROUND3 = [(9, "1", "p31"), (10, "2", "p41"), (11, "3", "p32"), (12, "4", "p42")]


class FakeProvider:
    """A 4-team, 3-round snake draft that the test advances by changing `picks`."""

    def __init__(self, sleeper, picks, board=True):
        self.sleeper, self.picks, self.board = sleeper, picks, board
        self.cache = sleeper.cache

    def info(self):
        return self.sleeper.info()

    def teams(self):
        return self.sleeper.teams()

    def upcoming_draft(self):
        if not self.board:
            return None
        return DraftBoard("snake", 4, 3, slot_by_team={"1": 1, "2": 2, "3": 3, "4": 4}, picks=list(self.picks),
                          status="drafting", players={pid: NAMES[pid] for _, _, pid in self.picks})

    def draft(self):
        return Draft("snake", [DraftPick(n, (n - 1) // 4 + 1, (n - 1) % 4 + 1, t, NAMES[pid][0], NAMES[pid][1]) for n, t, pid in self.picks])


@pytest.fixture
def league(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_TEST_LEAGUE", HOOK)
    (tmp_path / "config.yaml").write_text("leagues:\n  - name: Test League\n    platform: sleeper\n    league_id: '111'\n")
    cfg = load_config("config.yaml")
    return cfg, cfg.leagues[0]


def session(league, tmp_path, **kw):
    cfg, lg = league
    return draft_live.Session(cfg, lg, HistoryStore(tmp_path / "history"), kw.pop("dry_run", False), kw.pop("ai", False))


class Sent:
    def __init__(self):
        self.calls = []

    def __call__(self, url, text, username=None, avatar_url=None, start=0, on_sent=None):
        self.calls.append((url, text))
        if on_sent:
            on_sent(1)


def test_round_post_has_graded_picks_steal_reach_and_next_up(sleeper, league, tmp_path):
    sent = Sent()
    s = session(league, tmp_path)
    assert not s.poll(FakeProvider(sleeper, ROUND1), sent, lambda *_: None)
    [(url, text)] = sent.calls
    assert url == HOOK
    assert text == "\n".join([
        "**Round 1 is in** (picks 1 to 4)",
        "1. Team 1: Player 30 (RB), F reach (value rank 7, taken 1st)",
        "2. Team 2: Player 10 (RB), B steal (value rank 1, taken 2nd)",
        "3. Team 3: Player 21 (RB), D reach (value rank 5, taken 3rd)",
        "4. Team 4: Player 20 (RB), C fair value (value rank 4, taken 4th)",
        "Steal of the round: Player 10 to Team 2, taken 2nd with a value rank of 1.",
        "Biggest reach: Player 30 to Team 1, taken 1st with a value rank of 7.",
        "Round 2 opens with Team 4 on the clock (pick 5).",
    ])
    print("\n" + text)


def test_a_half_finished_round_is_not_posted(sleeper, league, tmp_path):
    sent = Sent()
    session(league, tmp_path).poll(FakeProvider(sleeper, ROUND1[:3]), sent, lambda *_: None)
    assert sent.calls == []


def test_a_restart_never_reposts_a_round(sleeper, league, tmp_path):
    sent = Sent()
    session(league, tmp_path).poll(FakeProvider(sleeper, ROUND1), sent, lambda *_: None)
    restarted = session(league, tmp_path)
    restarted.poll(FakeProvider(sleeper, ROUND1), sent, lambda *_: None)
    assert len(sent.calls) == 1
    restarted.poll(FakeProvider(sleeper, ROUND1 + ROUND2), sent, lambda *_: None)
    assert [t.splitlines()[0] for _, t in sent.calls] == ["**Round 1 is in** (picks 1 to 4)", "**Round 2 is in** (picks 5 to 8)"]
    saved = json.loads((tmp_path / "history" / "test-league" / "draft-live-2026.json").read_text())
    assert saved["posted_round"] == 2 and saved["pending"] is None


def test_a_crash_mid_post_resumes_the_same_text_without_resending_sent_messages(sleeper, league, tmp_path):
    def dies(url, text, username=None, avatar_url=None, start=0, on_sent=None):
        on_sent(1)
        raise DiscordError("connection dropped")

    first = session(league, tmp_path)
    with pytest.raises(DiscordError):
        first.poll(FakeProvider(sleeper, ROUND1), dies, lambda *_: None)
    starts = []

    def resumes(url, text, username=None, avatar_url=None, start=0, on_sent=None):
        starts.append((start, text))

    session(league, tmp_path).poll(FakeProvider(sleeper, ROUND1), resumes, lambda *_: None)
    assert len(starts) == 1 and starts[0][0] == 1 and starts[0][1].startswith("**Round 1 is in**")


def test_dry_run_prints_and_saves_nothing(sleeper, league, tmp_path):
    sent, lines = Sent(), []
    session(league, tmp_path, dry_run=True).poll(FakeProvider(sleeper, ROUND1), sent, lines.append)
    assert sent.calls == [] and "Round 1 is in" in lines[0]
    assert not (tmp_path / "history").exists()


def test_a_dry_run_session_prints_each_round_once(sleeper, league, tmp_path):
    lines = []
    s = session(league, tmp_path, dry_run=True)
    s.poll(FakeProvider(sleeper, ROUND1), Sent(), lines.append)
    s.poll(FakeProvider(sleeper, ROUND1), Sent(), lines.append)
    assert sum("Round 1 is in" in line for line in lines) == 1


def test_the_last_round_ends_the_draft(sleeper, league, tmp_path):
    sent = Sent()
    s = session(league, tmp_path)
    assert s.poll(FakeProvider(sleeper, ROUND1 + ROUND2 + ROUND3), sent, lambda *_: None)
    assert len(sent.calls) == 3 and "That's the draft" in sent.calls[-1][1]
    assert "opens with" not in sent.calls[-1][1]


def test_an_unranked_player_is_left_ungraded(sleeper, league, tmp_path):
    picks = [(1, "1", "p10"), (2, "2", "p11"), (3, "3", "p12"), (4, "4", "kicker")]
    sent = Sent()
    provider = FakeProvider(sleeper, picks)
    provider.board = False
    provider.draft = lambda: Draft("snake", [DraftPick(n, 1, n, t, "Some Kicker" if pid == "kicker" else NAMES[pid][0], "K" if pid == "kicker" else "RB") for n, t, pid in picks])
    session(league, tmp_path).poll(provider, sent, lambda *_: None)
    assert "4. Team 4: Some Kicker (K), - not ranked (no value rank)" in sent.calls[0][1]


def test_platforms_without_a_board_are_graded_by_name_and_order_comes_from_round_one(sleeper, league, tmp_path):
    sent = Sent()
    provider = FakeProvider(sleeper, ROUND1 + ROUND2[:1], board=False)
    session(league, tmp_path).poll(provider, sent, lambda *_: None)
    assert "2. Team 2: Player 10 (RB), B steal" in sent.calls[0][1]
    assert "Round 2 opens with Team 4 on the clock" in sent.calls[0][1]


def test_ai_writes_the_post_from_facts_and_falls_back_to_the_template(sleeper, league, tmp_path, monkeypatch):
    monkeypatch.setattr(draft_live, "usable_writers", lambda cfg, args: ["claude"])
    seen = {}

    def fake_write(cfg, lg, report, facts, writers):
        seen.update(report=report, facts=facts)
        return "AI round recap", "claude", None

    monkeypatch.setattr(draft_live, "write_message", fake_write)
    sent = Sent()
    session(league, tmp_path, ai=True).poll(FakeProvider(sleeper, ROUND1), sent, lambda *_: None)
    assert sent.calls[0][1] == "AI round recap" and seen["report"] == "draft_live"
    assert seen["facts"]["steal"]["player"] == "Player 10" and seen["facts"]["reach"]["picks_later_than_value_rank"] == -6

    def broken(*a):
        raise RuntimeError("usage limit")

    monkeypatch.setattr(draft_live, "write_message", broken)
    fresh = Sent()
    session(league, tmp_path / "other", ai=True).poll(FakeProvider(sleeper, ROUND1), fresh, lambda *_: None)
    assert fresh.calls[0][1].startswith("**Round 1 is in**")


def test_a_failed_poll_is_retried_not_fatal(sleeper, league, tmp_path):
    cfg, lg = league
    sent, calls, out = Sent(), [], []

    def make(_lg):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("down")
        return FakeProvider(sleeper, ROUND1 + ROUND2 + ROUND3)

    draft_live.run(session(league, tmp_path), make=make, sleep=lambda s: None, post=sent, out=out.append)
    assert len(calls) == 2 and len(sent.calls) == 3 and any("poll failed" in line for line in out)


def test_each_league_posts_only_to_its_own_webhook(sleeper, tmp_path, monkeypatch):
    other = "https://discord.com/api/webhooks/2/other"
    monkeypatch.setenv("DISCORD_WEBHOOK_LEAGUE_A", HOOK)
    monkeypatch.setenv("DISCORD_WEBHOOK_LEAGUE_B", other)
    (tmp_path / "config.yaml").write_text("leagues:\n  - name: League A\n    platform: sleeper\n    league_id: '111'\n  - name: League B\n    platform: sleeper\n    league_id: '222'\n")
    cfg = load_config("config.yaml")
    sent = Sent()
    draft_live.Session(cfg, cfg.league("League B"), HistoryStore(tmp_path / "history"), False, False).poll(FakeProvider(sleeper, ROUND1), sent, lambda *_: None)
    assert [u for u, _ in sent.calls] == [other]
    assert (tmp_path / "history" / "league-b" / "draft-live-2026.json").is_file()
    assert not (tmp_path / "history" / "league-a").exists()


def test_main_refuses_to_start_without_the_leagues_webhook(sleeper, tmp_path, monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_TEST_LEAGUE", raising=False)
    (tmp_path / "config.yaml").write_text("leagues:\n  - name: Test League\n    platform: sleeper\n    league_id: '111'\n")
    with pytest.raises(SystemExit, match="DISCORD_WEBHOOK_TEST_LEAGUE"):
        draft_live.main(["--league", "Test League", "--once"])


def test_main_dry_run_once(sleeper, tmp_path, monkeypatch, capsys):
    (tmp_path / "config.yaml").write_text("leagues:\n  - name: Test League\n    platform: sleeper\n    league_id: '111'\n")
    monkeypatch.setattr(draft_live, "make_provider", lambda lg: FakeProvider(sleeper, ROUND1))
    draft_live.main(["--league", "Test League", "--dry-run", "--once"])
    assert "Round 1 is in" in capsys.readouterr().out


def test_the_short_command_reaches_draft_live(sleeper, tmp_path, monkeypatch, capsys):
    from fantasybot import __main__ as cli

    (tmp_path / "config.yaml").write_text("leagues:\n  - name: Test League\n    platform: sleeper\n    league_id: '111'\n")
    monkeypatch.setattr(draft_live, "make_provider", lambda lg: FakeProvider(sleeper, ROUND1))
    cli.main(["draft-live", "--league", "Test League", "--dry-run", "--once"])
    assert "Round 1 is in" in capsys.readouterr().out


def test_the_sleeper_board_carries_pick_names_for_the_live_draft(tmp_path):
    from fantasybot.providers.sleeper import SleeperProvider

    routes = {
        "/league/111": {"name": "L", "season": "2026", "sport": "nfl", "status": "drafting", "settings": {}},
        "/state/nfl": {"week": 1},
        "/league/111/users": [], "/league/111/rosters": [],
        "/league/111/drafts": [{"draft_id": "D2", "status": "drafting"}],
        "/draft/D2": {"draft_id": "D2", "status": "drafting", "type": "snake", "settings": {"teams": 4, "rounds": 3}, "slot_to_roster_id": {"1": 1, "2": 2, "3": 3, "4": 4}},
        "/draft/D2/picks": [{"pick_no": 1, "roster_id": 1, "player_id": "99", "metadata": {"first_name": "Bijan", "last_name": "Robinson", "position": "RB"}}],
    }
    board = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path]).upcoming_draft()
    assert board.players == {"99": ("Bijan Robinson", "RB")}


def test_a_finished_draft_read_without_a_board_ends_on_its_own_last_round(sleeper, league, tmp_path):
    """A finished Sleeper draft has no board; its set number of rounds, not the roster size, says when it's over."""
    sent = Sent()
    provider = FakeProvider(sleeper, ROUND1 + ROUND2 + ROUND3, board=False)
    picks = provider.draft().picks
    provider.draft = lambda: Draft("snake", picks, rounds=3)
    assert session(league, tmp_path).poll(provider, sent, lambda *_: None)
    assert "That's the draft" in sent.calls[-1][1] and "opens with" not in sent.calls[-1][1]
