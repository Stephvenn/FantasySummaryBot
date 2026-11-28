from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml


PRIVATE_REPORTS = {"personal"}  # for you only (lineup check, waiver targets, ...); run on your computer, never on GitHub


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
    dynasty: bool | None = None  # None = detect from the platform (Sleeper marks dynasty leagues)
    my_team: str | None = None  # your team's name: the default side for the trade tool, chat and personal report
    watchlist: list[str] = field(default_factory=list)  # players to track in your personal report
    undroppable: list[str] = field(default_factory=list)  # basketball streaming plan: players it never suggests dropping
    keep_top: int = 30  # ...and neither anyone ranked this high in the league by recent form
    lookahead: float = 0.5  # how much next week's points count next to this week's when choosing moves (0 = only this week)
    reserve_moves: int = 1  # acquisitions held back until Thursday, for an injury, unless a move is clearly worth one
    long_term: float = 0.0  # how much the rest of the season (keeper value above a streamed spot) counts in the plan; off by default, see README
    values: str = "fantasycalc"  # player values for trades, drafts, waivers and the outlook: fantasycalc (market) or model (ours)
    shared_webhook_ok: bool = True  # load_config turns this off when there are several leagues: they never share a channel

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

    def is_dynasty(self, provider) -> bool:
        return self.dynasty if self.dynasty is not None else provider.info().dynasty

    def webhook_url(self, report: str | None = None) -> str | None:
        """Where a report posts. Private reports only ever go to your personal webhook, never the league's."""
        if report in PRIVATE_REPORTS:
            return self.secret("DISCORD_WEBHOOK_PERSONAL")
        if os.environ.get("FANTASYBOT_TEST") == "1":  # --test: only ever your own server (test, else personal), never a league's webhook
            return os.environ.get("DISCORD_WEBHOOK_TEST") or self.secret("DISCORD_WEBHOOK_PERSONAL")
        # Each league posts to its own channel. The shared DISCORD_WEBHOOK_URL is only for a config with a single league; with several, a
        # league whose own secret is missing gets no webhook (and fails loudly) instead of posting into another league's channel.
        own = os.environ.get(f"DISCORD_WEBHOOK_{self.env_key}")
        if own:
            return own
        return (os.environ.get("DISCORD_WEBHOOK_URL") or None) if self.shared_webhook_ok else None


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
    fallback: str = "skip"  # when the AI writer fails: "skip" (post nothing, fail loudly) or "template" (post the plain list)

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
        """The prompt file for this league's style. A league's own `prompts:` override wins. Otherwise the most specific file that
        exists: prompts/<sport>-<dynasty|redraft>/<report>.md (e.g. nfl-redraft), then prompts/<sport>/<report>.md, then
        prompts/<report>.md, so a new sport or format needs only the files that differ."""
        if league.prompts.get(report):
            return Path(league.prompts[report])
        root = Path(self.prompt_dir)
        style = f"{league.sport}-{'dynasty' if dynasty else 'redraft'}"
        for folder in (style, league.sport):
            candidate = root / folder / f"{report}.md"
            if candidate.exists():
                return candidate
        return root / f"{report}.md"

    def prompt_for(self, league: LeagueConfig, report: str, dynasty: bool | None = None) -> str:
        path = self.prompt_path(league, report, dynasty)
        if not path.exists():
            raise SystemExit(f"Prompt file not found: {path}")
        text = path.read_text()
        style = Path(self.prompt_dir) / "_style.md"  # shared writing rules, appended to every league post prompt
        return text + (style.read_text() if style.exists() and report not in ("chat", "trade", "draft_plan") else "")


RESERVED_KEYS = {"PERSONAL", "TEST", "URL"}  # DISCORD_WEBHOOK_<KEY> would be your private, test or shared webhook


def check_league_identities(leagues: list[LeagueConfig]) -> None:
    """Leagues must never be mistaken for one another: no reserved or repeated names (they name secrets and history folders)
    and no league listed twice."""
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
    """Secrets for running on your own computer: KEY=value lines in a gitignored .env file.
    Variables already set (e.g. GitHub secrets) win."""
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


def load_config(path: str | Path = "config.yaml") -> Config:
    path = find_config(path).resolve()
    load_env_file(path.parent / ".env")
    raw = yaml.safe_load(path.read_text()) or {}
    writer = raw.get("writer") or {}
    discord = raw.get("discord") or {}
    leagues = []
    for lg in raw.get("leagues") or []:
        lg = dict(lg)
        lg["league_id"] = str(lg["league_id"])
        lg["reminders"] = [str(r) for r in lg.get("reminders") or [] if r]  # skip blank "- " entries
        lg["undroppable"] = [str(x) for x in lg.get("undroppable") or [] if x]
        lg["context"] = (lg.get("context") or "").strip()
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
        "fallback": writer.get("fallback"),
    }
    if options["fallback"] not in (None, "skip", "template"):
        raise SystemExit(f"writer.fallback must be skip or template, not {options['fallback']!r}")
    # Only pass what's set, so the dataclass defaults above are the single source of truth.
    cfg = Config(leagues=leagues, **{k: v for k, v in options.items() if v is not None})
    # Relative folders are relative to config.yaml, wherever the command is run from.
    cfg.prompt_dir = str(path.parent / cfg.prompt_dir)
    cfg.history_dir = str(path.parent / cfg.history_dir)
    return cfg
