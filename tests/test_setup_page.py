"""The setup page writes a config.yaml the bot accepts, and its own node tests pass."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from fantasybot.config import load_config

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

BUILD = """
const S = require(process.argv[1]);
process.stdout.write(S.buildConfig(JSON.parse(process.argv[2])));
"""

CASES = [
    dict(name="7G Dynasty", platform="sleeper", id="1401004659988004864", sport="nfl", writer="gemini"),
    dict(name="Office Hoops", platform="espn", id="123456", sport="nba", writer="claude", myTeam="Dave's Team"),
    dict(name="Dave's \"Dynasty\": #1", platform="espn", id="792227136", sport="nfl", writer="gemini",
         myTeam="Team: #1 \U0001F3C8", context="  - last place\twears a jersey\n\n# not a comment\nsay \"hi\": ok\r\n"),
    dict(name="Test", platform="sleeper", id="99999999", sport="nba", writer="gemini", context="Line one\nline two"),
    dict(name="Personal Stuff", platform="espn", id="5", sport="mlb", writer="gemini"),
    dict(name="\U0001F3C8\U0001F3C8", platform="espn", id="5", sport="wnba", writer="claude"),
]


def build(case: dict) -> str:
    out = subprocess.run([NODE, "-e", BUILD, str(ROOT / "docs" / "setup" / "setup.js"), json.dumps(case)],
                         capture_output=True, text=True, check=True)
    return out.stdout


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_generated_config_loads_with_exactly_one_league(case, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(build(case))
    cfg = load_config(path)
    assert len(cfg.leagues) == 1
    lg = cfg.leagues[0]
    assert (lg.platform, lg.league_id, lg.sport) == (case["platform"], case["id"], case["sport"])
    assert lg.reports == ["recap", "preview", "gameday", "wrapped"]
    assert cfg.writers == [case["writer"]]
    assert lg.shared_webhook_ok
    if case.get("myTeam"):
        assert lg.my_team == case["myTeam"]
    if case.get("context"):
        assert lg.context.splitlines()[0] == case["context"].strip().splitlines()[0].replace("\t", " ").strip()


def test_generated_webhook_secret_reaches_the_one_league(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(build(CASES[0]))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/x")
    monkeypatch.delenv("FANTASYBOT_TEST", raising=False)
    assert load_config(path).leagues[0].webhook_url("recap") == "https://discord.com/api/webhooks/1/x"


def test_page_node_tests_pass():
    run = subprocess.run([NODE, "--test", str(ROOT / "tests" / "setup_page" / "setup.test.js")], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-1000:]
