# FantasySummaryBot verification map

This directory is the maintained source for verifying what league members see in Discord from FantasySummaryBot. Read this index before a run, then use the matching feature file as the recipe.

## Baseline preconditions

- `.claude/skills/verify/fb setup` has printed `ready`.
- `.claude/skills/verify/fb doctor` ends with `doctor: usable`, and reaches the host of the league being driven: `lm-api-reads.fantasy.espn.com` for `7G ESPN Fantasy Football`, `api.sleeper.app` for `7G Dynasty League`.
- `ESPN_S2` and `ESPN_SWID` are set for the ESPN league, which is private.
- `github.com` answers, or `.cache/` has a copy of the nflverse schedule under 20 hours old, for the game-day and kickoff journeys.
- The `claude` CLI is on `PATH` for any run without `--no-llm`.
- Every run goes through `fb run`, never a bare `python -m fantasybot`, so the real history store is never touched.

## Driving conventions

- Name the league in every run. League names are literal: `7G ESPN Fantasy Football`, `7G Dynasty League`.
- Give `--week` explicitly. The default week depends on today's date and on whether this week's games are over.
- Start with `--no-llm --dump-facts` to check the facts, then run without `--no-llm` to check the written post.
- Use `--playoffs-after WEEK` to see playoff behavior on a week that has already been played (the user calls this a rehearsal). It treats the regular season as having ended after WEEK.
- Post to the user's test server (`--test`) only when the user asked for it.

## Proof and skip reporting

- Proof is the evidence folder `fb run` prints: the command, its exit code, the facts JSON, the post file, and `history_check.txt` with matching digests.
- A facts claim is proven by the field in `facts-*.json`; a reader-facing claim by the text or table in `posts/`.
- Report a journey that a blocked host or missing credential stops as not verified, with the `fb doctor` line that shows why. Never report it as verified through a different league or path.
- Record the feature file and sub-feature ID with each artifact.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing what league members see. It then uses exactly four H2 sections in this order: `Sub-features`, `How to get to it (user POV)`, `Driving it with fb`, `Gotchas`.

## Features

- [Weekly recap](./weekly-recap.md): Tuesday's recap with scoreboard, awards, standings and the playoff race.
- [Weekly preview](./weekly-preview.md): the matchups preview on the morning of the week's first kickoff.
- [Playoffs in the recap and preview](./playoffs.md): brackets, title and last-place odds, round names, byes, the Toilet Bowl and the dynasty draft order.
- [Game-day check-in](./gameday-checkin.md): the playoff post before each later game day.
- [Kickoff timing](./kickoff-timing.md): when the preview and game-day posts are written and posted.
