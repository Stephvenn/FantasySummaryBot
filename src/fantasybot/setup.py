"""Add a league: `fantasybot setup` checks it exists, edits config.yaml and the two posting workflows, and lists the secrets to create."""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

import yaml

from .config import LeagueConfig, check_league_identities, find_config, load_config, load_env_file
from .services import friendly_error, make_provider

SPORTS = {"sleeper": ("nfl", "nba"), "espn": ("nfl", "nba", "mlb", "nhl", "wnba")}
POSTING = ("post.yml", "manual.yml")
WORKFLOWS = (*POSTING, "write.yml", "review.yml")
OWN_WEBHOOKS = {"TEST", "PERSONAL"}
WEBHOOK_LINE = re.compile(r"^(\s*)DISCORD_WEBHOOK_([A-Z0-9_]+):\s*\$\{\{")


def scalar(value: str) -> str:
    """A YAML scalar for `value`, quoted only when it has to be."""
    return yaml.safe_dump(value, width=10**6).removesuffix("\n...\n").removesuffix("\n")


def league_entry(lg: LeagueConfig) -> str:
    return (f"  - name: {scalar(lg.name)}\n    platform: {lg.platform}\n    league_id: {scalar(lg.league_id)}\n"
            f"    sport: {lg.sport}\n    reports: [{', '.join(lg.reports)}]\n")


def add_league_text(text: str, entry: str) -> str:
    """`text` with `entry` at the end of its `leagues:` list; every other line, comments included, is untouched."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"leagues:\s*(\[\s*\])?\s*(#.*)?$", line)), None)
    if start is None:
        return text.rstrip("\n") + "\n\nleagues:\n" + entry
    if "[" in lines[start]:
        lines[start] = "leagues:\n"
    # A list written at column 0 ("- name: ...") belongs to `leagues:` too; the new entry takes the list's own indent.
    item = next((re.match(r"( *)- ", line) for line in lines[start + 1:] if re.match(r" *- ", line)), None)
    if item and not item.group(1):
        entry = "".join(line[2:] if line.startswith("  ") else line for line in entry.splitlines(keepends=True))
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"\S", lines[i]) and not lines[i].startswith(("- ", "#"))), len(lines))
    while end - 1 > start and not lines[end - 1].strip():
        end -= 1
    while end - 1 > start and lines[end - 1].startswith("#"):
        end -= 1
    while end - 1 > start and not lines[end - 1].strip():
        end -= 1
    if end and not lines[end - 1].endswith("\n"):
        lines[end - 1] += "\n"
    return "".join(lines[:end] + [entry] + lines[end:])


def secret_lines(key: str, own_espn_account: bool, espn: bool, have_shared_espn: bool) -> list[tuple[str, str]]:
    """(secret name, env name) pairs a workflow's Run step needs for this league."""
    out = [(f"DISCORD_WEBHOOK_{key}", f"DISCORD_WEBHOOK_{key}")]
    if espn and own_espn_account:
        out += [(f"ESPN_S2_{key}", f"ESPN_S2_{key}"), (f"ESPN_SWID_{key}", f"ESPN_SWID_{key}")]
    elif espn and not have_shared_espn:
        out += [("ESPN_S2", "ESPN_S2"), ("ESPN_SWID", "ESPN_SWID")]
    return out


def add_workflow_text(text: str, wanted: list[tuple[str, str]]) -> str:
    """`text` with `NAME: ${{ secrets.NAME }}` added to the Run step's env for each wanted name not already there."""
    lines = text.splitlines(keepends=True)
    new = []
    for name, _ in wanted:
        if not any(re.match(rf"\s*{name}:", line) for line in lines):
            new.append(name)
    if not new:
        return text
    hooks = [i for i, line in enumerate(lines) if (m := WEBHOOK_LINE.match(line)) and m[2] not in OWN_WEBHOOKS]
    cookies = [i for i, line in enumerate(lines) if re.match(r"\s*ESPN_SWID\w*:", line)]
    fallback = next((i for i, line in enumerate(lines) if re.match(r"\s*PYTHONPATH:", line)), None)
    for name in new:
        family = cookies if name.startswith("ESPN_") else hooks
        anchor = family[-1] if family else (hooks or cookies or [fallback])[-1]
        if anchor is None:
            raise ValueError("no env block to add the lines to")
        indent = re.match(r"\s*", lines[anchor])[0]
        lines.insert(anchor + 1, f"{indent}{name}: ${{{{ secrets.{name} }}}}\n")
        hooks = [i + (i > anchor) for i in hooks] + ([anchor + 1] if family is hooks else [])
        cookies = [i + (i > anchor) for i in cookies] + ([anchor + 1] if family is cookies else [])
    return "".join(lines)


def diff(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True), f"a/{name}", f"b/{name}", n=2))


def default_lookup(lg: LeagueConfig):
    return make_provider(lg).info()


