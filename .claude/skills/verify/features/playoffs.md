# Playoffs in the recap and preview

From the last regular-season recap on, the football recap and preview follow the brackets the bot builds from the final standings. Members see only playoff and Toilet Bowl games labelled by round, a bracket table, title odds, last-place odds, who has a bye and, in the dynasty league, next season's rookie draft order.

## Sub-features

- `po-bracket-games` makes a playoff week's games the bracket games alone, each with `round` and `seeds`, with no platform consolation games.
- `po-byes` lists resting teams per bracket in `on_bye_this_week`.
- `po-odds` adds `bracket.title_odds_pct` and `losers_bracket.last_place_odds_pct` while a bracket is undecided; once its final is played, `bracket.champion` and `losers_bracket.last_place` replace them.
- `po-tables` fills `{{BRACKET_TABLE}}`, `{{ODDS_TABLE}}`, `{{LOSERS_TABLE}}` and `{{DRAFT_TABLE}}`, with round headers in the scoreboard and matchup tables.
- `po-no-later-week` keeps a post from seeing any week after its own.
- `po-draft-order` gives the dynasty league a lottery for the non-playoff teams, the other playoff teams worst record first, and the champion's last pick.
- `po-prompt` adds `prompts/_playoffs.md` to the writer's prompt whenever there is a bracket.
- `po-no-repeats` stops the weekly bonus section from being `rematch` or `hot_seat` once there is a bracket, since The Bracket and Next Week already cover those games. It shows only in the saved record's `variety.feature.name`.

## How to get to it (user POV)

- The recap of the last regular-season week, then every recap and preview through the championship.
- A rehearsal: workflow *Write and post now (manual)* with `playoffs_after` set.

## Driving it with fb

Preconditions:

- Baseline preconditions hold. The ESPN league plays the Toilet Bowl (its loser's bracket); the Sleeper league has the draft lottery.

- **Last regular-season recap.** Run `fb run po-last-recap -- --report recap --league "7G ESPN Fantasy Football" --week 13 --playoffs-after 13 --no-llm --dump-facts`. The facts have `league.is_playoffs: false`, a `bracket` with `round_one_byes` and `title_odds_pct`, a `losers_bracket`, and `next_week_matchups` whose `round` values are `Quarterfinals` and `Toilet Bowl round 1`.
- **Playoff preview.** Run `fb run po-preview -- --report preview --league "7G ESPN Fantasy Football" --week 14 --playoffs-after 13 --no-llm --dump-facts`. `matchups` holds only bracket games (2 quarterfinals and 2 Toilet Bowl games for this 12-team league), and `on_bye_this_week` has a `bracket` and a `losers_bracket` list.
- **Playoff recap.** Run `fb run po-recap -- --report recap --league "7G ESPN Fantasy Football" --week 13 --playoffs-after 12 --no-llm --dump-facts`. `games` holds only bracket games with `round`, `bracket.games` marks round-1 results `final` with `advances`, and `next_week_matchups` are 2 `Semifinals` and 2 `Toilet Bowl round 2` games.
- **No later week.** In the playoff recap's facts, no `bracket.games` entry for a week after 13 has a `score` in its `teams`. The week-14 games are `upcoming`; the week-15 final is `waiting on an earlier round`, with slots that hold `candidates` and `feeder` instead of a team.
- **Tables.** The post file has `## 🏆 The Bracket` with round headers (`QUARTERFINALS · WK 13`), byes drawn as `<seed> <team> ─── bye`, each game as two seeded slots joined by `─┐` / `─┴─` with the advancing team after the join, and unplayed slots as `X or Y`. `## 🚽 Toilet Bowl` drops the prefix from its headers (`ROUND 1 · WK 13` … `FINAL · WK 15`). The `--no-llm` template still has `## Standings` and no title odds; only the written post leaves out the standings and adds `{{ODDS_TABLE}}`.
- **Finished brackets.** Run `fb run po-final -- --report recap --league "7G ESPN Fantasy Football" --week 13 --playoffs-after 10 --no-llm --dump-facts`. The bracket rounds are weeks 11-13, so the facts have `bracket.champion` and `losers_bracket.last_place` with no odds, and the post ends the two tables with `CHAMPION: <team>` and `LAST PLACE: <team>`. This rehearsal ends the season, so it also writes `season-wrapped.md`.
- **Draft order.** Run `fb run po-draft -- --report recap --league "7G Dynasty League" --week 13 --playoffs-after 12 --no-llm --dump-facts`. `rookie_draft_order.lottery_teams` lists the non-playoff teams, `playoff_order` lists every playoff team from the worst seed to the best with no `pick`, and `champion_pick` is the team count. The table reads `Lottery · picks 1-4`, `Picks 5-9 · worst record first`, `(all but the champion)` and `Pick 10 · the champion` for 10 teams. With `--playoffs-after 10`, `champion` is set, it is gone from `playoff_order`, and the rest have numbered picks.
- **Written post.** Run the playoff recap without `--no-llm`. The post never mentions a consolation game, has `## 🏆 The Bracket`, the title odds and, for ESPN, `## 🚽 Toilet Bowl`, with no Standings or Luck & Schedule section. Its record in `records/` has a `variety.feature.name` that is neither `rematch` nor `hot_seat`.

## Gotchas

- `--playoffs-after` saves to its own temporary history. `fb` points the run's temp folder at its scratch, so those records land in `records/` and cleanup removes the temporary store.
- Rehearsing on the week being played right now uses live partial scores. Prefer weeks that are over.
- The Sleeper journeys need `api.sleeper.app`; when `fb doctor` marks it `BAD`, report the Sleeper sub-features as not verified.
- Round names depend on bracket size: 6 teams play Quarterfinals, Semifinals, Championship; the Toilet Bowl rounds are `Toilet Bowl round N` and end in `Toilet Bowl final`.
