"""The workflows hand each league's webhook to the jobs that post, and only to them."""

import re
from pathlib import Path

import pytest

from fantasybot.config import load_config

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
POSTING = ("post.yml", "manual.yml")
NOT_POSTING = ("write.yml", "review.yml", "preview.yml", "ci.yml")
OWN = {"PERSONAL", "TEST"}
SHARED = "URL"


def webhooks(workflow: str) -> set[str]:
    """The DISCORD_WEBHOOK_<KEY> secrets a workflow hands to a step, comments ignored."""
    text = (WORKFLOWS / workflow).read_text()
    keys = set()
    for line in text.splitlines():
        if (hit := re.match(r"\s*DISCORD_WEBHOOK_(\w+):\s*\$\{\{\s*secrets\.DISCORD_WEBHOOK_(\w+)\s*\}\}", line)):
            assert hit[1] == hit[2], f"{workflow}: DISCORD_WEBHOOK_{hit[1]} reads a different secret, DISCORD_WEBHOOK_{hit[2]}"
            keys.add(hit[1])
    return keys - OWN


def leagues():
    return [lg for lg in load_config(ROOT / "config.yaml").leagues if lg.reports]


@pytest.mark.parametrize("workflow", POSTING)
def test_every_posting_league_has_its_webhook(workflow):
    missing = {lg.env_key for lg in leagues()} - webhooks(workflow)
    assert not missing, f"{workflow} is missing " + ", ".join(f"DISCORD_WEBHOOK_{k}" for k in sorted(missing))


@pytest.mark.parametrize("workflow", POSTING)
def test_no_webhook_for_a_league_that_is_gone(workflow):
    known = {lg.env_key for lg in load_config(ROOT / "config.yaml").leagues}
    stale = webhooks(workflow) - known - {SHARED}
    assert not stale, f"{workflow} hands out webhooks for leagues not in config.yaml: {sorted(stale)}"


@pytest.mark.parametrize("workflow", NOT_POSTING)
def test_jobs_that_never_post_to_a_league_get_no_league_webhook(workflow):
    assert not webhooks(workflow), f"{workflow} must not see a league's webhook"


@pytest.mark.parametrize("workflow", POSTING)
def test_posting_workflows_hand_over_the_single_league_webhook(workflow):
    assert SHARED in webhooks(workflow), f"{workflow} must pass DISCORD_WEBHOOK_URL so a one-league fork needs no workflow edits"


PICKEM_READERS = ("write.yml", "post.yml", "manual.yml")


def secret_steps(workflow: str, name: str) -> int:
    return len(re.findall(rf"^\s*{name}:\s*\$\{{\{{\s*secrets\.{name}\s*\}}\}}", (WORKFLOWS / workflow).read_text(), re.M))


@pytest.mark.parametrize("name", ["LEAGUE_PRIVATE", "PICKEM_ID_KEY"])
@pytest.mark.parametrize("workflow", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_pickem_secrets_reach_only_the_jobs_that_read_the_pickem(workflow, name):
    assert secret_steps(workflow, name) == (1 if workflow in PICKEM_READERS else 0)
