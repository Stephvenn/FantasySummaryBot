"""Saving the history branch keeps every run's record fields and never fails on a harmless clash."""

import json
import os
import subprocess
import sys
from pathlib import Path

from fantasybot.history import merge_records

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "save-history.sh"
RECORD = "my-league/2026/week01-recap.json"
BOARD = "my-league/board.json"
ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "TOKEN": "dummy",
       "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}


def test_merge_keeps_this_runs_fields():
    assert merge_records({"message": "old", "writer": "gemini"}, {"message": "new", "writer": "claude"}) == {"message": "new", "writer": "claude"}


def test_merge_keeps_fields_only_the_other_run_filled_in():
    upstream = {"message": "a", "posted_at": "2026-09-10T12:00:00+00:00", "pickem": {"poll": 1}, "sent_chunks": 2}
    mine = {"message": "b", "posted_at": None}
    assert merge_records(upstream, mine) == {"message": "b", "posted_at": "2026-09-10T12:00:00+00:00", "pickem": {"poll": 1}, "sent_chunks": 2}


def test_merge_keeps_an_empty_field_neither_run_filled_in():
    assert merge_records({"posted_at": None}, {"posted_at": None, "message": "b"}) == {"posted_at": None, "message": "b"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True, env=ENV).stdout


def write(folder: Path, name: str, data: dict) -> None:
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(data, indent=1, ensure_ascii=False))


def run_checkout(tmp_path: Path, origin: Path, name: str) -> Path:
    workdir = tmp_path / name
    workdir.mkdir()
    git(workdir, "clone", "-q", "-b", "history", str(origin), "history")
    return workdir


def test_clashing_saves_keep_the_other_runs_posted_at_and_this_runs_board(tmp_path):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "history")
    write(seed, RECORD, {"label": "week01-recap", "message": "first draft", "posted_at": None})
    write(seed, BOARD, {"week": 0})
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", str(origin), "history")

    poster, writer = run_checkout(tmp_path, origin, "poster"), run_checkout(tmp_path, origin, "writer")
    write(poster / "history", RECORD, {"label": "week01-recap", "message": "first draft", "posted_at": "2026-09-10T12:00:00+00:00"})
    write(poster / "history", BOARD, {"week": 1})
    write(writer / "history", RECORD, {"label": "week01-recap", "message": "rewritten", "posted_at": None})
    write(writer / "history", BOARD, {"week": 2})

    for workdir in (poster, writer):
        subprocess.run(["bash", str(SCRIPT), "save"], cwd=workdir, check=True, env=ENV)

    saved = tmp_path / "saved"
    saved.mkdir()
    git(saved, "clone", "-q", "-b", "history", str(origin), "history")
    assert json.loads((saved / "history" / RECORD).read_text()) == {
        "label": "week01-recap", "message": "rewritten", "posted_at": "2026-09-10T12:00:00+00:00"}
    assert json.loads((saved / "history" / BOARD).read_text()) == {"week": 2}


def test_the_first_save_ever_starts_the_history_branch(tmp_path):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    workdir = tmp_path / "run"
    (workdir / "history").mkdir(parents=True)
    git(workdir / "history", "init", "-q", "-b", "history")  # the workflows' "Start history branch" step
    git(workdir / "history", "remote", "add", "origin", str(origin))
    write(workdir / "history", RECORD, {"label": "week01-recap", "posted_at": "2026-09-10T12:00:00+00:00"})
    subprocess.run(["bash", str(SCRIPT), "save"], cwd=workdir, check=True, env=ENV, timeout=60)
    assert "history" in git(tmp_path, "--git-dir", str(origin), "branch", "--list")
