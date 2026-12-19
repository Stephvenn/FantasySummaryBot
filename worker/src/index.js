const REPO = "Stephvenn/FantasySummaryBot";
const DISPATCH = `https://api.github.com/repos/${REPO}/actions/workflows/preview.yml/dispatches`;
const BOARD = (league) => `https://raw.githubusercontent.com/${REPO}/history/${league}/board.json`;
const DISCORD = "https://discord.com/api/v10";
const EPHEMERAL = 64;
const MAX_CLOCK_SKEW_SECONDS = 300;
const SLEEPER_MATCHUPS = (leagueId, week) => `https://api.sleeper.app/v1/league/${leagueId}/matchups/${week}`;

export default {
  async fetch(request, env, ctx) {
    if (request.method !== "POST") return new Response("ok");
    const body = await request.text();
    if (!(await signedByDiscord(request, body, env.DISCORD_PUBLIC_KEY))) return new Response("bad signature", { status: 401 });
    const interaction = JSON.parse(body);
    if (interaction.type === 1) return Response.json({ type: 1 });
    if (interaction.type !== 2 && interaction.type !== 4) return new Response("unsupported", { status: 400 });

    // Each server sees only its own league.
    const league = JSON.parse(env.GUILDS)[interaction.guild_id];
    if (interaction.type === 4) return Response.json({ type: 8, data: { choices: league ? await teamChoices(league, interaction) : [] } });
    if (league && interaction.data.name === "callout") return callout(await loadBoard(league), interaction, env);
    const command = COMMANDS[interaction.data.name];
    if (!league || !command) return reply("This server isn't linked to a league.", EPHEMERAL);
    ctx.waitUntil(answer(interaction, env, league, command));
    return Response.json({ type: 5, data: { flags: command.private ? EPHEMERAL : 0 } });
  },

  async scheduled(event, env) {
    const r = await fetch(DISPATCH, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "fantasysummarybot-worker",
      },
      body: JSON.stringify({ ref: "main" }),
    });
    if (!r.ok) throw new Error(`GitHub refused the dispatch: HTTP ${r.status} ${await r.text()}`);
  },
};

const COMMANDS = {
  odds: { run: odds },
  leaderboard: { run: leaderboard },
  balance: { run: balance, private: true },
  bracket: { run: bracket },
  standings: { run: (board) => postTable("Standings", board.standings, "No standings yet.") },
  power: { run: (board) => postTable("Power rankings", board.power, "No power rankings yet.", "Move = change since last week · AP = all-play record") },
  luck: {
    run: (board) =>
      postTable("Luck and schedule", board.luck, "No luck chart yet.",
        "Luck = wins above an average schedule · Pst = schedule faced, 1 = toughest" + (board.luck?.table.includes("Nxt") ? " · Nxt = schedule ahead" : "")),
  },
  matchup: { run: matchup },
  awards: { run: awards },
  mypicks: { run: mypicks, private: true },
};

async function signedByDiscord(request, body, publicKey) {
  const signature = request.headers.get("X-Signature-Ed25519");
  const timestamp = request.headers.get("X-Signature-Timestamp");
  if (!signature || !timestamp || !publicKey) return false;
  // Discord signs the timestamp with the body, so a captured request can only be replayed until its timestamp goes stale.
  if (!(Math.abs(Date.now() / 1000 - Number(timestamp)) <= MAX_CLOCK_SKEW_SECONDS)) return false;
  const sig = hex(signature);
  if (!sig) return false; // a garbled signature is an unsigned request (401), not a crash (500)
  const key = await crypto.subtle.importKey("raw", hex(publicKey), { name: "Ed25519" }, false, ["verify"]);
  return crypto.subtle.verify("Ed25519", key, sig, new TextEncoder().encode(timestamp + body));
}

function hex(text) {
  if (!/^(?:[0-9a-fA-F]{2})+$/.test(text)) return null;
  return new Uint8Array(text.match(/../g).map((b) => parseInt(b, 16)));
}

function reply(content, flags = 0) {
  return Response.json({ type: 4, data: { content, flags, allowed_mentions: { parse: [] } } });
}

async function loadBoard(league) {
  const r = await fetch(BOARD(league), { cf: { cacheTtl: 60 } });
  return r.ok ? r.json() : null;
}

