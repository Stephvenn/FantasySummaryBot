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

    def secret(self, name: str, shared: str | None = None) -> str | None:
        """This league's own secret (e.g. ESPN_S2_WORK_LEAGUE), else the shared one (ESPN_S2)."""
        return os.environ.get(f"{name}_{self.env_key}") or os.environ.get(shared or name)

    def webhook_url(self) -> str | None:
        return self.secret("DISCORD_WEBHOOK", shared="DISCORD_WEBHOOK_URL")


@dataclass
class Config:
    leagues: list[LeagueConfig]
    writers: list[str] = field(default_factory=lambda: ["gemini"])  # tried in order, then the plain template
    models: dict[str, str] = field(default_factory=dict)  # writer name -> model; defaults per writer module
    temperature: float = 0.9
    prompt_dir: str = "prompts"
    discord_username: str | None = None
    discord_avatar_url: str | None = None
    limits: dict[str, dict[str, float]] = field(default_factory=dict)  # see net.DEFAULT_LIMITS
    history_dir: str = "history"
    previous_posts: int = 2  # how many earlier posts the AI sees for continuity

    def league(self, name: str) -> LeagueConfig:
        for lg in self.leagues:
            if lg.name == name:
                return lg
        raise SystemExit(f"No league named {name!r} in config. Options: {[l.name for l in self.leagues]}")

    def model_for(self, writer: str) -> str:
        from .writer.registry import WRITERS

        return self.models.get(writer) or WRITERS[writer].DEFAULT_MODEL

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
    history = raw.get("history") or {}
    writers = writer.get("provider") or ["gemini"]
    writers = [writers] if isinstance(writers, str) else list(writers)
    from .writer.registry import WRITERS

    unknown = [w for w in writers if w not in WRITERS]
    if unknown:
        raise SystemExit(f"Unknown writer.provider {unknown}; choose from {list(WRITERS)}")
    models = dict(writer.get("models") or {})
    if writer.get("model"):  # single `model:` applies to the first writer
        models.setdefault(writers[0], writer["model"])
    options = {
        "writers": writers,
        "models": models,
        "temperature": writer.get("temperature"),
        "prompt_dir": writer.get("prompt_dir"),
        "discord_username": discord.get("username"),
        "discord_avatar_url": discord.get("avatar_url"),
        "limits": raw.get("limits"),
        "history_dir": history.get("dir"),
        "previous_posts": history.get("previous_posts"),
    }
    # Only pass what's set, so the dataclass defaults above are the single source of truth.
    return Config(leagues=leagues, **{k: v for k, v in options.items() if v is not None})
