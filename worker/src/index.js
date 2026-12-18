const REPO = "Stephvenn/FantasySummaryBot";
const DISPATCH = `https://api.github.com/repos/${REPO}/actions/workflows/preview.yml/dispatches`;
const BOARD = (league) => `https://raw.githubusercontent.com/${REPO}/history/${league}/board.json`;
const DISCORD = "https://discord.com/api/v10";
const EPHEMERAL = 64;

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
    if (league && interaction.data.name === "callout") return callout(await loadBoard(league), interaction);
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
  mypicks: { run: mypicks, private: true },
};

async function signedByDiscord(request, body, publicKey) {
  const signature = request.headers.get("X-Signature-Ed25519");
  const timestamp = request.headers.get("X-Signature-Timestamp");
  if (!signature || !timestamp || !publicKey) return false;
  const key = await crypto.subtle.importKey("raw", hex(publicKey), { name: "Ed25519" }, false, ["verify"]);
  return crypto.subtle.verify("Ed25519", key, hex(signature), new TextEncoder().encode(timestamp + body));
}

function hex(text) {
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
  const typed = String(option(interaction, "target")).toLowerCase();
  const teams = [...new Set(Object.values(board?.teams ?? {}))].filter((t) => t.toLowerCase().includes(typed));
  return teams.slice(0, 25).map((t) => ({ name: t.slice(0, 100), value: t.slice(0, 100) }));
}

function callout(board, interaction) {
  if (!board) return reply("No league data yet.", EPHEMERAL);
  const { owner } = caller(board, interaction);
  if (!owner) return reply(NOT_PLAYING, EPHEMERAL);
  if (!board.channel_id) return reply("Callouts open once this week's pick'em polls are up.", EPHEMERAL);
  if (interaction.channel_id !== board.channel_id) return reply(`Callouts only count in <#${board.channel_id}>.`, EPHEMERAL);
  const wanted = String(option(interaction, "target")).toLowerCase();
  const target = Object.values(board.teams).find((t) => t.toLowerCase() === wanted);
  if (!target) return reply("Pick a team from this league's list.", EPHEMERAL);
  const claim = String(option(interaction, "claim")).replace(/\s+/g, " ").trim().slice(0, 150);
  if (!claim) return reply("Say what you're calling out.", EPHEMERAL);
  const by = board.teams[owner] ?? owner;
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
    body: JSON.stringify({ content: content.slice(0, 2000), allowed_mentions: { parse: [] } }),
  });
  if (!r.ok) console.error(`Discord refused the /${interaction.data.name} reply: HTTP ${r.status} ${await r.text()}`);
}

const money = (n) => `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString("en-US")}`;
const pays = (pct) => Math.round(10000 / Math.min(Math.max(pct, 1), 99));
const when = (iso) =>
  new Date(iso).toLocaleString("en-US", { timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "2-digit" }) + " ET";
const pad = (text, width) => (text.length > width ? text.slice(0, width - 1) + "…" : text.padEnd(width));
const block = (lines) => "```\n" + lines.join("\n") + "\n```";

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
  const rows = [...lb.players].sort((a, b) => b.bankroll - a.bankroll);
  const lines = rows.map((r, i) => `${String(i + 1).padStart(2)} ${pad(r.team, 18)} ${money(r.bankroll).padStart(7)} ${r.right}/${r.picked}`);
  lines.push(`   ${pad("The chalk", 18)} ${money(lb.chalk.bankroll).padStart(7)} ${lb.chalk.right}/${lb.chalk.picked}`);
  return `**Bankrolls through week ${board.graded_through}**\n${block(lines)}`;
}

const NOT_PLAYING = "You're not on this league's pick'em list. Ask the commissioner to add your Discord username.";

function caller(board, interaction) {
  const user = (interaction.member?.user ?? interaction.user).username.toLowerCase();
  return { user, owner: board.players[user] };
}

async function openPicks(board, env, user) {
  const open = [];
  for (const poll of board.open_polls) {
    for (const side of poll.sides) {
      if ((await voters(env, poll, side.answer_id)).includes(user)) open.push(`${side.team} ${side.line}: $100 to win ${money(pays(side.pct) - 100)}`);
    }
  }
  if (open.length) return [`Open picks for week ${board.week}:`, ...open.map((o) => `- ${o}`)];
  return board.open_polls.length ? [`No picks yet for week ${board.week}. The polls lock ${when(board.locks_at)}.`] : [];
}

async function balance(board, interaction, env) {
  const { user, owner } = caller(board, interaction);
  if (!owner) return NOT_PLAYING;
  const row = board.leaderboard?.players.find((r) => r.owner === owner);
  const head = `**${board.teams[owner] ?? owner}**: ${money(row ? row.bankroll : board.start)}` + (row ? ` (${row.right}/${row.picked} right)` : "");
  return [head, ...(await openPicks(board, env, user))].join("\n");
}

const MARK = { won: "✅", lost: "❌", push: "➖" };

async function mypicks(board, interaction, env) {
  const { user, owner } = caller(board, interaction);
  if (!owner) return NOT_PLAYING;
  const lines = [`**${board.teams[owner] ?? owner}'s picks**`];
  let bank = board.start;
  for (const week of board.pick_history?.[owner] ?? []) {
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

async function voters(env, poll, answerId) {
  const r = await fetch(`${DISCORD}/channels/${poll.channel_id}/polls/${poll.message_id}/answers/${answerId}?limit=100`, {
    headers: { Authorization: `Bot ${env.DISCORD_BOT_TOKEN}` },
  });
  if (!r.ok) throw new Error(`Discord refused the poll votes (HTTP ${r.status})`);
  return (await r.json()).users.map((u) => u.username.toLowerCase());
}
