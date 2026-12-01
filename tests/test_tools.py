"""Draft strategy, redraft trades, name matching, and the local chat (tool server + web server)."""

import json
from types import SimpleNamespace

import pytest

from fantasybot import draftplan
from fantasybot.analysis.draft_strategy import DraftSetup, build_pool, draft_plan, my_picks, pick_order, tiers
from fantasybot.analysis.names import match
from fantasybot.analysis.trade import evaluate_trade, suggest_trades
from fantasybot.chat import server, tools
from fantasybot.config import load_config, load_env_file
from fantasybot.providers.espn import EspnProvider
from fantasybot.providers.sleeper import SleeperProvider
from fantasybot.dynasty_report import dynasty_assets
from fantasybot.values import load_values

from conftest import CONFIG, fake_routes

def test_pick_order_snake_linear_and_third_round_reversal():
    assert pick_order(DraftSetup(teams=3, rounds=3, slot=1)) == [1, 2, 3, 3, 2, 1, 1, 2, 3]
    assert pick_order(DraftSetup(teams=3, rounds=2, slot=1, kind="linear")) == [1, 2, 3, 1, 2, 3]
    assert pick_order(DraftSetup(teams=3, rounds=4, slot=1, reversal_round=3)) == [1, 2, 3, 3, 2, 1, 3, 2, 1, 1, 2, 3]
    assert my_picks(DraftSetup(teams=4, rounds=2, slot=2)) == [(1, 2), (2, 7)]
    with pytest.raises(LookupError):
        DraftSetup(teams=4, rounds=2, slot=5)


def test_mock_draft_plan(sleeper):
    pool = build_pool(load_values(sleeper.info(), 4, sleeper.cache))
    setup = DraftSetup(teams=4, rounds=3, slot=4, lineup=("RB", "WR", "FLEX"))
    plan = draft_plan(pool, setup, sims=50)
    assert [p["overall"] for p in plan["your_picks"]] == [4, 5, 12]
    # The best player always goes before pick 4; the 4th-best is usually still there at pick 5.
    first = plan["your_picks"][0]
    assert not any("Player 10 " in x for x in first["likely_available"])
    assert plan["current_pick"] == 1 and plan["on_the_clock_now"] is False
    assert tiers(pool, "RB")[0][0].name == "Player 10"


def test_mid_draft_plan_from_names(sleeper):
    pool = build_pool(load_values(sleeper.info(), 4, sleeper.cache))
    setup = DraftSetup(teams=4, rounds=3, slot=4, lineup=("RB", "WR", "FLEX"))  # picks 4 and 5
    plan = draft_plan(pool, setup, taken=["p20", "p30", "p40"], mine=["p10"], sims=20)
    assert plan["current_pick"] == 5 and plan["on_the_clock_now"] is True
    assert plan["your_roster_so_far"][0].startswith("Player 10")
    assert not any(x.startswith(("Player 10", "Player 20")) for x in plan["best_available_now"])


def test_live_sleeper_draft_board(cfg, tmp_path, monkeypatch):
    routes = fake_routes()
    routes["/league/111/drafts"] = [{"draft_id": "D2", "status": "drafting"}]
    routes["/draft/D2"] = {"draft_id": "D2", "status": "drafting", "type": "snake", "settings": {"teams": 4, "rounds": 3},
                           "slot_to_roster_id": {"1": 3, "2": 2, "3": 1, "4": 4}}
    routes["/draft/D2/picks"] = [{"pick_no": 1, "roster_id": 3, "player_id": "p10"}]
    live = SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path])
    monkeypatch.setattr(draftplan, "make_provider", lambda lg: live)
    facts = draftplan.plan_facts(cfg, "Test League", lineup=["RB", "WR", "FLEX"], rookies_only=False)
    assert facts["setup"]["your_slot"] == 2  # Team 2 (my_team) is roster 2 -> slot 2
    assert facts["current_pick"] == 2 and facts["on_the_clock_now"] is True
    assert facts["draft_status"] == "drafting"
    assert not any(x.startswith("Player 10 ") for x in facts["best_available_now"])


