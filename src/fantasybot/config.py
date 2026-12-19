from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from .weeks import nfl_season


PRIVATE_REPORTS = {"personal"}


@dataclass
class LeagueConfig:
    name: str
    platform: str
    league_id: str
    sport: str = "nfl"
    season: int | None = None
    reports: list[str] = field(default_factory=lambda: ["recap", "preview"])
    context: str = ""
    reminders: list[str] = field(default_factory=list)
    prompts: dict[str, str] = field(default_factory=dict)
    dynasty: bool | None = None
    my_team: str | None = None
    watchlist: list[str] = field(default_factory=list)
    undroppable: list[str] = field(default_factory=list)
    keep_top: int = 30
    lookahead: float = 0.5
    reserve_moves: int = 1
    long_term: float = 0.0
    values: str = "fantasycalc"
    losers_bracket: bool = False
    pickem: dict[str, str] = field(default_factory=dict)
    draft_lottery: bool = False  # dynasty: non-playoff teams draw for the top rookie picks, playoff teams follow by reverse seed
    shared_webhook_ok: bool = True

    @property
    def env_key(self) -> str:
        return re.sub(r"[^A-Z0-9]", "_", self.name.upper())

    def resolved_season(self, today: date | None = None) -> int:
        """ESPN wants the season year."""
        if self.season:
            return self.season
        today = today or date.today()
        if self.sport == "nfl":
            return nfl_season(today)
        if self.sport in ("nba", "nhl"):
            return today.year + 1 if today.month >= 9 else today.year
        return today.year

    def secret(self, name: str, shared: str | None = None) -> str | None:
        """This league's own secret (e.g. ESPN_S2_WORK_LEAGUE), else the shared one (ESPN_S2)."""
        return os.environ.get(f"{name}_{self.env_key}") or os.environ.get(shared or name)

    def is_dynasty(self, provider) -> bool:
        return self.dynasty if self.dynasty is not None else provider.info().dynasty

    def webhook_url(self, report: str | None = None) -> str | None:
        if report in PRIVATE_REPORTS:
            return self.secret("DISCORD_WEBHOOK_PERSONAL")
        if os.environ.get("FANTASYBOT_TEST") == "1":
            return os.environ.get("DISCORD_WEBHOOK_TEST") or self.secret("DISCORD_WEBHOOK_PERSONAL")
        own = os.environ.get(f"DISCORD_WEBHOOK_{self.env_key}")
        if own:
            return own
        return (os.environ.get("DISCORD_WEBHOOK_URL") or None) if self.shared_webhook_ok else None


@dataclass
class Config:
    leagues: list[LeagueConfig]
    writers: list[str] = field(default_factory=lambda: ["gemini"])
    models: dict[str, str] = field(default_factory=dict)
    temperature: float = 0.9
    prompt_dir: str = "prompts"
    discord_username: str | None = None
    discord_avatar_url: str | None = None
    limits: dict[str, dict[str, float]] = field(default_factory=dict)
    history_dir: str = "history"
    previous_posts: int = 2
    fallback: str = "skip"

    def league(self, name: str) -> LeagueConfig:
        """Exact name, or a unique case-insensitive part of one (e.g. "espn")."""
        exact = [lg for lg in self.leagues if lg.name == name]
        partial = [lg for lg in self.leagues if name.lower() in lg.name.lower()]
        if exact or len(partial) == 1:
            return (exact or partial)[0]
        raise LookupError(f"No league matching {name!r} in config. Options: {[l.name for l in self.leagues]}")

    def model_for(self, writer: str) -> str:
        from .writer.registry import WRITERS

        return self.models.get(writer) or WRITERS[writer].DEFAULT_MODEL

    def prompt_path(self, league: LeagueConfig, report: str, dynasty: bool | None = None) -> Path:
        if league.prompts.get(report):
            return Path(league.prompts[report])
        root = Path(self.prompt_dir)
        style = f"{league.sport}-{'dynasty' if dynasty else 'redraft'}"
        for folder in (style, league.sport):
            candidate = root / folder / f"{report}.md"
            if candidate.exists():
                return candidate
        return root / f"{report}.md"

    def prompt_for(self, league: LeagueConfig, report: str, dynasty: bool | None = None, facts: dict | None = None) -> str:
        """The report's prompt, then the postseason rules when the facts have a bracket, then the house style."""
        path = self.prompt_path(league, report, dynasty)
        if not path.exists():
            raise SystemExit(f"Prompt file not found: {path}")
        text = path.read_text()
        root = Path(self.prompt_dir)
        playoffs = root / "_playoffs.md"
        if report in ("recap", "preview") and "bracket" in (facts or {}) and playoffs.exists():
            text += playoffs.read_text()
        rebrand = root / "_rebrand.md"
        if report in ("recap", "preview") and "rebrands" in (facts or {}) and rebrand.exists():
            text += rebrand.read_text()
        clinch = root / "_clinch.md"
        if report in ("recap", "preview") and "clinch_scenarios" in (facts or {}) and clinch.exists():
            text += clinch.read_text()
        callout = root / "_callouts.md"
        if report == "recap" and "callouts" in (facts or {}) and callout.exists():
            text += callout.read_text()
        pickem = root / "_pickem.md"
        if report == "recap" and "pickem" in (facts or {}) and pickem.exists():
            text += pickem.read_text()
        court = root / "_trade_court.md"
        if report == "recap" and "trade_court" in (facts or {}) and court.exists():
            text += court.read_text()
        notebook = root / "_notebook.md"
        if report in ("recap", "preview") and notebook.exists():
            text += notebook.read_text()
        style = root / "_style.md"
        return text + (style.read_text() if style.exists() and report not in ("chat", "trade", "draft_plan", "draft_live") else "")


