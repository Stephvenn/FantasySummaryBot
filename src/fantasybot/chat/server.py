"""Local chat UI: a web page on your Mac where you talk to Claude about your leagues.

    python -m fantasybot.chat            (then open the printed link)

Each message runs Claude Code (`claude -p`) on your own Claude login, so there's no
API fee; it counts toward your plan's usage like any Claude Code session. Claude
gets no shell, file or web access, only the read-only league tools in chat/tools.py,
which this server hosts itself (at /mcp), so league data stays loaded between messages.
Claude Code runs without any of your secrets (ESPN cookies, webhooks); only this
server has them, to fetch league data.

The server listens on 127.0.0.1 only, accepts requests only with the per-launch
token baked into the page and only for its own address, so other websites and
other computers can't use it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from ..config import Config, load_config
from ..history import slug
from ..net import budget, redact
from ..writer.claude_code import _env
from .tools import SYNCED_HISTORY, Scope, Tools, handle

ROOT = Path(__file__).resolve().parents[3]  # the repo folder
PAGE = Path(__file__).with_name("page.html")
DASHBOARD = Path(__file__).with_name("dashboard.html")
BOARD = Path(__file__).with_name("board.html")
STREAM = Path(__file__).with_name("stream.html")
TIMEOUT = 300
MAX_MESSAGE = 8000
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TOOL_STATUS = {
    "list_leagues": "Checking your leagues",
    "league_overview": "Ranking every team",
    "team_roster": "Looking at a roster",
    "evaluate_trade": "Evaluating the trade",
    "find_trades": "Searching for trades",
    "league_report": "Pulling standings, scores and odds",
    "past_posts": "Reading past posts",
    "draft_plan": "Simulating the draft",
    "lineup_check": "Checking your lineup",
    "waiver_targets": "Scanning the waiver wire",
    "buy_low": "Looking for buy-low targets",
    "scout_rivals": "Scouting the league",
    "watchlist": "Checking your watchlist",
    "season_wrapped": "Reviewing the whole season",
    "model_vs_market": "Comparing our model with the market",
    "injury_news": "Looking up injury news",
}
GIT_TIMEOUT = 60


def system_prompt(cfg: Config, lg, dynasty: bool | None = None) -> str:
    """The prompt for a chat about ONE league: the chat prompt for its sport and format (prompts/<sport>-<dynasty|redraft>/chat.md,
    then prompts/<sport>/chat.md, then prompts/chat.md), the football trade and draft guides when it is a football league, and
    that league alone. Nothing about any other league is ever in it."""
    prompts = Path(cfg.prompt_dir)
    parts = [cfg.prompt_path(lg, "chat", dynasty).read_text()]
    if (lg.sport or "").lower() == "nfl":
        for title, name in (("Trade advice guide", "trade.md"), ("Draft advice guide", "draft_plan.md")):
            parts.append(f"# {title} (when a tool returns that kind of data)\n\n" + (prompts / name).read_text())
    fmt = {True: "dynasty", False: "redraft"}.get(dynasty, "")
    parts.append(f"# This chat's league\n\n- {lg.name} ({lg.platform} {lg.sport.upper()}{', ' + fmt if fmt else ''}); user's team: {lg.my_team or 'unknown, ask'}\n"
                 "This chat is about this league only. Your tools are limited to it.")
    return "\n\n".join(parts)


def claude_command(cfg: Config, lg, dynasty: bool | None, session: str, resume: bool, port: int, scope_token: str) -> list[str]:
    tools = {"fantasy": {"type": "http", "url": f"http://127.0.0.1:{port}/mcp", "headers": {"Authorization": f"Bearer {scope_token}"}}}
    return [
        "claude", "-p",
        "--output-format", "stream-json", "--verbose",
        "--model", cfg.model_for("claude"),
        "--system-prompt", system_prompt(cfg, lg, dynasty),
        "--tools", "",  # no shell, files or web
        "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": tools}),
        "--allowedTools", "mcp__fantasy",  # only the league tools, without asking
        *(["--resume", session] if resume else ["--session-id", session]),
    ]


class ChatSessions:
    """Which league each conversation belongs to, kept on disk. A conversation can only be continued in the league it started in,
    so what one league's chat has seen can never be carried into another's."""

    def __init__(self, path: Path):
        self.path, self._lock = path, threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def league_of(self, session: str) -> str | None:
        with self._lock:
            return self._load().get(session)

    def record(self, session: str, league: str) -> None:
        with self._lock:
            data = self._load()
            data[session] = league
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data))


def events(proc: subprocess.Popen):
    """Turn Claude Code's stream into chat events: tool status lines, then the answer."""
    for line in proc.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    name = block.get("name", "").removeprefix("mcp__fantasy__")
                    yield {"type": "status", "text": TOOL_STATUS.get(name, "Working") + "…"}
                elif block.get("type") == "text" and block.get("text", "").strip():
                    yield {"type": "draft", "text": block["text"]}
        elif ev.get("type") == "result":
            yield {"type": "done", "text": ev.get("result") or "", "error": bool(ev.get("is_error"))}
            return