def test_draft_needs_a_slot(cfg):
    with pytest.raises(LookupError, match="slot"):
        draftplan.plan_facts(cfg, "Test League")  # the fake league's only draft is complete


def test_name_matching():
    names = ["Jaxon Smith-Njigba", "Jahmyr Gibbs", "2027 1st (Early)"]
    assert match("jsn", names, str) == ["Jaxon Smith-Njigba"]
    assert match("gibbs", names, str) == ["Jahmyr Gibbs"]
    assert match("2027 1st", names, str) == ["2027 1st (Early)"]
    assert match("Jahmir Gibs", names, str) == ["Jahmyr Gibbs"]
    assert match("", names, str) == []


def test_redraft_trades_use_this_season_values(sleeper):
    info, _, assets = dynasty_assets(sleeper, dynasty=False)
    r = evaluate_trade(assets, "Team 1", ["Player 10"], "Team 2", ["Player 20"], info.starter_slots, dynasty=False)
    assert r["value_basis"] == "this-season value"
    assert "future_rank" not in r["your_side"]["before"] and "win_now_rank" in r["your_side"]["before"]
    assert "this-season" not in r["your_side"]["sends"][0]
    assert all("you_give" in i for i in suggest_trades(assets, "Team 4", info.starter_slots, dynasty=False))


def test_espn_lineup_format():
    st = SimpleNamespace(
        position_slot_counts={"QB": 1, "RB": 2, "WR": 2, "TE": 1, "OP": 1, "RB/WR/TE": 1, "D/ST": 1, "K": 1, "BE": 6, "IR": 1},
        scoring_format=[{"id": 53, "points": 0.5}],
    )
    f = EspnProvider._lineup_format(st)
    assert f["superflex"] and f["ppr"] == 0.5 and f["starter_slots"] == 10 and f["roster_size"] == 16
    assert f["lineup"].count("RB") == 2 and "SUPER_FLEX" in f["lineup"] and "FLEX" in f["lineup"] and "DEF" in f["lineup"]
    assert EspnProvider._lineup_format(SimpleNamespace()) == {}


def test_league_lookup_is_forgiving(tmp_path):
    (tmp_path / "config.yaml").write_text(CONFIG + "  - name: Work ESPN\n    platform: espn\n    league_id: '9'\n")
    cfg = load_config("config.yaml")
    assert cfg.league("espn").name == "Work ESPN" and cfg.league("Test League").name == "Test League"
    with pytest.raises(LookupError):
        cfg.league("e")  # matches both


