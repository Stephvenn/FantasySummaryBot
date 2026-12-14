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

- **Facts.** Run `fb run preview-facts -- --report preview --league "7G ESPN Fantasy Football" --week 14 --no-llm --dump-facts` before week 14 is over. Exit code `0`; the facts have `matchups`, each with both teams' `record`, `projected` and a `summary` line, plus `position_edges`, `recent_transactions` and `injured_starters`, and no `league.historical`.
- **Matchup table.** The template post opens with `# 7G Fantasy: Week 14 Preview` and has a code block under `## Matchups` with one line per game (`name rec v rec name`). In the written post the same block sits under `## 📋 All Matchups`.
- **Written post.** Run it without `--no-llm`. The post opens with `# 🔮 Week 14 Preview`, has a pick for every game in `matchups`, and names only players from `injured_starters` in `## 🚑 Injury Report`.

## Gotchas

- A regular-season preview only proves the live path until its week is over. After that it is a look-back: `league.historical: true`, no `injured_starters`, and a `📼 Throwback` line. Projections stay (a week-13 preview still has `projected`). A preview after the last regular-season week is a playoff preview; see [playoffs](./playoffs.md).
- `position_edges` needs per-player projections for most starters on both sides, and a gap of at least 1 point at QB, RB, WR or TE. Sleeper previews depend on `api.sleeper.app`, which some environments block.
- The writer has no template fallback (`writer.fallback: skip`): a failed `claude` call exits `1` with no post.
