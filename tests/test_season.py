"""Playoff clinch/elimination, the Wrapped review, personal tools, dynasty aging, mock drafts,
and the chat's cache and in-server tool endpoint."""

import io
import json

from fantasybot.analysis.draft_strategy import DraftSetup, advance_to_my_pick, build_pool
from fantasybot.analysis.dynasty import Asset, aged_value
from fantasybot.analysis.personal import lineup_check, suggested_bid, waiver_targets
from fantasybot.analysis.playoffs import clinch_status, playoff_alerts
from fantasybot.chat import server, tools
from fantasybot.config import LeagueConfig, find_config, load_config
from fantasybot.models import LeagueInfo, Matchup, PlayerLine, Side, Team
from fantasybot.report import build_facts
from fantasybot.values import load_values

from conftest import CONFIG


def _game(week, a, b, sa=0.0, sb=0.0):
    return Matchup(week=week, home=Side(a, sa), away=Side(b, sb))


def test_clinch_and_elimination_are_certain():
    info = LeagueInfo(name="L", platform="x", sport="nfl", season=2026, current_week=3, reg_season_weeks=3, playoff_teams=2)
    teams = [Team("A", "A", "", wins=2), Team("B", "B", "", wins=2), Team("C", "C", "", losses=2), Team("D", "D", "", losses=2)]
    schedule = [_game(3, "A", "C"), _game(3, "B", "D")]
    status = clinch_status(info, teams, schedule, 2)
    assert status == {"A": "clinched", "B": "clinched", "C": "eliminated", "D": "eliminated"}
    # One week earlier with two games left, nothing is settled yet.
    early = clinch_status(info, [Team(t.id, t.id, "", wins=t.wins // 2, losses=t.losses // 2) for t in teams],
                          schedule + [_game(2, "A", "D"), _game(2, "B", "C")], 1)
    assert set(early.values()) == {""}
    assert playoff_alerts(early, status, {"A": "Team A", "C": "Team C"}) == [
        "Team A clinched a playoff spot", "Team C was eliminated from playoff contention"]
    # Regular season over: points break the tie for the #1 seed.
    final = [Team("A", "A", "", wins=3, points_for=500), Team("B", "B", "", wins=3, points_for=400), Team("C", "C", "", wins=0), Team("D", "D", "", wins=0)]
    assert clinch_status(info, final, [], 3)["A"] == "clinched_top_seed"


def test_recap_standings_carry_playoff_status(sleeper):
    f = build_facts(sleeper, "recap", 4)
    assert all("playoff_status" not in r or r["playoff_status"] in ("clinched", "clinched_top_seed", "eliminated") for r in f["standings"])


def test_wrapped_review(sleeper):
    f = build_facts(sleeper, "wrapped")
    assert f["report"] == "wrapped" and len(f["team_cards"]) == 4
    assert f["season_highlights"]["highest_score"] and f["player_awards"]["mvp"]
    luck = {r["team"]: r for r in f["luck"]}
    assert all(abs(r["luck"]) <= r["wins"] + r["expected_wins"] for r in luck.values())
    swaps = {r["team"]: r for r in f["schedule_swaps"]}
    standings = {r["team"]: r["record"] for r in f["standings"]}
    assert all(swaps[t]["actual"] == standings[t] for t in standings)  # own schedule = real record
    assert f["waivers"]["best_adds"][0]["player"] == "Player 12"  # the week-3 waiver add
    assert f["draft_in_hindsight"]["steals"]


def _line(name, pos, starter, slot="", injury=None, bye=False, projected=None):
    return PlayerLine(name=name, position=pos, starter=starter, slot=slot, injury_status=injury, bye=bye, projected=projected)


def test_lineup_check_respects_slots():
    side = Side("1", lineup=[
        _line("Hurt RB", "RB", True, "RB", injury="Out"),
        _line("Weak WR", "WR", True, "FLEX"),
        _line("QB1", "QB", True, "QB"),
        _line("Bench RB", "RB", False),
        _line("Bench WR", "WR", False),
        _line("Bye TE", "TE", False, bye=True),
    ])
    values = {"Weak WR": 100, "Bench RB": 500, "Bench WR": 900, "QB1": 1000}
    out = lineup_check(side, starter_slots=4, values=values)
    assert out["empty_starting_spots"] == 1
    assert out["starters_not_playing"] == ["Hurt RB (RB): Out"]
    swaps = {s["instead_of"]: s["start"] for s in out["suggested_swaps"]}
    assert swaps["Hurt RB (RB)"] == "Bench RB (RB)"  # a WR can't fill an RB slot
    assert swaps["Weak WR (FLEX)"] == "Bench WR (WR)"


def test_waivers_and_bids(sleeper):
    book = load_values(sleeper.info(), 4, sleeper.cache, dynasty=False)
    rostered = {pid for pid in book.players if pid != "p42"}
    rows = waiver_targets(book, rostered, needs=["WR"], starter_value={"WR": 1000}, faab_left=100, trending={"p42": 7})
    assert rows[0]["player"].startswith("Player 42") and rows[0]["adds_across_sleeper_48h"] == 7
    assert rows[0]["bid"] >= 1 and rows[0]["fills_a_need"]
    assert suggested_bid(2000, 1000, 100)["bid_pct_of_remaining"] == 30  # capped
    assert suggested_bid(500, 1000, 100)["bid_pct_of_remaining"] == 2


def test_dynasty_aging():
    assert aged_value(Asset("Old RB", 1000, position="RB", age=28.0), 3) < 500
    assert aged_value(Asset("Young WR", 1000, position="WR", age=21.0), 3) > 1000
    assert aged_value(Asset("2027 1st", 1000), 3) == 1000


def test_mock_draft_advances_to_your_turn(sleeper):
    pool = build_pool(load_values(sleeper.info(), 4, sleeper.cache))
    setup = DraftSetup(teams=4, rounds=3, slot=3, lineup=("RB", "WR", "FLEX"))
    made = advance_to_my_pick(pool, setup, set(), {}, seed=1)
    assert [o for o, _, _ in made] == [1, 2] and [s for _, s, _ in made] == [1, 2]
    gone = {p.id for _, _, p in made} | {"p30"}  # then you take p30 at pick 3
    nxt = advance_to_my_pick(pool, setup, gone, {}, seed=1)
    assert [o for o, _, _ in nxt] == [4, 5]  # slot 4 twice, then you're back at 6


def test_personal_report_and_private_webhook(cfg, monkeypatch):
    f = build_facts(tools.Tools(cfg)._league(None).provider, "personal", league=cfg.leagues[0])
    assert f["you"] == "Team 2" and "suggested_swaps" in f["lineup_check"] and isinstance(f["waiver_targets"], list)
    lg = LeagueConfig(name="L", platform="sleeper", league_id="1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/league")
    assert lg.webhook_url("personal") is None  # never falls back to the league's channel
    monkeypatch.setenv("DISCORD_WEBHOOK_PERSONAL", "https://discord.com/api/webhooks/2/me")
    assert lg.webhook_url("personal").endswith("/me") and lg.webhook_url("recap").endswith("/league")


def test_personal_report_skipped_without_webhook(cli_main, capsys, tmp_path):
    (tmp_path / "config.yaml").write_text(CONFIG.replace("    my_team: Team 2\n", "    my_team: Team 2\n    reports: [personal]\n"))
    cli_main("--report", "personal")
    assert "skipping your personal briefing" in capsys.readouterr().out


def test_personal_report_never_runs_on_github(cli_main, capsys, tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text(CONFIG)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("DISCORD_WEBHOOK_PERSONAL", "https://discord.com/api/webhooks/2/me")
    cli_main("--league", "Test League", "--report", "personal")
    assert "only runs on your own computer" in capsys.readouterr().out


def test_chat_tools_cache_league_data(cfg, monkeypatch):
    loads, now = [], [0.0]
    real = tools.load_league
    monkeypatch.setattr(tools, "load_league", lambda c, n: loads.append(n) or real(c, n))
    t = tools.Tools(cfg, clock=lambda: now[0])
    t.league_overview()
    t.team_roster("Team 1")
    assert len(loads) == 1
    now[0] += tools.CACHE_MINUTES * 60 + 1
    t.league_overview()
    assert len(loads) == 2


def test_chat_server_hosts_tools_over_http(cfg):
    class Fake(server.ChatHandler):
        port, token = 8765, "secret"

        def __init__(self, body, auth="Bearer secret"):
            raw = json.dumps(body).encode()
            self.headers = {"Host": "127.0.0.1:8765", "Authorization": auth, "Content-Length": str(len(raw))}
            self.rfile, self.path, self.sent = io.BytesIO(raw), "/mcp", None

        def _send(self, status, body, ctype):
            self.sent = (status, body)

    Fake.tools = tools.Tools(cfg)
    Fake.scopes = {"secret": tools.Scope("Test League", "nfl")}  # a message's tool access: its own league only
    h = Fake({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_leagues", "arguments": {}}})
    h.do_POST()
    assert h.sent[0] == 200 and "Test League" in json.loads(h.sent[1])["result"]["content"][0]["text"]
    note = Fake({"jsonrpc": "2.0", "method": "notifications/initialized"})
    note.do_POST()
    assert note.sent[0] == 202
    stranger = Fake({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, auth="Bearer wrong")
    stranger.do_POST()
    assert stranger.sent[0] == 401


def test_config_found_from_any_folder(tmp_path):
    assert find_config(tmp_path / "missing.yaml") == tmp_path / "missing.yaml"  # absolute paths are kept
    (tmp_path / "config.yaml").write_text(CONFIG)
    assert load_config("config.yaml").prompt_dir == str(tmp_path / "prompts")
