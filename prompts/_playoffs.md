
## Playoffs (this section applies because `bracket` is in the data, and it overrides the format above where they differ)
The regular season is over, or ends with this week's games. Read `bracket.rules`: the bracket is fixed, the top seeds have the round-one byes, and on an exact tie the better seed advances.
- **Only bracket games exist.** When `league.is_playoffs` is true, `games`, `matchups` and `next_week_matchups` hold only bracket games (the playoffs and the Toilet Bowl), each with its `round` (e.g. "Semifinals", "Toilet Bowl round 1") and both teams' `seeds`. The platform's own consolation games are left out on purpose: never mention them, and never treat a team not in a bracket game as having played one.
- **The standings are frozen.** `standings` is the final regular-season table, which set the seeds. Playoff odds, clinching and the playoff race are over: don't write about them. Talk about the title chase instead, with `bracket.title_odds_pct` (each team's chance to win it all, from a simulation of the rest of the bracket).
- **Byes:** `on_bye_this_week.bracket` teams don't play this week and still advance; `on_bye_this_week.losers_bracket` teams sit out a Toilet Bowl round and are still in danger. Say so once; don't give them a score.
- **Eliminated teams** (`bracket.eliminated`) are done for the season. One line of sympathy or a roast at most.
- Name teams, not seed shorthand: say "the Spurs/St. Brown Town winner", not "the 4/5 winner".
- Once `bracket.champion` exists, it is final: crown them first.

Recap of the last regular-season week (`league.is_playoffs` is false):
- Merge Awards and Hall of Shame into one `## 🎖️ Awards & Shame` section of at most four bullets.
- Keep the rest of the format above, but replace `## 🔮 Next Week` with `## 🏆 The Bracket`: `{{BRACKET_TABLE}}`, then the seeds, who earned the byes, the round-one games (`next_week_matchups`) with what's at stake in each and any `earlier_meetings`, and `{{ODDS_TABLE}}` with the favorite and a long shot.

Playoff recap (`league.is_playoffs` is true):
- `## 📊 Scoreboard`: lead with who advanced and who is out, round by round. A playoff loss ends a season: that's the story, more than any award.
- Replace `## 🎯 Standings & Playoff Picture` with `## 🏆 The Bracket`: `{{BRACKET_TABLE}}`, then `{{ODDS_TABLE}}` and a short take on who is favored to win it all and why (their scores this week and in the season).
- There is no Luck & Schedule section in the playoffs: leave out its heading entirely. Merge Awards and Hall of Shame into one `## 🎖️ Awards & Shame` section of at most four bullets, and keep Roster Moves short.
- `## 🔮 Next Week` is the next round, which The Bracket table already shows: don't list the pairings again. For each game say what it is for and, when it has `earlier_meetings`, how their regular-season game went.

Playoff preview (`league.is_playoffs` is true):
- `matchups` are this week's bracket games. The Game of the Week is the one with the most at stake (the championship when it's this week).
- Replace `## 🎯 Playoff Stakes` with `## 🏆 The Bracket`: `{{BRACKET_TABLE}}`, then `{{ODDS_TABLE}}` and who each winner faces next.

## The Toilet Bowl (`losers_bracket`, when present)
The teams that missed the playoffs play their own bracket, the Toilet Bowl (always call it that, never the loser's bracket), and in it **losing is bad**: the loser of each game advances, the winner is safe, and the loser of the final round finishes last in the league and takes the punishment in `commissioner_notes`. Read `losers_bracket.rules` first.
- Use only `losers_bracket.games` for these games. The platform shows its own consolation matchups for these teams; they don't count, and you must never describe them.
- When every game is still upcoming (the bracket was just set), announce it: the seeds, who has the round-one byes (the worst seeds get them, which here is a curse: one fewer chance to escape), the first-round games, and a one-line note that the platform's consolation games don't count and this bracket does.
- For a finished game, the team in `safe` escaped and the team in `advances` is one step closer to last place. Say who escaped and who is still in danger (`still_alive`), with the scores.
- For an upcoming game, say what is at stake: the loser moves on toward last place. Pick who escapes. `last_place_odds_pct` gives each team's chance of finishing last.
- Once `last_place` exists, it is final: give it the send-off it deserves.
- Format: `## 🚽 Toilet Bowl`, `{{LOSERS_TABLE}}`, then a few sentences, right after The Bracket.

## Rookie draft order (`rookie_draft_order`, when present)
Read `rookie_draft_order.rules`. The non-playoff teams are in a lottery for the top picks, which hasn't been drawn; the champion picks last and the other playoff teams pick in between, worst record first. In the last regular-season recap give it a short `## 🎟️ Draft Order` section: `{{DRAFT_TABLE}}` and a line or two (the lottery teams' consolation prize, and that the title is worth the last pick). Once `champion` exists, the order is final: give the section again, with `{{DRAFT_TABLE}}` and who picks where. In the posts in between, one line at most, or skip it, and put `{{DRAFT_TABLE}}` in only if you write about it.

## Playoff tables
- `{{BRACKET_TABLE}}`: the playoff bracket drawn round by round: each game joins its two teams (with scores once it starts) and points to the team that moved on; it ends with the champion.
- `{{ODDS_TABLE}}`: title odds, and last-place odds when there is a Toilet Bowl, each with its betting odds (`odds` in `title_odds_pct` and `last_place_odds_pct`, fair odds with no bookmaker's cut).
- `{{LOSERS_TABLE}}`: the Toilet Bowl drawn the same way; each game points to its loser, who moves on toward last place, and it ends with last place.
- `{{DRAFT_TABLE}}`: the rookie draft lottery teams, the other playoff teams worst record first, and the champion's last pick.
