"""Writes the post with Claude via the Claude Code CLI (`claude -p`), using your Claude subscription."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from ..net import budget, env_without_secrets, redact
from .common import WriterError

DEFAULT_MODEL = "sonnet"
TIMEOUT = 600
_announced: set[str] = set()


def available() -> bool:
    return shutil.which("claude") is not None


def _env() -> dict[str, str]:
    """The environment Claude Code runs with."""
    env = env_without_secrets(keep=("CLAUDE_CODE_OAUTH_TOKEN",))
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        env["CLAUDE_CODE_OAUTH_TOKEN"] = "".join(env["CLAUDE_CODE_OAUTH_TOKEN"].split())
    return env


def _run(cmd, input=None, capture_output=None, text=None, timeout=None, cwd=None, env=None):
    """subprocess.run with a timeout that actually works for a program that starts children: the whole process group is killed."""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd, env=env, start_new_session=True)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _post(stdout: str) -> tuple[str, str]:
    """(post, error) from `--output-format json`, naming the model that wrote it the first time it is used."""
    try:
        out = json.loads(stdout)
    except ValueError:
        return stdout.strip(), ""
    if out.get("is_error"):
        return "", str(out.get("result") or out.get("subtype") or "error")
    reads = lambda u: sum(u.get(k, 0) for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"))  # noqa: E731
    usage = out.get("modelUsage") or {}
    model = max(usage, key=lambda m: reads(usage[m]), default=None)
    if model and model not in _announced:
        _announced.add(model)
        print(f"[claude] writing with {model}", file=sys.stderr)
    return str(out.get("result") or "").strip(), ""


def write(system: str, user: str, model: str, temperature: float | None = None, sleep=time.sleep, run=_run) -> str:
    """`temperature` is accepted for a uniform writer interface; the CLI doesn't expose it."""
    cmd = [
        "claude", "-p",
        "--output-format", "json",
        "--model", model,
        "--system-prompt", system,
        "--tools", "",
        "--strict-mcp-config",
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
            post, problem = _post(r.stdout) if r.returncode == 0 else ("", "")
            if post:
                return post
            last_err = (problem or r.stderr or r.stdout or f"exit code {r.returncode}").strip()[-300:]
        sleep(30 * (attempt + 1))
    raise WriterError(redact(f"Claude Code failed: {last_err}"))
