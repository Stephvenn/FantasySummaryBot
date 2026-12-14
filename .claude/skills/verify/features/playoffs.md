# Playoffs in the recap and preview

From the last regular-season recap on, the football recap and preview follow the brackets the bot builds from the final standings. Members see only playoff and loser's-bracket games labelled by round, a bracket table, title odds, last-place odds, who has a bye and, in the dynasty league, next season's rookie draft order.

## Sub-features

- `po-bracket-games` makes a playoff week's games the bracket games alone, each with `round` and `seeds`, with no platform consolation games.
- `po-byes` lists resting teams per bracket in `on_bye_this_week`.
- `po-odds` adds `bracket.title_odds_pct` and `losers_bracket.last_place_odds_pct`.
- `po-tables` fills `{{BRACKET_TABLE}}`, `{{ODDS_TABLE}}`, `{{LOSERS_TABLE}}` and `{{DRAFT_TABLE}}`, with round headers in the scoreboard and matchup tables.
- `po-no-later-week` keeps a post from seeing any week after its own.
- `po-draft-order` gives the dynasty league a lottery for the non-playoff teams, the other playoff teams worst record first, and the champion's last pick.
- `po-prompt` adds `prompts/_playoffs.md` to the writer's prompt whenever there is a bracket.

## How to get to it (user POV)

- The recap of the last regular-season week, then every recap and preview through the championship.
- A rehearsal: workflow *Write and post now (manual)* with `playoffs_after` set.

## Driving it with fb

Preconditions:

- Baseline preconditions hold. The ESPN league plays the Toilet Bowl (its loser's bracket); the Sleeper league has the draft lottery.

- **Last regular-season recap.** Run `fb run po-last-recap -- --report recap --league "7G ESPN Fantasy Football" --week 13 --playoffs-after 13 --no-llm --dump-facts`. The facts have `league.is_playoffs: false`, a `bracket` with `round_one_byes` and `title_odds_pct`, a `losers_bracket`, and `next_week_matchups` whose `round` values are `Quarterfinals` and `Toilet Bowl round 1`.
- **Playoff preview.** Run `fb run po-preview -- --report preview --league "7G ESPN Fantasy Football" --week 14 --playoffs-after 13 --no-llm --dump-facts`. `matchups` holds only bracket games (2 quarterfinals and 2 Toilet Bowl games for this 12-team league), and `on_bye_this_week` has a `bracket` and a `losers_bracket` list.
- **Playoff recap.** Run `fb run po-recap -- --report recap --league "7G ESPN Fantasy Football" --week 13 --playoffs-after 12 --no-llm --dump-facts`. `games` holds only bracket games with `round`, `bracket.games` marks round-1 results `final` with `advances`, and `next_week_matchups` are `Semifinals`.
- **No later week.** In the playoff recap's facts, every `bracket.games` entry for a week after 13 has no `score` in its `teams`, and its `status` is `upcoming`.
- **Tables.** The post file has a `## 🏆 The Bracket` section with round headers (`QUARTERFINALS · WK 13`), each game drawn as two seeded slots joined by `─┐` / `─┴─` with the advancing team after the join, the title odds, and no `## 📊 Standings` table in a playoff week.
- **Draft order.** Run `fb run po-draft -- --report recap --league "7G Dynasty League" --week 14 --no-llm --dump-facts` once week 14 is over. `rookie_draft_order.lottery_teams` lists the non-playoff teams, `playoff_order` lists all 6 playoff teams from the 6 seed to the 1 seed with no `pick`, and `champion_pick` is 10. Once the final is over, `champion` is set, it is gone from `playoff_order`, and the rest have picks 5-9.
- **Written post.** Run any of these without `--no-llm`. The post never mentions a consolation game, has `## 🏆 The Bracket` and, for ESPN, `## 🚽 Toilet Bowl`.

## Gotchas

- `--playoffs-after` saves to its own temporary history, so `records/` stays empty for rehearsals. That is expected.
- Rehearsing on the week being played right now uses live partial scores. Prefer weeks that are over.
- The Sleeper journeys need `api.sleeper.app`; when `fb doctor` marks it `BAD`, report the Sleeper sub-features as not verified.
- Round names depend on bracket size: 6 teams play Quarterfinals, Semifinals, Championship; the Toilet Bowl rounds are `Toilet Bowl round N` and end in `Toilet Bowl final`.