def main(argv: list[str] | None = None, ask=None, out=print, lookup=None) -> None:
    p = argparse.ArgumentParser(prog="fantasybot setup", description="Add a league to config.yaml and the posting workflows")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--platform", choices=sorted(SPORTS))
    p.add_argument("--league-id")
    p.add_argument("--sport")
    p.add_argument("--name", help="the league's name in config.yaml (also names its secret and history folder)")
    args = p.parse_args(argv)
    ask, lookup = ask or input, lookup or default_lookup

    path = find_config(args.config).resolve()
    if not path.is_file():
        sys.exit(f"error: {path} doesn't exist")
    load_env_file(path.parent / ".env")
    existing = load_config(path).leagues

    def prompt(label: str, default: str | None = None, options: tuple[str, ...] = ()) -> str:
        hint = f" ({'/'.join(options)})" if options else ""
        while True:
            answer = (ask(f"{label}{hint}{f' [{default}]' if default else ''}: ").strip() or default or "")
            if answer and (not options or answer.lower() in options):
                return answer.lower() if options else answer
            out("Please give one of: " + ", ".join(options) if options else "Please answer.")

    def confirm(question: str) -> bool:
        return ask(f"{question} [y/N]: ").strip().lower() in ("y", "yes")

    platform = args.platform or prompt("Platform", options=tuple(SPORTS))
    sport = args.sport or prompt("Sport", "nfl", SPORTS[platform])
    if sport not in SPORTS[platform]:
        sys.exit(f"error: {platform} supports {', '.join(SPORTS[platform])}, not {sport}")
    league_id = args.league_id or prompt("League id (the number in the league's URL)")

    if (dup := next((lg for lg in existing if (lg.platform, lg.sport, lg.league_id) == (platform, sport, league_id)), None)):
        sys.exit(f"error: that league is already in config.yaml as {dup.name!r}")
    probe = LeagueConfig(name="probe", platform=platform, league_id=league_id, sport=sport)
    found = None
    try:
        found = lookup(probe)
    except Exception as e:
        out(f"Couldn't find that league: {friendly_error(e)}")
        if not confirm("Add it anyway?"):
            sys.exit(1)
    if found:
        if found.sport != sport:
            sys.exit(f"error: that league is a {found.sport} league, not {sport}")
        out(f"Found {found.name!r}, {found.sport} {found.season}, week {found.current_week}.")

    while True:
        name = args.name or prompt("A short name for it", found.name if found else None)
        args.name = None
        lg = LeagueConfig(name=name, platform=platform, league_id=league_id, sport=sport)
        try:
            check_league_identities([*existing, lg])
            break
        except SystemExit as e:
            out(f"error: {e}")

    key = lg.env_key
    own_account = False
    if platform == "espn":
        own_account = confirm("Is this league on a different ESPN account than your other ESPN leagues?")

    text = path.read_text()
    updated = add_league_text(text, league_entry(lg))
    saved = yaml.safe_load(updated)["leagues"][-1]
    if saved["name"] != name or str(saved["league_id"]) != league_id:
        sys.exit("error: couldn't write that league into config.yaml safely; add it by hand (see the README)")
    out("\n" + diff(text, updated, path.name))
    if confirm(f"Add this league to {path.name}?"):
        path.write_text(updated)
        out(f"Added {name!r} to {path}.")
    else:
        out("config.yaml unchanged.")
        sys.exit(1)

    flows = {w: (path.parent / ".github" / "workflows" / w) for w in WORKFLOWS}
    out(f"\nCreate these GitHub secrets (repo Settings > Secrets and variables > Actions):\n  DISCORD_WEBHOOK_{key}   this league's own Discord webhook URL")
    if platform == "espn":
        out("  " + (f"ESPN_S2_{key} and ESPN_SWID_{key}   the ESPN cookies of this league's account" if own_account else
                    "ESPN_S2 and ESPN_SWID   your ESPN cookies (only if the league is private, and if they aren't set already)"))
    out(f"\nFor posting from your own computer, put DISCORD_WEBHOOK_{key}=<the webhook URL> in .env too.")

    changes = {}
    for flow, file in flows.items():
        if not file.is_file():
            out(f"\n{file} not found; add the lines to your posting workflow by hand.")
            continue
        old = file.read_text()
        have_shared = bool(re.search(r"^\s*ESPN_S2:", old, re.M))
        wanted = secret_lines(key, own_account, platform == "espn", have_shared)
        new = add_workflow_text(old, wanted if flow in POSTING else [w for w in wanted if w[0].startswith("ESPN_")])
        if new != old:
            changes[file] = (old, new)
    if not changes:
        out("\nThe posting workflows already have every line.")
        return
    out("\nThe workflows need these lines (the league's webhook only in post.yml and manual.yml, which post):")
    for file, (old, new) in changes.items():
        out("\n" + diff(old, new, f".github/workflows/{file.name}"))
    if confirm("Add them to the workflows now?"):
        for file, (_, new) in changes.items():
            file.write_text(new)
        out("Workflows updated. Commit config.yaml and the workflows, then create the secrets above.")
    else:
        out("Workflows unchanged: add the lines above before the next scheduled post.")


if __name__ == "__main__":
    main()
