"""Writes the post with Claude via the Claude Code CLI (`claude -p`), using your Claude subscription.

No API key or per-call fees: it runs on whatever account `claude` is logged into.
Locally that's your normal login; on GitHub Actions it's a long-lived token from
`claude setup-token`, stored as the CLAUDE_CODE_OAUTH_TOKEN secret. Calls count
toward your plan's usage limits like any other Claude Code session.

The CLI runs with every tool disabled, no MCP servers and no saved session, from an
empty temp directory, so it can only read the prompt and write text back.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time

from ..net import budget, env_without_secrets, redact
from .common import WriterError

DEFAULT_MODEL = "sonnet"  # or "opus" for the strongest writing (uses more of your plan)
TIMEOUT = 600  # a long post plus the full league data can take a while on a busy day


def available() -> bool:
    return shutil.which("claude") is not None


def _env() -> dict[str, str]:
    """The environment Claude Code runs with: no secrets except its own login token
    (Discord webhooks, ESPN cookies and API keys stay out), and that token cleaned up:
    tokens pasted into a secret often pick up a line break where the terminal wrapped them."""
    env = env_without_secrets(keep=("CLAUDE_CODE_OAUTH_TOKEN",))
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        env["CLAUDE_CODE_OAUTH_TOKEN"] = "".join(env["CLAUDE_CODE_OAUTH_TOKEN"].split())
    return env


def _run(cmd, input=None, capture_output=None, text=None, timeout=None, cwd=None, env=None):
    """subprocess.run with a timeout that actually works for a program that starts children: the whole process group is killed.

    (With plain subprocess.run, killing only the parent leaves the children holding the output pipe open, and the call then waits
    forever instead of timing out; one hung for 23 minutes.)"""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd, env=env, start_new_session=True)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.communicate()  # reap it; the pipes close now that the whole group is gone
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def write(system: str, user: str, model: str, temperature: float | None = None, sleep=time.sleep, run=_run) -> str:
    """`temperature` is accepted for a uniform writer interface; the CLI doesn't expose it."""
    cmd = [
        "claude", "-p",
        "--output-format", "text",
        "--model", model,
        "--system-prompt", system,
        "--tools", "",  # no file, shell or web access
        "--strict-mcp-config",  # and no MCP servers
        "--no-session-persistence",
    ]
    last_err = "unknown error"
    for attempt in range(2):
        budget.spend("claude", sleep)
        try:
            with tempfile.TemporaryDirectory() as empty_dir:
                r = run(cmd, input=user, capture_output=True, text=True, timeout=TIMEOUT, cwd=empty_dir, env=_env())
        except (subprocess.TimeoutExpired, OSError) as e:
            last_err = type(e).__name__
        else:
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
            last_err = (r.stderr or r.stdout or f"exit code {r.returncode}").strip()[-300:]
        sleep(30 * (attempt + 1))
    raise WriterError(redact(f"Claude Code failed: {last_err}"))
