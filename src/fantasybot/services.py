"""Building blocks shared by every entry point (posts, trade and draft tools, chat):
connect to a league, write a message with the AI, and explain failures plainly."""

from __future__ import annotations

import sys

import requests

from .config import Config, LeagueConfig
from .net import BudgetExceeded, redact
from .writer.checks import unsupported_numbers
from .writer.common import build_request
from .writer.fallback import write_fallback
from .writer.registry import WRITERS
from .writer.tables import render_tables


def make_provider(lg: LeagueConfig):
    if lg.platform == "sleeper":
        from .providers.sleeper import SleeperProvider

        return SleeperProvider(lg.league_id)
    if lg.platform == "espn":
        from .providers.espn import EspnProvider

        return EspnProvider(
            lg.league_id,
            sport=lg.sport,
            season=lg.resolved_season(),
            espn_s2=lg.secret("ESPN_S2"),
            swid=lg.secret("ESPN_SWID"),
        )
    raise SystemExit(f"Unknown platform {lg.platform!r} (use 'espn' or 'sleeper')")


def friendly_error(e: Exception) -> str:
    """One plain sentence for the failures people actually hit, else the error itself (secrets redacted)."""
    text = f"{type(e).__name__}: {e}"
    if "espn_s2 and swid are required" in text or "ESPNAccessDenied" in text:
        return ("This ESPN league is private: add your ESPN_S2 and ESPN_SWID cookies "
                "(to .env when running on your computer, or as GitHub secrets for the scheduled posts).")
    if "ESPNInvalidLeague" in text or "ESPNUnknownError" in text:
        return "ESPN didn't recognise this league: check league_id and season in config.yaml."
    if isinstance(e, BudgetExceeded):
        return f"Stopped to stay under an API limit: {e}"
    if isinstance(e, requests.ConnectionError):
        return "Couldn't reach the fantasy platform (no internet, or it's down). Try again shortly."
    if isinstance(e, requests.HTTPError) and e.response is not None and e.response.status_code == 404:
        return "The platform says this league doesn't exist: check league_id in config.yaml."
    return redact(text)


def usable_writers(cfg: Config, args) -> list[str]:
    """Configured AI writers that are set up on this machine, in preference order."""
    return [] if args.no_llm else [w for w in cfg.writers if WRITERS[w].available()]


def write_message(cfg: Config, lg: LeagueConfig, report: str, facts: dict, writers: list[str]) -> tuple[str, str]:
    """Try each AI writer in order, then the plain template. Returns (text with tables, writer used).

    If the AI quotes a decimal number that isn't in the data (a misread score or average),
    it gets one chance to fix it."""
    if writers:
        system, user = build_request(cfg.prompt_for(lg, report), facts)
    for name in writers:
        try:
            write = lambda u: WRITERS[name].write(system, u, cfg.model_for(name), cfg.temperature)  # noqa: E731
            text = write(user)
            wrong = unsupported_numbers(text, facts)
            if wrong:
                print(f"[{lg.name}] {name} used numbers not in the data ({', '.join(wrong)}); asking it to fix them", file=sys.stderr)
                text = write(user + f"\n\nYour previous draft used these numbers, which are not in the data: {', '.join(wrong)}. "
                             "Rewrite the post using only numbers from the data.\n\nPrevious draft:\n" + text)
            return render_tables(text, facts), name
        except Exception as e:
            print(redact(f"[{lg.name}] {name} writer failed: {e}"), file=sys.stderr)
    return render_tables(write_fallback(facts), facts), "template"
