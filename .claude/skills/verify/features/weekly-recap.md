# Weekly recap

After each week's games, league members get a recap: a headline, the scoreboard, the big story, awards, lineup roasts, roster moves, injuries, standings with power rank and playoff odds, and next week's key games.

## Sub-features

- `recap-facts` builds the week's results, awards, blunders and standings.
- `recap-tables` fills `{{SCOREBOARD_TABLE}}`, `{{STANDINGS_TABLE}}` and `{{LUCK_TABLE}}` with monospace tables under 38 columns.
- `recap-written` has the AI writer draft it and the editor fix what the data doesn't support.
- `recap-saved` saves a history record with the facts and message.

## How to get to it (user POV)

- The scheduled post in the league's Discord channel, Tuesday morning (US Eastern).
- A manual run: GitHub Actions, workflow *Write and post now (manual)*, report `recap`.

## Driving it with fb

Preconditions:

- Baseline preconditions hold, and the week given has finished.

- **Facts.** Run `fb run recap-facts -- --report recap --league "7G ESPN Fantasy Football" --week 13 --no-llm --dump-facts`. Exit code `0`; `facts-0-espn-recap-w13.json` has `games` with a `winner` each, `awards`, `standings` with `power_rank` and `playoff_pct`, and `next_week_matchups`.
- **Tables.** Open `posts/7g-espn-fantasy-football/week13-recap.md`. The scoreboard and standings are code blocks, and every table line is at most 38 characters.
- **Written post.** Run the same command without `--no-llm`. `stdout.txt` has `writing with claude-…` and may have `editor fixed N: …`; the post has the `# 🏈 Week 13 Recap` heading and the format's sections, with no `{{` left.
- **Saved record.** `records/7g-espn-fantasy-football/2026/week13-recap.json` has `message`, `facts_hash` and `posted_at: null`; `history_check.txt` shows the same digest twice.

## Gotchas

- A week whose Monday night game hasn't finished still runs, with partial scores. Use a finished week.
- `api.fantasycalc.com` blocked shows as `[moves] analysis unavailable` in `stderr.txt`; the post then has no move analysis. Not a failure of the recap itself.
- Running the same week twice in one run folder reuses the saved text when the facts are unchanged; `fb` gives each run a fresh history, so this only matters outside `fb`.