def test_env_file(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text('# comment\nESPN_S2="abc"\nexport ESPN_SWID={x}\nlower=no\nGEMINI_API_KEY=keep\n')
    monkeypatch.setenv("GEMINI_API_KEY", "already-set")
    for name in ("ESPN_S2", "ESPN_SWID", "lower"):  # unset here even on a machine with real ones (restored afterwards)
        monkeypatch.delenv(name, raising=False)
    load_env_file(tmp_path / ".env")
    import os

    assert os.environ["ESPN_S2"] == "abc" and os.environ["ESPN_SWID"] == "{x}"
    assert os.environ["GEMINI_API_KEY"] == "already-set" and "lower" not in os.environ


SCOPE = tools.Scope("Test League", "nfl")


def _rpc(t, method, mid=1, **params):
    return tools.handle(t, {"jsonrpc": "2.0", "id": mid, "method": method, "params": params}, SCOPE)


def test_tool_server_protocol(cfg):
    t = tools.Tools(cfg)
    assert _rpc(t, "initialize", protocolVersion="2025-06-18")["result"]["capabilities"] == {"tools": {}}
    assert tools.handle(t, {"jsonrpc": "2.0", "method": "notifications/initialized"}, SCOPE) is None
    names = {x["name"] for x in _rpc(t, "tools/list")["result"]["tools"]}
    assert {"evaluate_trade", "find_trades", "draft_plan", "league_report", "past_posts"} <= names
    assert "error" in _rpc(t, "resources/list")

    bad = _rpc(t, "tools/call", name="rm_rf", arguments={})["result"]
    assert bad["isError"]
    res = _rpc(t, "tools/call", name="evaluate_trade", arguments={"partner": "Team 1", "give": ["Player 20"], "get": ["Player 10"], "sneaky": 1})["result"]
    facts = json.loads(res["content"][0]["text"])
    assert not res["isError"] and facts["you"] == "Team 2" and facts["fairness"]["verdict"] == "clearly favors Team 2"
    missing = _rpc(t, "tools/call", name="team_roster", arguments={"team": "Nobody FC"})["result"]
    assert missing["isError"] and "no team" in missing["content"][0]["text"]


def test_tool_server_reports_and_posts(cfg):
    t = tools.Tools(cfg)
    report = json.loads(tools._call(t, "league_report", {"report": "recap", "week": 3}, SCOPE)[0])
    assert report["report"] == "recap" and report["standings"]
    assert "No saved posts" in tools._call(t, "past_posts", {}, SCOPE)[0]


def test_tool_server_keeps_stdout_clean(cfg, capsys):
    import io

    out = io.StringIO()
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}), "not json", ""]
    tools.serve(tools.Tools(cfg), SCOPE, stdin=iter(line + "\n" for line in lines), stdout=out)
    assert [json.loads(x) for x in out.getvalue().splitlines()] == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


def test_chat_runs_claude_locked_down(cfg):
    cfg.prompt_dir = str(server.ROOT / "prompts")
    lg = cfg.leagues[0]
    cmd = server.claude_command(cfg, lg, False, "s1", False, 8765, "tok")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--allowedTools") + 1] == "mcp__fantasy"
    assert cmd[cmd.index("--session-id") + 1] == "s1" and "--resume" in server.claude_command(cfg, lg, False, "s1", True, 8765, "tok")
    mcp = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]
    assert list(mcp) == ["fantasy"] and mcp["fantasy"]["url"] == "http://127.0.0.1:8765/mcp"
    assert mcp["fantasy"]["headers"] == {"Authorization": "Bearer tok"}


def test_chat_stream_events():
    lines = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__fantasy__evaluate_trade"}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Accept."}]}},
        {"type": "result", "result": "Accept.", "is_error": False},
    ]
    proc = SimpleNamespace(stdout=[json.dumps(x) + "\n" for x in lines] + ["garbage\n"])
    evs = list(server.events(proc))
    assert evs[0] == {"type": "status", "text": "Evaluating the trade…"}
    assert evs[-1] == {"type": "done", "text": "Accept.", "error": False}


def test_chat_server_rejects_other_sites_and_missing_token():
    class Fake(server.ChatHandler):
        port, token = 8765, "secret"

        def __init__(self, host, token=""):
            self.headers = {"Host": host, "X-Chat-Token": token}
            self.path, self.sent = "/api/chat", None

        def _send(self, status, body, ctype):
            self.sent = status

    for host, token in (("evil.example:8765", "secret"), ("127.0.0.1:8765", "wrong"), ("127.0.0.1:8765", "")):
        h = Fake(host, token)
        h.do_POST()
        assert h.sent == 403


