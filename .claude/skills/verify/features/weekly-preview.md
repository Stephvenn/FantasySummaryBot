# Weekly preview

Before each week's first kickoff, league members get a preview: a hook, the game of the week, every matchup with a pick, injured starters, recent moves, playoff stakes and reminders.

## Sub-features

- `preview-facts` builds the week's matchups with records, streaks, projections and position edges.
- `preview-injuries` lists injured starters in this week's lineups.
- `preview-written` has the writer pick every game.

## How to get to it (user POV)

- The scheduled post an hour before the week's first kickoff (usually Thursday evening, US Eastern).
- A manual run: workflow *Write and post now (manual)*, report `preview`.

## Driving it with fb

Preconditions:

- Baseline preconditions hold.

- **Facts.** Run `fb run preview-facts -- --report preview --league "7G ESPN Fantasy Football" --week 14 --no-llm --dump-facts`. Exit code `0`; the facts have `matchups`, each with both teams' `record` and a `summary` line, and `injured_starters`.
- **Matchup table.** The post file's `{{MATCHUPS_TABLE}}` is a code block with one line per game.
- **Written post.** Run it without `--no-llm`. The post opens with `# 🔮 Week 14 Preview` and has a pick for every game in `matchups`.

## Gotchas

- Projections come from the platform for the current week only. A preview of a past week has no `projected` values.
- `position_edges` needs lineups with positions; Sleeper previews depend on `api.sleeper.app`, which some environments block.
