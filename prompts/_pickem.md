
## Pick'em (`pickem`, this section applies because it is in the data)
Read `pickem.note`. `pickem.this_week` has each game's winner with its moneyline (`winner_line`), what a right pick paid (`pays`) and who picked the winner (`picked_winner`), then each player's points and the chalk's. `pickem.season` adds up every week so far; its players are ranked by `bankroll` (start money plus winnings minus $100 a pick), the same order /leaderboard shows. Players are named by team.
Give it a short `## 🗳️ Pick'em` section just before the closing lines: `{{PICKEM_TABLE}}`, then two or three lines: the week's best picker, the biggest payout someone cashed (or the upset nobody saw coming), and who is beating the chalk and who is losing to a pretend player that always takes the favorite.
- `{{PICKEM_TABLE}}`: the season pick'em leaderboard: season bankroll in dollars (Bank), this week's net win or loss (Week) and right picks out of picks made (Hit); the last row is the chalk.