def test_value_plays_use_market_price_and_model_judgement():
    from fantasybot.analysis.dynasty import Asset, TeamAssets
    from fantasybot.analysis.trade import value_plays

    def teams(vals):
        return {tid: TeamAssets(tid, f"Team {tid}", assets=[Asset(n, v, v, "WR") for n, v in players]) for tid, players in vals.items()}

    market = teams({"1": [("Mine", 1000)], "2": [("Cheap Star", 1000), ("Overpriced", 1000)]})
    model = teams({"1": [("Mine", 1000)], "2": [("Cheap Star", 2000), ("Overpriced", 400)]})
    plays = value_plays(market, model, "Team 1")
    assert [(p["you_give"], p["you_get"]) for p in plays] == [(["Mine"], ["Cheap Star"])]  # even at market, a big win by model
    assert plays[0]["their_edge_at_market"] == "+0%" and plays[0]["your_edge_by_model"] == "+50%"


def test_player_key_matches_spellings():
    from fantasybot.analysis.names import player_key

    assert player_key("Marvin Harrison Jr.") == player_key("Marvin Harrison Jr") == player_key("marvin harrison")
    assert player_key("Kenneth Walker III") == player_key("Kenneth Walker")


def test_dashboard_routes_are_locked_down(cfg):
    import io

    class Fake(server.ChatHandler):
        port, token = 8765, "secret"

        def __init__(self, path, token="secret", host="127.0.0.1:8765"):
            self.headers = {"Host": host, "X-Chat-Token": token, "Content-Length": "2"}
            self.path, self.rfile, self.sent = path, io.BytesIO(b"{}"), None

        def _send(self, status, body, ctype):
            self.sent = (status, body)

    Fake.cfg, Fake.tools = cfg, tools.Tools(cfg)
    for path, token in (("/api/players", "wrong"), ("/api/players", "")):
        h = Fake(path, token)
        h.do_GET()
        assert h.sent[0] == 403
    h = Fake("/api/nonsense")
    h.do_GET()
    assert h.sent[0] == 404
    h = Fake("/api/refresh")
    h.do_GET()
    assert h.sent[0] == 200
    page = Fake("/")
    page.do_GET()
    assert page.sent[0] == 200 and b"secret" in page.sent[1] and b"Fantasy Dashboard" in page.sent[1]
    elsewhere = Fake("/", host="evil.example:8765")
    elsewhere.do_GET()
    assert elsewhere.sent[0] == 404


TWO = ("leagues:\n  - name: Football League\n    platform: sleeper\n    league_id: '111'\n    sport: nfl\n    my_team: Team 2\n    dynasty: true\n"
       "  - name: Hoops League\n    platform: espn\n    league_id: '222'\n    sport: nba\n    my_team: Hoopers\n")


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(TWO)
    (tmp_path / "prompts").mkdir()
    for name in ("chat.md", "trade.md", "draft_plan.md"):
        (tmp_path / "prompts" / name).write_text(f"# {name}\n")
    cfg = load_config("config.yaml")
    cfg.prompt_dir = str(tmp_path / "prompts")
    return cfg


def test_a_chat_can_only_see_and_use_its_own_league(two):
    t = tools.Tools(two)
    scope = tools.Scope("Football League", "nfl")
    listed = {x["name"]: x["inputSchema"] for x in tools.handle(t, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, scope)["result"]["tools"]}
    assert "evaluate_trade" in listed and all("league" not in sch["properties"] for sch in listed.values())  # nothing to choose: it is fixed
    # Asking for the other league by name is refused, in any spelling, and the answer says nothing about it.
    for other in ("Hoops League", "hoops", "HOOPS LEAGUE"):
        text, failed = tools._call(t, "league_overview", {"league": other}, scope)
        assert failed and "limited to Football League" in text and "Hoopers" not in text
    # The league list shows this league only.
    assert [x["league"] for x in json.loads(tools._call(t, "list_leagues", {}, scope)[0])] == ["Football League"]


def test_a_basketball_chat_gets_only_the_tools_that_apply(two):
    t = tools.Tools(two)
    scope = tools.Scope("Hoops League", "nba")
    names = {x["name"] for x in tools.handle(t, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, scope)["result"]["tools"]}
    assert names == {"list_leagues", "league_report", "past_posts", "streaming_plan"}
    text, failed = tools._call(t, "evaluate_trade", {"partner": "x"}, scope)
    assert failed and "unknown tool" in text
    assert [x["league"] for x in json.loads(tools._call(t, "list_leagues", {}, scope)[0])] == ["Hoops League"]