const option = (interaction, name) => interaction.data.options?.find((o) => o.name === name)?.value ?? "";

async function teamChoices(league, interaction) {
  const board = await loadBoard(league);
  const focused = interaction.data.options?.find((o) => o.focused) ?? interaction.data.options?.find((o) => o.name === "target");
  const typed = String(focused?.value ?? "").toLowerCase();
  const teams = [...new Set(Object.values(board?.teams ?? {}))].filter((t) => t.toLowerCase().includes(typed));
  return teams.slice(0, 25).map((t) => ({ name: t.slice(0, 100), value: t.slice(0, 100) }));
}

async function callout(board, interaction, env) {
  if (!board) return reply("No league data yet.", EPHEMERAL);
  const { teamId } = await caller(board, interaction, env);
  if (!teamId) return reply(NOT_PLAYING, EPHEMERAL);
  if (!board.channel_id) return reply("Callouts open once this week's pick'em polls are up.", EPHEMERAL);
  if (interaction.channel_id !== board.channel_id) return reply(`Callouts only count in <#${board.channel_id}>.`, EPHEMERAL);
  const wanted = String(option(interaction, "target")).toLowerCase();
  const target = Object.values(board.teams).find((t) => t.toLowerCase() === wanted);
  if (!target) return reply("Pick a team from this league's list.", EPHEMERAL);
  const claim = String(option(interaction, "claim")).replace(/\s+/g, " ").trim().slice(0, 150);
  if (!claim) return reply("Say what you're calling out.", EPHEMERAL);
  const by = board.teams[teamId] ?? teamId;
  return reply(`📣 **Callout** from **${by}** to **${target}**\n> ${claim}\n*The recap will settle it.*`);
}

async function answer(interaction, env, league, command) {
  let content;
  try {
    const board = await loadBoard(league);
    content = board ? await command.run(board, interaction, env) : "No betting board for this league yet.";
  } catch (e) {
    console.error(`/${interaction.data.name} failed:`, e.stack);
    content = `Something went wrong: ${e.message}`;
  }
  const r = await fetch(`${DISCORD}/webhooks/${interaction.application_id}/${interaction.token}/messages/@original`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content: fitReply(content), allowed_mentions: { parse: [] } }),
  });
  if (!r.ok) console.error(`Discord refused the /${interaction.data.name} reply: HTTP ${r.status} ${await r.text()}`);
}

const MAX_REPLY = 2000;
const FENCE = "```";

function fitReply(content) {
  if (content.length <= MAX_REPLY) return content;
  let kept = content.slice(0, MAX_REPLY - FENCE.length - 1);
  const lineEnd = kept.lastIndexOf("\n");
  if (lineEnd > 0) kept = kept.slice(0, lineEnd);
  return (kept.split(FENCE).length - 1) % 2 ? `${kept}\n${FENCE}` : kept;
}

const money = (n) => `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString("en-US")}`;
// Python's round() goes to the even number on an exact half, and the recap grades with it: 10000 / 32 pays $312, not $313.
const roundHalfEven = (x) => {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
};
const pays = (pct) => roundHalfEven(10000 / Math.min(Math.max(pct, 1), 99));
const when = (iso) =>
  new Date(iso).toLocaleString("en-US", { timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "2-digit" }) + " ET";
const pad = (text, width) => (text.length > width ? text.slice(0, width - 1) + "…" : text.padEnd(width));
// A team name with backticks would close the code block early.
const block = (lines) => "```\n" + lines.map((l) => l.replaceAll("`", "'")).join("\n") + "\n```";

function odds(board) {
  if (!board.games.length) return `No lines for week ${board.week} yet.`;
  const lines = [];
  for (const g of board.games) {
    for (const s of g.sides) lines.push(`${pad(s.team, 18)} ${s.line.padStart(5)}  pays ${money(pays(s.pct))}`);
    if (g.spread !== undefined) lines.push(`  spread ${g.spread} · o/u ${g.over_under}`);
    lines.push("");
  }
  const lock = board.locks_at ? `Picks lock ${when(board.locks_at)}.` : "";
  return `**Week ${board.week} lines** (what a $100 pick pays back)\n${block(lines.slice(0, -1))}\n${lock}`;
}

