"""A tiny fake 4-team Sleeper league: 5 regular-season weeks, weeks 1-3 played, now week 4."""

from __future__ import annotations

import pytest

from fantasybot.net import DEFAULT_LIMITS, budget
from fantasybot.providers.sleeper import SleeperProvider


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test: fresh call budget with no pacing delays, and a temp working dir so history/ and .cache/ never land in the repo."""
    budget.configure({k: {"min_interval": 0} for k in DEFAULT_LIMITS})
    monkeypatch.chdir(tmp_path)
    for var in ("GEMINI_API_KEY", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(var, raising=False)

@pytest.fixture(autouse=True)
def no_real_injury_feed(monkeypatch):
    """The streaming plan reads ESPN's public injuries feed: tests never reach it (they say what it returns when they need it)."""
    monkeypatch.setattr("fantasybot.stream._injury_feed", lambda: {})
    # Nor Sleeper's full players list, which the trade tool reads for injury notes.
    import fantasybot.news as news
    real = news.injured_players
    monkeypatch.setattr(news, "injured_players", lambda cache, fetch=news._fetch: {} if fetch is news._fetch else real(cache, fetch))


PAIRS = {1: [(1, 2), (3, 4)], 2: [(1, 3), (2, 4)], 3: [(1, 4), (2, 3)], 4: [(1, 2), (3, 4)], 5: [(1, 3), (2, 4)]}
SCORES = {
    1: {1: 120.5, 2: 100.0, 3: 90.0, 4: 130.0},
    2: {1: 110.0, 2: 95.0, 3: 111.0, 4: 80.0},
    3: {1: 140.0, 2: 99.5, 3: 100.0, 4: 70.0},
}
PLAYERS = {
    f"p{r}{i}": {"full_name": f"Player {r}{i}", "position": "RB" if i < 2 else "WR", "team": "KC", "injury_status": "Questionable" if (r, i) == (2, 0) else None}
    for r in range(1, 5)
    for i in range(3)
}


def _record(rid: int) -> dict:
    w = l = 0
    pf = pa = 0.0
    for week, pairs in PAIRS.items():
        if week not in SCORES:
            continue
        for a, b in pairs:
            if rid in (a, b):
                opp = b if rid == a else a
                me, them = SCORES[week][rid], SCORES[week][opp]
                w += me > them
                l += me < them
                pf += me
                pa += them
    return {"wins": w, "losses": l, "ties": 0, "fpts": int(pf), "fpts_decimal": round((pf % 1) * 100), "fpts_against": int(pa), "fpts_against_decimal": round((pa % 1) * 100)}


def fake_routes() -> dict:
    routes = {
        "/league/111": {"name": "Test League", "season": "2026", "sport": "nfl", "status": "in_season", "settings": {"playoff_week_start": 6, "playoff_teams": 2, "leg": 4, "waiver_type": 2, "type": 2, "draft_rounds": 2},
                       "roster_positions": ["QB", "RB", "WR", "SUPER_FLEX", "BN", "BN"], "scoring_settings": {"rec": 0.5}},
        "/state/nfl": {"week": 4},
        "/league/111/users": [{"user_id": f"u{r}", "display_name": f"owner{r}", "metadata": {"team_name": f"Team {r}"}} for r in range(1, 5)],
        "/league/111/rosters": [{"roster_id": r, "owner_id": f"u{r}", "settings": _record(r), "players": [f"p{r}{i}" for i in range(3)]} for r in range(1, 5)],
        "/league/111/traded_picks": [{"season": "2027", "round": 1, "roster_id": 4, "previous_owner_id": 4, "owner_id": 1}],
        "/players/nfl": PLAYERS,
        "/league/111/drafts": [{"draft_id": "D1", "status": "complete", "type": "snake", "settings": {"teams": 4}}],
        "/draft/D1/picks": [
            {"pick_no": n, "round": (n - 1) // 4 + 1, "roster_id": (n - 1) % 4 + 1, "player_id": f"p{(n - 1) % 4 + 1}{(n - 1) // 4}",
             "metadata": {"first_name": "Player", "last_name": f"{(n - 1) % 4 + 1}{(n - 1) // 4}", "position": "RB", "team": "KC"}}
            for n in range(1, 9)
        ],
    }
    for week, pairs in PAIRS.items():
        entries = []
        for mid, (a, b) in enumerate(pairs, 1):
            for r in (a, b):
                pts = SCORES.get(week, {}).get(r, 0)
                entries.append({
                    "roster_id": r, "matchup_id": mid, "points": pts,
                    "starters": [f"p{r}0", f"p{r}1"], "players": [f"p{r}0", f"p{r}1", f"p{r}2"],
                    "players_points": {f"p{r}0": pts * 0.6, f"p{r}1": pts * 0.4, f"p{r}2": pts * 0.5 if week in SCORES else 0},
                })
        routes[f"/league/111/matchups/{week}"] = entries
        routes[f"/league/111/transactions/{week}"] = []
    for week in range(max(PAIRS) + 1, 7):  # the playoffs (week 6): Sleeper answers before the bracket is set, with no matchup ids
        routes[f"/league/111/matchups/{week}"] = [{"roster_id": r, "matchup_id": None, "points": 0, "starters": [f"p{r}0", f"p{r}1"],
                                                   "players": [f"p{r}0", f"p{r}1", f"p{r}2"], "players_points": {}} for r in range(1, 5)]
        routes[f"/league/111/transactions/{week}"] = []
    routes["/league/111/transactions/3"] = [
        {"type": "waiver", "status": "complete", "roster_ids": [1], "adds": {"p12": 1}, "drops": {"p32": 1}, "settings": {"waiver_bid": 17}},
        {"type": "free_agent", "status": "failed", "roster_ids": [2], "adds": {"p22": 2}},
    ]
    return routes


