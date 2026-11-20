"""Building blocks shared by every entry point (posts, trade and draft tools, chat):
connect to a league, write a message with the AI, and explain failures plainly."""

from __future__ import annotations

import re
import sys

import requests

from .config import Config, LeagueConfig
from .net import BudgetExceeded, redact
from .writer.checks import humanize_fields, repetition_problems, strip_em_dashes, strip_filler, style_tells, unsupported_claims, unsupported_numbers
from .writer.guards import guard_problems, last_resort, sanitize, split_long_paragraphs
from .writer.verify import build_review_request, parse_review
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


def fact_check(write, league: str, writer: str, facts: dict, text: str) -> str:
    """A second pass by the same model in a different role: an editor who reads the post next to the data and makes the small
    corrections itself, removing or fixing only what the data doesn't support. If the edit looks too big to trust, or the
    reviewer fails, the post goes out as it is (the cheaper deterministic checks have already run)."""
    system, ask = build_review_request(facts, text)
    try:
        changes, edited = parse_review(write(ask, system=system), text)
    except Exception as e:
        print(redact(f"[{league}] {writer} fact-check unavailable: {e}"), file=sys.stderr)
        return text
    if edited:
        print(f"[{league}] fact-check fixed {len(changes)}: " + " | ".join(c[:90] for c in changes), file=sys.stderr)
        return edited
    return text


class WriterUnavailable(RuntimeError):
    """Every AI writer failed (a usage limit, an outage), and the config says not to post the plain template instead."""


def _safely(fn, *args) -> list:
    """A bug in one check must never throw away a good draft."""
    try:
        return fn(*args)
    except Exception as e:
        print(redact(f"[checks] {getattr(fn, '__name__', 'check')} failed: {type(e).__name__}: {e}"), file=sys.stderr)
        return []


def post_problems(text: str, facts: dict) -> dict[str, list[str]]:
    return {"numbers": _safely(unsupported_numbers, text, facts), "claims": _safely(unsupported_claims, text, facts),
            "style": _safely(style_tells, text, facts), "rules": _safely(guard_problems, text, facts),
            "repeats": _safely(repetition_problems, text, facts)}


def feedback_for(found: dict[str, list[str]]) -> str:
    notes = ""
    if found["rules"]:
        notes += "\n\nThese sentences break the league's hard rules (no player values, no hint of whose team is whose or who built the bot, the right vocabulary " \
                 "for this sport and league format, no home field, no talk about the data). Remove or rewrite each:\n- " + "\n- ".join(found["rules"])
    if found["style"]:
        notes += "\n\nYour previous draft has patterns that read as AI-written or leak the data's names. Fix them without changing the facts: " + "; ".join(found["style"]) + "."
    if found.get("repeats"):
        notes += "\n\nYour previous draft repeats the league's earlier posts. Keep the facts but change the writing: " + "; ".join(found["repeats"]) + "."
    if found["numbers"]:
        notes += f"\n\nYour previous draft used these numbers, which are not in the data: {', '.join(found['numbers'])}. Use only numbers from the data."
    if found["claims"]:
        notes += "\n\nThese statements in your previous draft contradict the data:\n- " + "\n- ".join(found["claims"]) + "\nFix or remove them."
    return notes


def finalize(text: str, facts: dict) -> str:
    """The last line of defence, applied to every post (AI or template): strip pings, links, emails and dashes, turn leftover field names into plain
    words, and cut any sentence that still breaks a hard rule."""
    text = humanize_fields(strip_filler(strip_em_dashes(sanitize(text))), facts)
    text = last_resort(text, facts)
    return re.sub(r"\n{3,}", "\n\n", split_long_paragraphs(text)).strip()


def write_message(cfg: Config, lg: LeagueConfig, report: str, facts: dict, writers: list[str]) -> tuple[str, str]:
    """Try each AI writer in order, then the plain template. Returns (text with tables, writer used).

    The draft is checked, and sent back up to twice with exactly what is wrong; a failed retry keeps the draft already in hand. A second AI
    pass then fact-checks it, and finalize() removes anything that still breaks a hard rule."""
    if writers:
        system, user = build_request(cfg.prompt_for(lg, report, (facts.get("league") or {}).get("dynasty")), facts)
    last_error = ""
    for name in writers:
        try:
            write = lambda u, system=system: WRITERS[name].write(system, u, cfg.model_for(name), cfg.temperature)  # noqa: E731
            text = write(user)
            for _ in range(2):
                found = post_problems(text, facts)
                if not any(found.values()):
                    break
                print(f"[{lg.name}] {name} draft problems: " + ", ".join(f"{len(v)} {k}" for k, v in found.items() if v) + "; asking it to fix them", file=sys.stderr)
                try:
                    text = write(user + feedback_for(found) + "\n\nRewrite the whole post.\n\nPrevious draft:\n" + text)
                except Exception as e:  # keep the draft we have rather than fall back to the template
                    print(redact(f"[{lg.name}] {name} retry failed, keeping the draft: {e}"), file=sys.stderr)
                    break
            text = fact_check(write, lg.name, name, facts, text)
            return render_tables(finalize(text, facts), facts), name
        except Exception as e:
            last_error = redact(str(e))
            print(redact(f"[{lg.name}] {name} writer failed: {e}"), file=sys.stderr)
    if writers and cfg.fallback == "skip":
        raise WriterUnavailable(f"the AI writer failed ({last_error[:160]}), so no post was written. Not posting the plain template "
                                "(set writer.fallback: template in config.yaml to allow it).")
    return render_tables(finalize(write_fallback(facts), facts), facts), "template"