function leaderboard(board) {
  const lb = board.leaderboard;
  if (!lb) return `No games graded yet. Everyone starts with ${money(board.start)}; week ${board.week}'s picks are graded in the recap.`;
  const lines = lb.players.map((r, i) => `${String(i + 1).padStart(2)} ${pad(r.team, 18)} ${money(r.bankroll).padStart(7)} ${r.right}/${r.picked}`);
  lines.push(`   ${pad("The chalk", 18)} ${money(lb.chalk.bankroll).padStart(7)} ${lb.chalk.right}/${lb.chalk.picked}`);
  return `**Bankrolls through week ${board.graded_through}**\n${block(lines)}`;
}

const NOT_PLAYING = "You're not on this league's pick'em list. Ask the commissioner to add your Discord user id.";

async function hashedId(user, key) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(user));
  return [...new Uint8Array(mac)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

// board.json is public, so it keys players by an HMAC of the Discord id; boards built before that still use the raw id.
async function caller(board, interaction, env) {
  const user = (interaction.member?.user ?? interaction.user).id;
  const players = board.players ?? {};
  const hashed = env.PICKEM_ID_KEY ? players[await hashedId(user, env.PICKEM_ID_KEY)] : undefined;
  return { user, teamId: hashed ?? (Object.hasOwn(players, user) ? players[user] : undefined) };
}

async function openPicks(board, env, user) {
  const sides = board.open_polls.flatMap((poll) => poll.sides.map((side) => ({ poll, side })));
  const voted = await Promise.all(sides.map(({ poll, side }) => voters(env, poll, side.answer_id)));
  const open = sides.filter((_, i) => voted[i].includes(user)).map(({ side }) => `${side.team} ${side.line}: $100 to win ${money(pays(side.pct) - 100)}`);
  if (open.length) return [`Open picks for week ${board.week}:`, ...open.map((o) => `- ${o}`)];
  return board.open_polls.length ? [`No picks yet for week ${board.week}. The polls lock ${when(board.locks_at)}.`] : [];
}

async function balance(board, interaction, env) {
  const { user, teamId } = await caller(board, interaction, env);
  if (!teamId) return NOT_PLAYING;
  const row = board.leaderboard?.players.find((r) => r.team_id === teamId);
  const head = `**${board.teams[teamId] ?? teamId}**: ${money(row ? row.bankroll : board.start)}` + (row ? ` (${row.right}/${row.picked} right)` : "");
  return [head, ...(await openPicks(board, env, user))].join("\n");
}

const MARK = { won: "✅", lost: "❌", push: "➖" };

async function mypicks(board, interaction, env) {
  const { user, teamId } = await caller(board, interaction, env);
  if (!teamId) return NOT_PLAYING;
  const lines = [`**${board.teams[teamId] ?? teamId}'s picks**`];
  let bank = board.start;
  for (const week of board.pick_history?.[teamId] ?? []) {
    bank += week.points - board.stake * week.picked;
    lines.push(`Week ${week.week}: ${week.right}/${week.picked} right, ${money(week.points - board.stake * week.picked)} → ${money(bank)}`);
    for (const p of week.picks) lines.push(`${MARK[p.result]} ${p.team} ${p.line}` + (p.result === "won" ? ` (+${money(p.paid - board.stake)})` : ""));
  }
  if (lines.length === 1) lines.push("No graded picks yet.");
  return [...lines, ...(await openPicks(board, env, user))].join("\n");
}

function bracket(board) {
  const t = board.tables;
  if (!t) return "No bracket yet.";
  return [`**The bracket** (as of the ${t.from})`, t.bracket, t.toilet_bowl && `**Toilet Bowl**\n${t.toilet_bowl}`, t.odds].filter(Boolean).join("\n");
}

function postTable(title, entry, none, legend) {
  if (!entry) return none;
  return [`**${title}** (as of the ${entry.from})`, entry.table, legend].filter(Boolean).join("\n");
}

function awards(board) {
  const a = board.awards;
  if (!a) return "No recap yet, so no awards.";
  const lines = [`**Week ${a.week} awards**`];
  if (a.high_score) lines.push(`🏆 High score: ${a.high_score.team}, ${a.high_score.score}`);
  if (a.low_score) lines.push(`🪦 Low score: ${a.low_score.team}, ${a.low_score.score}`);
  if (a.closest_game) lines.push(`😬 Closest game: ${a.closest_game.winner} over ${a.closest_game.loser} by ${a.closest_game.margin}`);
  if (a.biggest_blowout) lines.push(`💥 Blowout: ${a.biggest_blowout.winner} over ${a.biggest_blowout.loser} by ${a.biggest_blowout.margin}`);
  const star = a.player_of_the_week;
  if (star) lines.push(`⭐ Player of the week: ${star.player} (${star.position}), ${star.points} for ${star.team}`);
  const boss = a.manager_of_the_week;
  if (boss) lines.push(`🧠 Manager of the week: ${boss.team}, ${boss.efficiency_pct}% lineup efficiency`);
  const pick = a.best_pickup;
  if (pick) lines.push(`🔄 Best waiver pickup: ${pick.team} added ${pick.player} (${pick.position}), ${pick.points}` + (pick.faab ? ` for $${pick.faab} FAAB` : ""));
  return lines.join("\n");
}

// Sleeper's public API needs no key; before kickoff every roster reads 0 points.
async function liveScores(board, week) {
  if (board.platform !== "sleeper" || !/^\d+$/.test(board.league_id ?? "")) return null;
  try {
    const r = await fetch(SLEEPER_MATCHUPS(board.league_id, week));
    if (!r.ok) return null;
    const scores = new Map((await r.json()).map((e) => [String(e.roster_id), Number(e.points) || 0]));
    return [...scores.values()].some((p) => p > 0) ? scores : null;
  } catch {
    return null;
  }
}

const NO_LIVE = {
  sleeper: "No live scores yet, so these are the saved projections.",
  espn: "Live scores aren't available for ESPN leagues, so these are the saved projections and lines.",
};
const score = (n) => n.toFixed(1).padStart(5);

function gameDetail(game, week, scores) {
  const { home, away } = game;
  const side = (s) => `${s.team} (${s.record})` + (s.projected ? `  proj ${s.projected.toFixed(1)}` : "") + (s.line ? `  ${s.line}` : "");
  const lines = [`**Week ${week}: ${home.team} vs ${away.team}**`, side(home), side(away)];
  if (game.spread !== undefined) lines.push(`spread ${game.spread} · o/u ${game.over_under}`);
  if (scores) lines.push(`**Live:** ${home.team} ${scores.get(home.team_id)?.toFixed(1)} - ${scores.get(away.team_id)?.toFixed(1)} ${away.team}`);
  return lines.join("\n");
}

async function matchup(board, interaction) {
  const m = board.matchups;
  if (!m) return "No matchups yet.";
  const scores = await liveScores(board, m.week);
  const note = scores ? "" : NO_LIVE[board.platform] ?? NO_LIVE.espn;
  const wanted = String(option(interaction, "team")).toLowerCase();
  if (wanted) {
    const game = m.games.find((g) => [g.home.team, g.away.team].some((t) => t.toLowerCase() === wanted));
    if (!game) return "That team has no game this week. Pick one from this league's list.";
    return [gameDetail(game, m.week, scores), note].filter(Boolean).join("\n");
  }
  if (!scores) return [`**Week ${m.week} matchups**`, m.table, note].join("\n");
  const lines = m.games.map((g) => `${pad(g.home.team, 10)} ${score(scores.get(g.home.team_id) ?? 0)} - ${score(scores.get(g.away.team_id) ?? 0)} ${pad(g.away.team, 10)}`);
  return `**Week ${m.week} live scores**\n${block(lines)}`;
}

async function voters(env, poll, answerId) {
  const r = await fetch(`${DISCORD}/channels/${poll.channel_id}/polls/${poll.message_id}/answers/${answerId}?limit=100`, {
    headers: { Authorization: `Bot ${env.DISCORD_BOT_TOKEN}` },
  });
  if (!r.ok) throw new Error(`Discord refused the poll votes (HTTP ${r.status})`);
  return (await r.json()).users.map((u) => u.id);
}