RESERVED_KEYS = {"PERSONAL", "TEST", "URL"}


def check_league_identities(leagues: list[LeagueConfig]) -> None:
    """Leagues must never be mistaken for one another."""
    from .history import slug

    seen: dict[str, dict[str, str]] = {"secret name": {}, "history folder": {}, "league": {}}
    for lg in leagues:
        key = lg.env_key
        if not key.strip("_"):
            raise SystemExit(f"League name {lg.name!r} has no letters or digits, so it can't name a secret or a history folder")
        if key in RESERVED_KEYS or key.startswith("PERSONAL_"):
            raise SystemExit(f"League name {lg.name!r} would use the secret DISCORD_WEBHOOK_{key}, which is reserved for your private or test webhook. Rename the league.")
        for kind, ident in (("secret name", key), ("history folder", slug(lg.name)), ("league", f"{lg.platform}:{lg.sport}:{lg.league_id}")):
            if ident in seen[kind]:
                raise SystemExit(f"Leagues {seen[kind][ident]!r} and {lg.name!r} have the same {kind} ({ident}). Each league must be distinct.")
            seen[kind][ident] = lg.name


def load_env_file(path: str | Path) -> None:
    """Secrets for running on your own computer: KEY=value lines in a gitignored .env file."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text().splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and key not in os.environ:
            os.environ[key] = value.strip().strip("'\"")


REPO_ROOT = Path(__file__).resolve().parents[2]


def find_config(path: str | Path) -> Path:
    """`path` if it exists, else the repo's own config.yaml (so the short commands work from any folder)."""
    p = Path(path)
    return p if p.exists() or p.is_absolute() else REPO_ROOT / p


PRIVATE_KEYS = ("pickem",)


def load_private(folder: Path, names: list[str]) -> dict[str, dict]:
    """Per-league `pickem` (Discord ids) from private.yaml and the LEAGUE_PRIVATE secret (which wins), keyed by exact league name."""
    merged: dict[str, dict] = {}
    file = folder / "private.yaml"
    for source, text in (("private.yaml", file.read_text() if file.is_file() else ""), ("LEAGUE_PRIVATE", os.environ.get("LEAGUE_PRIVATE", ""))):
        data = yaml.safe_load(text) if text.strip() else {}
        if not isinstance(data, dict):
            raise SystemExit(f"{source} must map each league name to its settings")
        for name, entry in data.items():
            if name not in names:
                raise SystemExit(f"{source} has settings for {name!r}, which is not a league in config.yaml. Options: {names}")
            if not isinstance(entry, dict) or set(entry) - set(PRIVATE_KEYS):
                raise SystemExit(f"{source}: {name!r} may only set {', '.join(PRIVATE_KEYS)}")
            merged[name] = entry
    return merged


def load_config(path: str | Path = "config.yaml") -> Config:
    path = find_config(path).resolve()
    load_env_file(path.parent / ".env")
    raw = yaml.safe_load(path.read_text()) or {}
    private = load_private(path.parent, [lg["name"] for lg in raw.get("leagues") or []])
    writer = raw.get("writer") or {}
    discord = raw.get("discord") or {}
    leagues = []
    for lg in raw.get("leagues") or []:
        lg = dict(lg)
        for key, value in private.get(lg["name"], {}).items():
            if lg.get(key):
                raise SystemExit(f"{lg['name']}: {key} is set in config.yaml and in the private settings. Keep it in one place.")
            lg[key] = value
        lg["league_id"] = str(lg["league_id"])
        lg["reminders"] = [str(r) for r in lg.get("reminders") or [] if r]
        lg["undroppable"] = [str(x) for x in lg.get("undroppable") or [] if x]
        lg["context"] = (lg.get("context") or "").strip()
        lg["pickem"] = {str(user).lower(): str(owner) for user, owner in (lg.get("pickem") or {}).items()}
        if lg.get("values", "fantasycalc") not in ("fantasycalc", "model"):
            raise SystemExit(f"{lg['name']}: values must be fantasycalc or model, not {lg['values']!r}")
        leagues.append(LeagueConfig(**lg))
    check_league_identities(leagues)
    for lg in leagues:
        lg.shared_webhook_ok = len(leagues) == 1
    history = raw.get("history") or {}
    writers = writer.get("provider") or ["gemini"]
    writers = [writers] if isinstance(writers, str) else list(writers)
    from .writer.registry import WRITERS

    unknown = [w for w in writers if w not in WRITERS]
    if unknown:
        raise SystemExit(f"Unknown writer.provider {unknown}; choose from {list(WRITERS)}")
    models = dict(writer.get("models") or {})
    if writer.get("model"):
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
        "fallback": writer.get("fallback"),
    }
    if options["fallback"] not in (None, "skip", "template"):
        raise SystemExit(f"writer.fallback must be skip or template, not {options['fallback']!r}")
    cfg = Config(leagues=leagues, **{k: v for k, v in options.items() if v is not None})
    cfg.prompt_dir = str(path.parent / cfg.prompt_dir)
    cfg.history_dir = str(path.parent / cfg.history_dir)
    return cfg