def sync_history(root: Path, folder: Path) -> str:
    """Download the latest saved posts from the repo's `history` branch into `folder` (a git worktree)."""
    git = lambda *a, cwd=root: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, timeout=GIT_TIMEOUT,  # noqa: E731
                                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    try:
        if git("fetch", "-q", "origin", "history").returncode:
            return "couldn't reach GitHub; using the posts already on this computer"
        if (folder / ".git").exists():
            r = git("checkout", "-q", "--detach", "origin/history", cwd=folder)
        elif folder.exists() and any(folder.iterdir()):
            return f"{folder.name}/ exists but isn't from git; leaving it alone"
        else:
            r = git("worktree", "add", "-q", "--detach", str(folder), "origin/history")
        return "past posts are up to date" if r.returncode == 0 else "couldn't update past posts: " + r.stderr.strip()[-200:]
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"couldn't update past posts ({type(e).__name__})"


class ChatHandler(BaseHTTPRequestHandler):
    cfg: Config
    token: str
    port: int
    tools: Tools
    scopes: dict  # per-message tool access: a random token -> the one league (Scope) that message may read
    sessions: ChatSessions

    def log_message(self, *args) -> None:  # keep the terminal quiet
        pass

    def _host_ok(self) -> bool:
        # Blocks DNS-rebinding: a page on another site that resolves to 127.0.0.1 still sends its own Host.
        return self.headers.get("Host") in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page navigated away or was closed before the answer was ready: nobody is waiting for it

    def _authorized(self, header: str = "X-Chat-Token", prefix: str = "") -> bool:
        return self._host_ok() and secrets.compare_digest(self.headers.get(header, ""), prefix + self.token)

    def _json(self, value, status: int = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(value).encode(), "application/json")

    def do_GET(self) -> None:
        path, _, query = self.path.partition("?")
        params = {k: v[0] for k, v in parse_qs(query).items()}
        if path == "/api/league":
            return self._league_data(params.get("name", ""))
        if path == "/api/board":
            return self._board(params.get("league") or None)
        if path == "/api/stream":
            return self._stream(params.get("league") or None, params.get("refresh") == "1")
        if path.startswith("/api/"):
            return self._dashboard(path.removeprefix("/api/"), params)
        if path == "/mcp":
            return self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"", "text/plain")  # no server-to-client stream
        pages = {"/": DASHBOARD, "/chat": PAGE, "/board": BOARD, "/stream": STREAM}
        if not self._host_ok() or path not in pages:
            return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
        leagues = [{"name": lg.name, "team": lg.my_team, "platform": lg.platform, "sport": lg.sport, "values": lg.values} for lg in self.cfg.leagues]
        page = pages[path].read_text().replace("__TOKEN__", self.token).replace("__LEAGUES__", json.dumps(leagues).replace("<", "\\u003c"))
        self._send(HTTPStatus.OK, page.encode(), "text/html; charset=utf-8")

    def _board(self, league: str | None) -> None:
        """Draft board from the platform's own projections, for any sport (nba.py)."""
        if not self._authorized():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        from ..nba import nba_board
        from ..services import friendly_error

        budget.new_run()
        try:
            self._json(nba_board(self.cfg, league))
        except Exception as e:
            self._json({"error": friendly_error(e)}, HTTPStatus.BAD_REQUEST)

    def _stream(self, league: str | None, refresh: bool) -> None:
        """This week's add/drop plan for one basketball league (stream.py); cached like the chat's data."""
        if not self._authorized():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        from ..services import friendly_error

        budget.new_run()
        try:
            self._json(self.tools.streaming_plan(league, refresh=refresh))
        except (LookupError, ValueError) as e:
            self._json({"error": str(e).strip("'")}, HTTPStatus.BAD_REQUEST)
        except Exception as e:
            self._json({"error": friendly_error(e)}, HTTPStatus.BAD_REQUEST)

    def _dashboard(self, name: str, params: dict) -> None:
        """The dashboard's data (dashboard.py), one league at a time; boards are cached like the chat's data."""
        if not self._authorized():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        from ..services import friendly_error

        league = params.pop("league", None) or None
        team = params.pop("team", None) or None
        handlers = {
            "summary": lambda b: b.summary(),
            "players": lambda b: b.players(),
            "teams": lambda b: b.teams(),
            "roster": lambda b: b.roster(team),
            "me": lambda b: b.me(team),
            "ideas": lambda b: b.ideas(team, params.get("partner") or None),
            "trade": lambda b: b.trade(team, params["partner"], params.get("give", []), params.get("get", [])),
            "draft": lambda b: b.draft(**params),
        }
        if name == "refresh":
            self.tools.forget(league)
            return self._json({"ok": True})
        if name not in handlers:
            return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
        try:  # these tools run on football data (FantasyCalc, nflverse): for another sport they would only return football players
            from ..trade import pick_league

            lg = pick_league(self.cfg, league)
        except LookupError as e:
            return self._json({"error": str(e).strip("'")}, HTTPStatus.BAD_REQUEST)
        if lg.sport != "nfl":
            return self._json({"error": f"{lg.name} is a {lg.sport.upper()} league, and the dashboard is for football leagues. Use its Weekly Plan or Draft board page."},
                              HTTPStatus.BAD_REQUEST)
        budget.new_run()
        try:
            self._json(handlers[name](self.tools.board(league)))
        except (LookupError, KeyError, TypeError) as e:
            self._json({"error": str(e).strip("'")}, HTTPStatus.BAD_REQUEST)
        except Exception as e:
            self._json({"error": friendly_error(e)}, HTTPStatus.BAD_REQUEST)

    def _league_data(self, name: str) -> None:
        """Rosters for the trade builder: every team's players and picks with values."""
        if not self._authorized():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        try:
            data = self.tools._league(name or None)
        except Exception as e:
            from ..services import friendly_error

            return self._json({"error": friendly_error(e)}, HTTPStatus.BAD_REQUEST)
        self._json({
            "league": data.lg.name,
            "your_team": data.lg.my_team,
            "teams": [{"name": t.name, "assets": [{"label": a.label, "position": a.position, "value": a.value if data.dynasty else a.redraft}
                                                   for a in t.assets if (a.value if data.dynasty else a.redraft)]}
                      for t in data.assets.values()],
        })

    def _mcp(self) -> None:
        """The league tools over MCP's HTTP transport (JSON responses), for this server's own Claude Code runs."""
        bearer = self.headers.get("Authorization", "")
        scope = next((sc for tok, sc in list(self.scopes.items()) if secrets.compare_digest(bearer, "Bearer " + tok)), None)
        if not (self._host_ok() and scope):
            return self._send(HTTPStatus.UNAUTHORIZED, b"unauthorized", "text/plain")
        try:
            msg = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1_000_000)))
        except ValueError:
            return self._send(HTTPStatus.BAD_REQUEST, b"bad request", "text/plain")
        batch = msg if isinstance(msg, list) else [msg]
        replies = [r for r in (handle(self.tools, m, scope) for m in batch if isinstance(m, dict)) if r is not None]
        if not replies:
            return self._send(HTTPStatus.ACCEPTED, b"", "text/plain")  # notifications only
        self._json(replies if isinstance(msg, list) else replies[0])

    def do_POST(self) -> None:
        if self.path == "/mcp":
            return self._mcp()
        if self.path.startswith("/api/") and self.path != "/api/chat":
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 64_000)) or b"{}")
            except ValueError:
                return self._send(HTTPStatus.BAD_REQUEST, b"bad request", "text/plain")
            return self._dashboard(self.path.removeprefix("/api/"), body if isinstance(body, dict) else {})
        if self.path != "/api/chat" or not self._authorized():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        budget.new_run()  # API limits count per message in this long-running server
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 64_000)))
            message = str(body.get("message") or "").strip()[:MAX_MESSAGE]
            session = str(body.get("session") or "")
            league_name = str(body.get("league") or "")
        except ValueError:
            return self._send(HTTPStatus.BAD_REQUEST, b"bad request", "text/plain")
        if not message:
            return self._send(HTTPStatus.BAD_REQUEST, b"empty message", "text/plain")
        try:
            lg = self.cfg.league(league_name) if league_name else None
        except LookupError:
            lg = None
        if lg is None:
            return self._send(HTTPStatus.BAD_REQUEST, b"choose a league for this chat", "text/plain")
        resume = bool(UUID.fullmatch(session))
        if resume and self.sessions.league_of(session) != lg.name:
            # Unknown, or started in another league: never resumed here.
            return self._send(HTTPStatus.CONFLICT, b"this conversation belongs to a different league; start a new chat", "text/plain")
        session = session if resume else str(uuid.uuid4())
        self.sessions.record(session, lg.name)
        try:
            dynasty = self.tools._league(lg.name).dynasty
        except Exception:
            dynasty = lg.dynasty
        scope_token = secrets.token_urlsafe(24)
        self.scopes[scope_token] = Scope(lg.name, lg.sport)

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        workdir = ROOT / ".cache" / "chat" / slug(lg.name)  # Claude Code keeps chat sessions (and any memory) per folder: one empty folder per league
        workdir.mkdir(parents=True, exist_ok=True)
        errors = tempfile.TemporaryFile("w+")  # a file, not a pipe, so a chatty stderr can't stall Claude
        proc = subprocess.Popen(
            claude_command(self.cfg, lg, dynasty, session, resume, self.port, scope_token), cwd=workdir, env=_env(), text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
        )
        timer = threading.Timer(TIMEOUT, proc.kill)
        timer.start()
        try:
            proc.stdin.write(message)
            proc.stdin.close()
            self._emit({"type": "session", "id": session})
            done = False
            for ev in events(proc):
                done = done or ev["type"] == "done"
                self._emit(ev)
            if not done:
                proc.wait()
                errors.seek(0)
                err = redact(errors.read().strip()[-400:]) or "Claude Code stopped without answering (timed out?)"
                self._emit({"type": "done", "text": err, "error": True})
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page was closed or the chat cleared; stop Claude
        finally:
            self.scopes.pop(scope_token, None)  # this message's tool access ends with it
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            errors.close()

    def _emit(self, ev: dict) -> None:
        self.wfile.write((json.dumps(ev) + "\n").encode())
        self.wfile.flush()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot.chat", description="Chat with Claude about your leagues, in your browser")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open the page automatically")
    p.add_argument("--no-sync", action="store_true", help="don't download the latest past posts from GitHub")
    args = p.parse_args(argv)
    if not shutil.which("claude"):
        sys.exit("Claude Code isn't installed: npm install -g @anthropic-ai/claude-code, then run `claude` once to log in.")
    os.chdir(ROOT)  # config, prompts and .env are relative to the repo
    cfg = load_config("config.yaml")
    budget.configure(cfg.limits)
    if not args.no_sync:
        threading.Thread(target=lambda: print("History:", sync_history(ROOT, ROOT / SYNCED_HISTORY), flush=True), daemon=True).start()
    handler = type("Handler", (ChatHandler,), {"cfg": cfg, "token": secrets.token_urlsafe(24), "port": args.port, "tools": Tools(cfg), "scopes": {},
                                              "sessions": ChatSessions(ROOT / ".cache" / "chat-sessions.json")})
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Fantasy chat running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
