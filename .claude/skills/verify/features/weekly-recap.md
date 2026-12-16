# Weekly recap

After each week's games, league members get a recap: a headline, the scoreboard, the big story, awards, lineup roasts, roster moves, injuries, standings with power rank and playoff odds, and next week's key games.

## Sub-features

- `recap-facts` builds the week's results, awards, blunders and standings.
- `recap-tables` fills `{{SCOREBOARD_TABLE}}`, `{{STANDINGS_TABLE}}` and `{{LUCK_TABLE}}` with monospace tables under 38 columns.
- `recap-written` has the AI writer draft it and the editor fix what the data doesn't support.
- `recap-saved` saves a history record with the facts and message.
- `recap-skip` skips a week whose games aren't all final.

## How to get to it (user POV)

- The scheduled post in the league's Discord channel, Tuesday 16:00 UTC, written and posted by the timed workflow (see kickoff-timing `kt-recap`).
- A manual run: GitHub Actions, workflow *Write and post now (manual)*, report `recap`.

## Driving it with fb

Preconditions:

- Baseline preconditions hold, and the week given has finished.

- **Facts.** Run `fb run recap-facts -- --report recap --league "7G ESPN Fantasy Football" --week 13 --no-llm --dump-facts`. Exit code `0`; `facts-0-espn-recap-w13.json` has `games` with a `winner` each, `awards`, `standings` with `power_rank` and `playoff_pct`, and `next_week_matchups`.
- **Tables.** Open `posts/7g-espn-fantasy-football/week13-recap.md`. The `--no-llm` template draws only `## Results` (scoreboard) and `## Standings` as code blocks; every table line is at most 38 display columns (an emoji counts as 2). The luck table appears only in the written post.
- **Written post.** Run the same command without `--no-llm`. `stderr.txt` has `[claude] writing with <model>` and may have `editor fixed N: …`. The post has the `# 🏈 Week 13 Recap` heading, the standings block under the writer's own `## 🎯 Standings & Playoff Picture`, and the luck table under `## 🍀 Luck & Schedule` when the writer includes that section. (No `{{` is left in any post, because the bot strips leftover placeholders itself, so that proves nothing.)
- **Saved record.** `records/7g-espn-fantasy-football/2026/week13-recap.json` has `message`, `facts_hash`, `writer` and `posted_at: null`; `history_check.txt` shows the same digest twice.
- **Unfinished week.** Run with the week being played right now. Exit code `0`, no facts, and `stdout.txt` says `week N is still being played; skipping the recap (use --force to write it anyway)`.

## Gotchas

- `--force` writes an unfinished week with partial scores. Use a finished week instead.
- Once a later week has finished, an earlier week is a look-back: the facts get `league.historical: true` and lose `injured_starters`, `move_analysis`, `free_agent_heroes` and roster strength, and the post gets a `📼 Throwback` line. `playoff_pct` exists only before the last regular-season week.
- `api.fantasycalc.com` blocked shows as `[moves] analysis unavailable` in `stdout.txt`; the facts then have no `move_analysis`. Not a failure of the recap itself.
- The writer has no template fallback (`writer.fallback: skip`): a failed `claude` call exits `1` with no post.
- Running the same week twice reuses the saved text when the facts and writer are unchanged (`--regenerate` skips that); `fb` gives each run a fresh history, so this only matters outside `fb`.