def test_the_streaming_plan_is_a_basketball_tool_for_its_own_league(two, monkeypatch):
    t = tools.Tools(two)
    football = {x["name"] for x in tools.handle(t, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, tools.Scope("Football League", "nfl"))["result"]["tools"]}
    assert "streaming_plan" not in football
    scope = tools.Scope("Hoops League", "nba")
    assert tools._call(t, "streaming_plan", {"league": "Football League"}, scope)[1]  # another league is refused
    asked = []
    monkeypatch.setattr("fantasybot.stream.streaming_plan", lambda cfg, league=None: asked.append(league) or {"league": league})
    text, failed = tools._call(t, "streaming_plan", {}, scope)
    assert not failed and asked == ["Hoops League"]  # the league comes from the chat's scope
    assert tools._call(t, "streaming_plan", {}, tools.Scope("Football League", "nfl"))[1]


def test_each_chat_prompt_names_only_its_own_league(two):
    football, hoops = two.leagues
    fb, hp = server.system_prompt(two, football, True), server.system_prompt(two, hoops, False)
    assert "Football League" in fb and "Hoops League" not in fb and "Hoopers" not in fb
    assert "Hoops League" in hp and "Football League" not in hp and "Team 2" not in hp
    assert "trade.md" in fb and "trade.md" not in hp  # the football guides are not in a basketball chat


def test_a_conversation_stays_in_its_league(tmp_path):
    log = server.ChatSessions(tmp_path / "s.json")
    assert log.league_of("a") is None
    log.record("a", "Football League")
    assert server.ChatSessions(tmp_path / "s.json").league_of("a") == "Football League"  # survives a restart


def test_tools_fail_closed_without_a_league(cfg):
    t = tools.Tools(cfg)
    text, failed = tools._call(t, "past_posts", {}, None)
    assert failed and "no league" in text
    listed = tools.handle(t, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)["result"]["tools"]
    assert listed == []


def test_unscoped_tool_server_needs_a_league(monkeypatch):
    with pytest.raises(SystemExit):
        tools.main([])  # --league is required


def test_forget_matches_the_whole_league_name(two):
    t = tools.Tools(two)
    for key in ("league:Football League", "personal:Football League:Team 2", "league:Hoops League", "league:Football League 2"):
        t._cache[key] = (0, object())
    t.forget("Football League")
    assert set(t._cache) == {"league:Hoops League", "league:Football League 2"}


def test_scope_token_ends_with_the_message(two):
    import io

    class Fake(server.ChatHandler):
        port, token = 8765, "launch"

        def __init__(self, auth):
            raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
            self.headers = {"Host": "127.0.0.1:8765", "Authorization": auth, "Content-Length": str(len(raw))}
            self.rfile, self.path, self.sent = io.BytesIO(raw), "/mcp", None

        def _send(self, status, body, ctype):
            self.sent = (status, body)

    Fake.tools, Fake.scopes = tools.Tools(two), {"tok": tools.Scope("Hoops League", "nba")}
    ok = Fake("Bearer tok"); ok.do_POST()
    assert ok.sent[0] == 200 and {x["name"] for x in json.loads(ok.sent[1])["result"]["tools"]} == {"list_leagues", "league_report", "past_posts", "streaming_plan"}
    Fake.scopes.pop("tok")  # what happens when the message ends
    gone = Fake("Bearer tok"); gone.do_POST()
    assert gone.sent[0] == 401
    launch = Fake("Bearer launch"); launch.do_POST()
    assert launch.sent[0] == 401  # the page token never reaches the tools


