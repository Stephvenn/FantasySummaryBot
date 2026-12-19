"""Building blocks shared by every entry point (posts, trade and draft tools, chat)."""

from __future__ import annotations

import re
import sys

import requests

from .config import Config, LeagueConfig
from .net import BudgetExceeded, redact
from .writer.checks import PLACEHOLDER, echoed_numbers, humanize_fields, overlong, prose, repetition_problems, strip_em_dashes, strip_filler, style_tells, unsupported_claims, unsupported_numbers
from .writer.guards import _team_names, guard_problems, last_resort, sanitize, split_long_paragraphs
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


def fact_check(write, league: str, writer: str, facts: dict, text: str, problems: str = "") -> str:
    """A second pass by the same model in a different role: checks the facts, fixes the listed problems, and returns only the edits."""
    system, ask = build_review_request(facts, text, problems)
    try:
        changes, edited = parse_review(write(ask, system=system), text)
    except Exception as e:
        print(redact(f"[{league}] {writer} fact-check unavailable: {e}"), file=sys.stderr)
        return text
    if edited:
        print(f"[{league}] editor fixed {len(changes)}: " + " | ".join(c[:90] for c in changes), file=sys.stderr)
        return edited
    return text


class WriterUnavailable(RuntimeError):
    """Every AI writer failed (a usage limit, an outage), and the config says not to post the plain template instead."""


def _safely(fn, *args) -> list:
    """A bug in one check must never throw away a good draft."""
    try:
        return fn(*args)
    except Exception as e:
        print(redact(f"[checks] {fn.__name__} failed: {type(e).__name__}: {e}"), file=sys.stderr)
        return []


WRITING_LIMITS = {"recap": 4500, "preview": 3000}
NOTEBOOK_MARK = "===NOTEBOOK==="
MAX_NOTEBOOK = 1500


def split_notebook(text: str) -> tuple[str, str | None]:
    """The post, and the season notebook the writer put after it (never posted)."""
    post, mark, notes = text.partition(NOTEBOOK_MARK)
    return (post.rstrip(), notes.strip()[:MAX_NOTEBOOK] or None) if mark else (text, None)


def post_problems(text: str, facts: dict) -> dict[str, list[str]]:
    return {"numbers": _safely(unsupported_numbers, text, facts), "claims": _safely(unsupported_claims, text, facts),
            "style": _safely(style_tells, text, facts), "rules": _safely(guard_problems, text, facts),
            "repeats": _safely(repetition_problems, text, facts), "echoes": _safely(echoed_numbers, text)}


TRIM_ASK = """This is your finished post, and it runs too long: {over}. Cut it to fit by deleting whole sentences, spread across
sections: the least interesting awards, moves and injury lines first, and any second telling of a story another section already
covers. Keep every heading, every {{{{PLACEHOLDER}}}} line, at least two storylines and the post's voice. Add nothing and reword
nothing. Output the whole shortened post and nothing else.

{post}"""


def trim(write, league: str, facts: dict, text: str, limit: int | None) -> str:
    """The writer cuts its own overlong post; kept only if it is shorter, keeps every heading and table and adds no unsupported number."""
    if not (over := overlong(text, limit)):
        return text
    try:
        cut, _ = split_notebook(write(TRIM_ASK.format(over=over[0], post=text)))
    except Exception as e:
        print(redact(f"[{league}] trim unavailable: {e}"), file=sys.stderr)
        return text
    headings = lambda t: re.findall(r"^#{1,3} .+$", t, re.M)  # noqa: E731
    if (len(cut) >= len(text) or set(PLACEHOLDER.findall(cut)) != set(PLACEHOLDER.findall(text)) or headings(cut) != headings(text)
            or set(unsupported_numbers(cut, facts)) - set(unsupported_numbers(text, facts))):
        print(f"[{league}] trim rejected; posting the longer draft ({over[0]})", file=sys.stderr)
        return text
    print(f"[{league}] trimmed: {over[0]} -> {len(prose(cut).strip()):,}", file=sys.stderr)
    return cut


def feedback_for(found: dict[str, list[str]]) -> str:
    notes = ""
    if found["rules"]:
        notes += "\n\nThese sentences break the league's hard rules (no player values, no hint of whose team is whose or who built the bot, the right vocabulary " \
                 "for this sport and league format, no home field, no talk about the data). Remove or rewrite each:\n- " + "\n- ".join(found["rules"])
    if found["style"]:
        notes += "\n\nThe draft has patterns that read as AI-written or leak the data's names. Fix them without changing the facts: " + "; ".join(found["style"]) + "."
    if found.get("repeats"):
        notes += "\n\nThe draft repeats the league's earlier posts. Keep the facts but change the writing: " + "; ".join(found["repeats"]) + "."
    if found.get("echoes"):
        notes += "\n\nThe draft says the same number in three or more sections. Keep each where it matters most and cut it (or its clause) from the rest:\n- " + "\n- ".join(found["echoes"])
    if found["numbers"]:
        notes += f"\n\nThe draft uses these numbers, which are not in the data: {', '.join(found['numbers'])}. Use only numbers from the data."
    if found["claims"]:
        notes += "\n\nThese statements in the draft contradict the data:\n- " + "\n- ".join(found["claims"]) + "\nFix or remove them."
    return notes


def finalize(text: str, facts: dict) -> str:
    """The last line of defence, applied to every post (AI or template)."""
    text = humanize_fields(strip_filler(strip_em_dashes(sanitize(text)), _team_names(facts or {})), facts)
    text = last_resort(text, facts)
    return re.sub(r"\n{3,}", "\n\n", split_long_paragraphs(text)).strip()


def write_message(cfg: Config, lg: LeagueConfig, report: str, facts: dict, writers: list[str]) -> tuple[str, str, str | None]:
    """(post, writer, season notebook): each AI writer in order, then the plain template."""
    if writers:
        system, user = build_request(cfg.prompt_for(lg, report, (facts.get("league") or {}).get("dynasty"), facts), facts)
    last_error = ""
    for name in writers:
        try:
            write = lambda u, system=system: WRITERS[name].write(system, u, cfg.model_for(name), cfg.temperature)  # noqa: E731
            text, notebook = split_notebook(write(user))
            for round in range(2):
                found = post_problems(text, facts)
                if round and not any(found.values()):
                    break
                if any(found.values()):
                    print(f"[{lg.name}] {name} draft problems: " + ", ".join(f"{len(v)} {k}" for k, v in found.items() if v) + "; the editor will fix them", file=sys.stderr)
                text = fact_check(write, lg.name, name, facts, text, feedback_for(found))
            text = trim(write, lg.name, facts, text, WRITING_LIMITS.get(report))
            return render_tables(finalize(text, facts), facts), name, notebook
        except Exception as e:
            last_error = redact(str(e))
            print(redact(f"[{lg.name}] {name} writer failed: {e}"), file=sys.stderr)
    if writers and cfg.fallback == "skip":
        raise WriterUnavailable(f"the AI writer failed ({last_error[:160]}), so no post was written. Not posting the plain template "
                                "(set writer.fallback: template in config.yaml to allow it).")
    return render_tables(finalize(write_fallback(facts), facts), facts), "template", None