@pytest.fixture
def sleeper(tmp_path):
    routes = fake_routes()
    return SleeperProvider("111", cache_dir=tmp_path, get=lambda path: routes[path])


@pytest.fixture
def cli_main(sleeper, tmp_path, monkeypatch):
    """Runs the CLI against the fake league (named "Test League") from a temp config.yaml."""
    from fantasybot import __main__ as cli

    (tmp_path / "config.yaml").write_text("leagues:\n  - name: Test League\n    platform: sleeper\n    league_id: '111'\n")
    monkeypatch.setattr(cli, "make_provider", lambda lg: sleeper)
    return lambda *args: cli.main(["--config", "config.yaml", *args])


def fake_fantasycalc(params):
    """FantasyCalc-shaped rows: player pXY is worth more for lower team numbers; Team 4's guys are young."""
    rows = [
        {"player": {"name": f"Player {r}{i}", "sleeperId": f"p{r}{i}", "position": "RB" if i < 2 else "WR", "maybeAge": 22.0 if r == 4 else 28.0},
         "value": 1000 * (5 - r) + 300 * (3 - i), "redraftValue": 900 * (5 - r), "trend30Day": 100 * (r - 2)}
        for r in range(1, 5) for i in range(3)
    ]
    picks = {"2027 1st": 2500, "2027 1st (Early)": 3000, "2027 1st (Mid)": 2500, "2027 1st (Late)": 2000, "2027 2nd": 800, "2028 1st": 2400, "2028 2nd": 700, "2029 1st": 2300, "2029 2nd": 650}
    return rows + [{"player": {"name": n, "position": "PICK"}, "value": v} for n, v in picks.items()]


@pytest.fixture(autouse=True)
def no_real_nflverse(monkeypatch):
    """The player model's data (nflverse downloads) is never fetched in tests."""
    from fantasybot.model import data

    def offline(path):
        raise ConnectionError(f"tests don't download {path}")

    monkeypatch.setattr(data, "_rows", offline)


@pytest.fixture(autouse=True)
def no_real_fantasycalc(monkeypatch):
    from fantasybot import values

    monkeypatch.setattr(values, "_http_values", fake_fantasycalc)


CONFIG = "leagues:\n  - name: Test League\n    platform: sleeper\n    league_id: '111'\n    my_team: Team 2\n"


@pytest.fixture
def cfg(tmp_path, sleeper, monkeypatch):
    """A config with the fake league (my_team: Team 2); the trade and draft tools use the fake provider."""
    from fantasybot import draftplan, trade
    from fantasybot.config import load_config

    (tmp_path / "config.yaml").write_text(CONFIG)
    monkeypatch.setattr(trade, "make_provider", lambda lg: sleeper)
    monkeypatch.setattr(draftplan, "make_provider", lambda lg: sleeper)
    return load_config("config.yaml")
