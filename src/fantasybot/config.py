from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml


@dataclass
class LeagueConfig:
    name: str
    platform: str  # "espn" or "sleeper"
    league_id: str
    sport: str = "nfl"
    season: int | None = None
    reports: list[str] = field(default_factory=lambda: ["recap", "preview"])
    context: str = ""
    reminders: list[str] = field(default_factory=list)
    prompts: dict[str, str] = field(default_factory=dict)

    @property
    def env_key(self) -> str:
        return re.sub(r"[^A-Z0-9]", "_", self.name.upper())

    def resolved_season(self, today: date | None = None) -> int:
        """ESPN wants the season year. NBA/NHL seasons are labelled by the year they end."""
        if self.season:
            return self.season
        today = today or date.today()
        if self.sport == "nfl":
            return today.year if today.month >= 3 else today.year - 1
        if self.sport in ("nba", "nhl"):
            return today.year + 1 if today.month >= 9 else today.year
        return today.year

    def webhook_url(self) -> str | None:
        return os.environ.get(f"DISCORD_WEBHOOK_{self.env_key}") or os.environ.get("DISCORD_WEBHOOK_URL")


@dataclass
class Config:
    leagues: list[LeagueConfig]
    model: str = "gemini-flash-latest"
    temperature: float = 0.9
    prompt_dir: str = "prompts"
    discord_username: str | None = None
    discord_avatar_url: str | None = None

    def league(self, name: str) -> LeagueConfig:
        for lg in self.leagues:
            if lg.name == name:
                return lg
        raise SystemExit(f"No league named {name!r} in config. Options: {[l.name for l in self.leagues]}")

    def prompt_for(self, league: LeagueConfig, report: str) -> str:
        path = Path(league.prompts.get(report) or Path(self.prompt_dir) / f"{report}.md")
        if not path.exists():
            raise SystemExit(f"Prompt file not found: {path}")
        return path.read_text()


def load_config(path: str | Path = "config.yaml") -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}
    writer = raw.get("writer") or {}
    discord = raw.get("discord") or {}
    leagues = []
    for lg in raw.get("leagues") or []:
        lg = dict(lg)
        lg["league_id"] = str(lg["league_id"])
        lg["reminders"] = [str(r) for r in lg.get("reminders") or [] if r]  # skip blank "- " entries
        lg["context"] = (lg.get("context") or "").strip()
        leagues.append(LeagueConfig(**lg))
    return Config(
        leagues=leagues,
        model=writer.get("model", "gemini-flash-latest"),
        temperature=float(writer.get("temperature", 0.9)),
        prompt_dir=writer.get("prompt_dir", "prompts"),
        discord_username=discord.get("username"),
        discord_avatar_url=discord.get("avatar_url"),
    )
