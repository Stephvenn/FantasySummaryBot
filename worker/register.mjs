// Puts the slash commands in every server listed in wrangler.toml's GUILDS. Run: DISCORD_BOT_TOKEN=... node register.mjs
import { readFileSync } from "node:fs";

const APP = "1583304783689945111";
const COMMANDS = [
  { name: "odds", description: "This week's betting lines and what a $100 pick pays back" },
  { name: "leaderboard", description: "Everyone's pick'em bankroll" },
  { name: "balance", description: "Your bankroll and open picks (only you see it)" },
  { name: "bracket", description: "The playoff bracket, the Toilet Bowl and everyone's title and last-place odds" },
  { name: "mypicks", description: "Every pick you've made this season and how it paid (only you see it)" },
  { name: "standings", description: "The standings with records, points and playoff odds" },
  { name: "power", description: "Power rankings and who moved" },
  { name: "luck", description: "Who's been lucky, and how hard each schedule has been" },
  { name: "awards", description: "This week's awards from the latest recap" },
  {
    name: "matchup",
    description: "This week's matchups with lines, or one team's game; live scores on Sleeper leagues",
    options: [{ type: 3, name: "team", description: "A team, to see just its game", required: false, autocomplete: true }],
  },
  {
    name: "callout",
    description: "Put a claim on the record; the recap settles it (call out your own team for a vow)",
    options: [
      { type: 3, name: "target", description: "The team you're calling out", required: true, autocomplete: true },
      { type: 3, name: "claim", description: "What you're claiming", required: true, max_length: 150 },
    ],
  },
];

const guilds = Object.keys(JSON.parse(readFileSync(new URL("wrangler.toml", import.meta.url), "utf8").match(/^GUILDS = '(.*)'$/m)[1]));
for (const guild of guilds) {
  const r = await fetch(`https://discord.com/api/v10/applications/${APP}/guilds/${guild}/commands`, {
    method: "PUT",
    headers: { Authorization: `Bot ${process.env.DISCORD_BOT_TOKEN}`, "Content-Type": "application/json" },
    body: JSON.stringify(COMMANDS),
  });
  console.log(guild, r.status, r.ok ? (await r.json()).map((c) => c.name).join(", ") : await r.text());
}
