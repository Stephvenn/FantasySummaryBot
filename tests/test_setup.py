"""The setup wizard: looks the league up, edits copies of config.yaml and the workflows, never the real ones."""

import shutil
from pathlib import Path

import pytest
import yaml

from fantasybot import setup
from fantasybot.config import load_config
from fantasybot.models import LeagueInfo

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def repo(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    flows = tmp_path / ".github" / "workflows"
    flows.mkdir(parents=True)
    for name in setup.WORKFLOWS:
        shutil.copy(ROOT / ".github" / "workflows" / name, flows / name)
    return tmp_path


def found(sport="nfl", name="Sunday Funday"):
    return lambda lg: LeagueInfo(name=name, platform=lg.platform, sport=sport, season=2026, current_week=1, reg_season_weeks=14, playoff_teams=6)


def answers(*given):
    queue = list(given)
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return queue.pop(0)

    ask.prompts = prompts
    return ask


def wizard(repo, ask, lookup, *argv):
    lines = []
    setup.main(["--config", str(repo / "config.yaml"), *argv], ask=ask, out=lines.append, lookup=lookup)
    return "\n".join(lines)


def test_sleeper_league_is_added_with_comments_kept_and_workflow_lines_inserted(repo):
    before = (repo / "config.yaml").read_text()
    out = wizard(repo, answers("sleeper", "nfl", "999", "", "y", "y"), found())
    after = (repo / "config.yaml").read_text()
    assert "Found 'Sunday Funday', nfl 2026, week 1." in out
    entry = "  - name: Sunday Funday\n    platform: sleeper\n    league_id: '999'\n    sport: nfl\n    reports: [recap, preview]\n"
    assert entry in after and after.replace(entry, "") == before
    assert "# FantasySummaryBot configuration." in after
    added = load_config(repo / "config.yaml").leagues[-1]
    assert (added.name, added.platform, added.league_id, added.sport) == ("Sunday Funday", "sleeper", "999", "nfl")
    for name in ("write.yml", "review.yml"):
        assert "SUNDAY_FUNDAY" not in (repo / ".github" / "workflows" / name).read_text()
    for name in setup.POSTING:
        text = (repo / ".github" / "workflows" / name).read_text()
        assert "          DISCORD_WEBHOOK_SUNDAY_FUNDAY: ${{ secrets.DISCORD_WEBHOOK_SUNDAY_FUNDAY }}\n" in text
        assert text.index("DISCORD_WEBHOOK_SUNDAY_FUNDAY:") > text.index("DISCORD_WEBHOOK_ESPN_BASKETBALL:")
        assert text.index("DISCORD_WEBHOOK_SUNDAY_FUNDAY:") < text.index("DISCORD_WEBHOOK_TEST:") if "DISCORD_WEBHOOK_TEST:" in text else True
    assert "DISCORD_WEBHOOK_SUNDAY_FUNDAY   this league's own Discord webhook URL" in out
    print("\n" + out)


def test_espn_league_on_another_account_gets_its_own_cookie_lines(repo):
    out = wizard(repo, answers("espn", "nfl", "5150", "Work League", "y", "y", "y"), found(name="Work"))
    assert "ESPN_S2_WORK_LEAGUE and ESPN_SWID_WORK_LEAGUE" in out
    text = (repo / ".github" / "workflows" / "post.yml").read_text()
    for name in ("DISCORD_WEBHOOK_WORK_LEAGUE", "ESPN_S2_WORK_LEAGUE", "ESPN_SWID_WORK_LEAGUE"):
        assert f"          {name}: ${{{{ secrets.{name} }}}}\n" in text
    assert text.count("ESPN_S2_WORK_LEAGUE:") == 1
    for flow in ("write.yml", "review.yml"):
        text = (repo / ".github" / "workflows" / flow).read_text()
        assert "ESPN_S2_WORK_LEAGUE: ${{ secrets.ESPN_S2_WORK_LEAGUE }}" in text and "ESPN_SWID_WORK_LEAGUE:" in text
        assert "DISCORD_WEBHOOK_WORK_LEAGUE" not in text


def test_shared_espn_cookies_need_no_new_lines(repo):
    out = wizard(repo, answers("n", "y", "y"), found("nba", name="Work"), "--platform", "espn", "--sport", "nba", "--league-id", "77", "--name", "Hoops Two")
    text = (repo / ".github" / "workflows" / "manual.yml").read_text()
    assert "ESPN_S2_HOOPS_TWO" not in text and "DISCORD_WEBHOOK_HOOPS_TWO:" in text
    assert "your ESPN cookies" in out


def test_reserved_and_duplicate_names_are_refused_and_asked_again(repo):
    out = wizard(repo, answers("sleeper", "nfl", "999", "personal", "7G Dynasty League", "Good Name", "y", "n"), found())
    assert "reserved for your private or test webhook" in out
    assert "same secret name" in out
    assert [lg.name for lg in load_config(repo / "config.yaml").leagues][-1] == "Good Name"


def test_a_league_that_is_already_there_is_refused(repo):
    cfg = load_config(repo / "config.yaml")
    existing = cfg.leagues[0]
    with pytest.raises(SystemExit, match="already in config.yaml"):
        wizard(repo, answers(), found(), "--platform", existing.platform, "--sport", existing.sport, "--league-id", existing.league_id)
    assert (repo / "config.yaml").read_text().count(existing.league_id) == 1


def test_a_league_the_platform_does_not_know_is_not_added_unless_asked(repo):
    def missing(lg):
        raise LookupError("nope")

    before = (repo / "config.yaml").read_text()
    with pytest.raises(SystemExit):
        wizard(repo, answers("sleeper", "nfl", "1", "n"), missing)
    assert (repo / "config.yaml").read_text() == before


def test_the_sport_must_match_what_the_platform_reports(repo):
    with pytest.raises(SystemExit, match="nba league, not nfl"):
        wizard(repo, answers("sleeper", "nfl", "999"), found("nba"))


def test_declining_the_diff_writes_nothing(repo):
    before = {f: f.read_text() for f in (repo / "config.yaml", *(repo / ".github" / "workflows").iterdir())}
    with pytest.raises(SystemExit):
        wizard(repo, answers("sleeper", "nfl", "999", "", "n"), found())
    assert before == {f: f.read_text() for f in before}


def test_declining_the_workflow_diff_leaves_the_workflows_alone(repo):
    before = (repo / ".github" / "workflows" / "post.yml").read_text()
    out = wizard(repo, answers("sleeper", "nfl", "999", "", "y", "n"), found())
    assert (repo / ".github" / "workflows" / "post.yml").read_text() == before
    assert "Workflows unchanged" in out


def test_running_the_wizard_twice_for_the_same_workflow_lines_adds_them_once():
    text = "env:\n  PYTHONPATH: src\n  DISCORD_WEBHOOK_A: ${{ secrets.DISCORD_WEBHOOK_A }}\n  DISCORD_WEBHOOK_TEST: ${{ secrets.DISCORD_WEBHOOK_TEST }}\n"
    wanted = setup.secret_lines("B", False, False, True)
    once = setup.add_workflow_text(text, wanted)
    assert setup.add_workflow_text(once, wanted) == once
    assert once.index("DISCORD_WEBHOOK_B") < once.index("DISCORD_WEBHOOK_TEST")


def test_leagues_list_in_the_middle_of_a_file_and_odd_names():
    text = "# top\nleagues:\n  - name: A\n    platform: sleeper\n    league_id: '1'\n\n# next section\nother: 1\n"
    lg = setup.LeagueConfig(name="Dads: the #1 League", platform="sleeper", league_id="2")
    new = setup.add_league_text(text, setup.league_entry(lg))
    assert new.endswith("# next section\nother: 1\n") and "# top" in new
    assert [l["name"] for l in yaml.safe_load(new)["leagues"]] == ["A", "Dads: the #1 League"]
    assert setup.add_league_text("x: 1\n", setup.league_entry(lg)).endswith("leagues:\n" + setup.league_entry(lg))


def test_the_short_command_reaches_the_wizard(repo, monkeypatch, capsys):
    from fantasybot import __main__ as cli

    monkeypatch.setattr(setup, "default_lookup", found())
    monkeypatch.setattr("builtins.input", answers("sleeper", "nfl", "999", "", "n").__call__)
    with pytest.raises(SystemExit):
        cli.main(["setup", "--config", str(repo / "config.yaml")])
    assert "Found 'Sunday Funday'" in capsys.readouterr().out


def test_a_league_list_written_at_column_zero_stays_valid_yaml():
    import yaml
    from fantasybot.config import LeagueConfig
    from fantasybot.setup import add_league_text, league_entry
    text = "leagues:\n- name: Old League\n  platform: sleeper\n  league_id: '1'\n"
    out = yaml.safe_load(add_league_text(text, league_entry(LeagueConfig(name="New League", platform="espn", league_id="2"))))
    assert [lg["name"] for lg in out["leagues"]] == ["Old League", "New League"]