def test_the_weekly_plan_page_and_data_are_locked_down(two, monkeypatch):
    import io

    class Fake(server.ChatHandler):
        port, token = 8765, "secret"

        def __init__(self, path, token="secret", host="127.0.0.1:8765"):
            self.headers = {"Host": host, "X-Chat-Token": token, "Content-Length": "2"}
            self.path, self.rfile, self.sent = path, io.BytesIO(b"{}"), None

        def _send(self, status, body, ctype):
            self.sent = (status, body)

    Fake.cfg, Fake.tools = two, tools.Tools(two)
    asked = []
    monkeypatch.setattr("fantasybot.stream.streaming_plan", lambda cfg, league=None: asked.append(league) or {"league": league, "moves": []})
    page = Fake("/stream?league=Hoops%20League")
    page.do_GET()
    assert page.sent[0] == 200 and b"secret" in page.sent[1] and b"Hoops League" in page.sent[1] and b"Weekly Plan" in page.sent[1]
    for token in ("wrong", ""):
        denied = Fake("/api/stream?league=Hoops%20League", token)
        denied.do_GET()
        assert denied.sent[0] == 403
    elsewhere = Fake("/api/stream?league=Hoops%20League", host="evil.example:8765")
    elsewhere.do_GET()
    assert elsewhere.sent[0] == 403 and not asked
    ok = Fake("/api/stream?league=Hoops%20League")
    ok.do_GET()
    assert ok.sent[0] == 200 and json.loads(ok.sent[1]) == {"league": "Hoops League", "moves": []} and asked == ["Hoops League"]
    Fake("/api/stream?league=Hoops%20League").do_GET()
    assert asked == ["Hoops League"]  # the second look came from the cache
    again = Fake("/api/stream?league=Hoops%20League&refresh=1")
    again.do_GET()
    assert asked == ["Hoops League", "Hoops League"]  # Refresh refetches
    # The dashboard sends ESPN basketball leagues to the plan, and the draft board links to it.
    dashboard = Fake("/")
    dashboard.do_GET()
    assert b'"/stream?league="' in dashboard.sent[1]


def test_a_page_that_left_before_the_answer_is_not_an_error(two):
    class Gone(server.ChatHandler):
        def __init__(self, fail_at):
            self.fail_at, self.wfile = fail_at, self
            self.headers = {}

        def _maybe(self, where):
            if where == self.fail_at:
                raise BrokenPipeError(32, "Broken pipe")

        send_response = lambda self, status: None  # noqa: E731
        send_header = lambda self, key, value: None  # noqa: E731
        end_headers = lambda self: self._maybe("headers")  # noqa: E731
        write = lambda self, body: self._maybe("body")  # noqa: E731

    for where in ("headers", "body"):
        Gone(where)._send(200, b"{}", "application/json")  # no traceback in the terminal


def test_the_football_dashboard_does_not_answer_for_other_sports(two):
    import io

    class Fake(server.ChatHandler):
        port, token = 8765, "secret"

        def __init__(self, route):
            self.headers = {"Host": "127.0.0.1:8765", "X-Chat-Token": "secret", "Content-Length": "2"}
            self.path, self.rfile, self.sent = route, io.BytesIO(b"{}"), None

        def _send(self, status, body, ctype):
            self.sent = (status, body)

    Fake.cfg, Fake.tools = two, tools.Tools(two)
    for route in ("players", "me", "summary", "teams"):
        h = Fake(f"/api/{route}?league=Hoops%20League")
        h.do_GET()
        assert h.sent[0] == 400 and b"football" in h.sent[1] and b"Weekly Plan" in h.sent[1]
    h = Fake("/api/refresh?league=Hoops%20League")
    h.do_GET()
    assert h.sent[0] == 200  # clearing a league's cache is fine for any sport
    page = Fake("/")
    page.do_GET()
    assert b"if (goBoard()) return;" in page.sent[1]  # picking a basketball league leaves the dashboard without calling football's API
