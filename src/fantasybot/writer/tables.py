"""Monospace tables for Discord."""

from __future__ import annotations

import re
import unicodedata
from typing import Callable

from ..analysis.odds import pct_text
from ..pickem import STAKE
from .checks import PLACEHOLDER

NAME_WIDTH = 11  # tables stay under ~38 columns: a phone in portrait shows about that many monospace characters before scrolling


def _width(text: str) -> int:
    """Display width: emoji and CJK characters take two columns in a monospace block."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" or ord(c) >= 0x1F000 else 0 if unicodedata.combining(c) or c in "\u200d\ufe0f" else 1 for c in text)


def _fit(team: str, width: int = NAME_WIDTH) -> str:
    """The team name cut to `width` display columns (with an ellipsis), and with nothing that could break out of the code block."""
    team = team.replace("`", "'").replace("\n", " ").strip()
    if _width(team) <= width:
        return team
    out = ""
    for c in team:
        if _width(out + c) > width - 1:
            break
        out += c
    return out + "…"


def _name(team: str) -> str:
    fitted = _fit(team)
    return fitted + " " * (NAME_WIDTH - _width(fitted))


def _move(change: int | None) -> str:
    if not change:
        return " "
    return ("▲" if change > 0 else "▼") + str(abs(change))


def _block(lines: list[str]) -> str:
    return "```\n" + "\n".join(line.replace("`", "'") for line in lines) + "\n```" if lines else ""  # a backtick in a name would end the block


STATUS_MARK = {"clinched_top_seed": " ✓1", "clinched": " ✓", "eliminated": " ✗"}


def _odds(r: dict) -> str:
    """Playoff odds for the table: the clinch mark instead of a percentage once it's settled, and never a rounded-up certainty."""
    mark = STATUS_MARK.get(r.get("playoff_status"))
    if mark:
        return mark.strip().rjust(4)
    pct = r.get("playoff_pct", 0) or 0
    if 99.5 <= pct < 100:
        return ">99%"
    if 0 < pct < 0.5:
        return "<1%".rjust(4)
    return f"{pct:.0f}%".rjust(4)


def standings_table(facts: dict) -> str:
    rows = facts.get("standings") or []
    with_odds = any("playoff_pct" in r for r in rows)
    with_power = any(r.get("power_rank") for r in rows)  # the season's Wrapped has no power ranking
    lines = [f"{'#':>2} {'Team':<{NAME_WIDTH}} {'Rec':>5} {'PF':>6}" + (f" {'Pwr':>4}" if with_power else "") + (" Odds" if with_odds else "")]
    for r in rows:
        line = f"{r['rank']:>2} {_name(r['team'])} {r['record']:>5} {r['points_for']:>6.1f}"
        if with_power:
            power = f"{r.get('power_rank') or ''}{_move(r.get('power_change')).strip()}"
            line += f" {power:>4}"
        if with_odds:
            line += " " + _odds(r)
        elif STATUS_MARK.get(r.get("playoff_status")):
            line += STATUS_MARK[r["playoff_status"]]
        lines.append(line.rstrip())
    return _block(lines) if rows else ""


def power_table(facts: dict) -> str:
    """Power rankings with the week's movement, all-play record and scoring average."""
    rows = sorted((r for r in facts.get("standings") or [] if r.get("power_rank")), key=lambda r: r["power_rank"])
    lines = [f"{'#':>2} {'Team':<{NAME_WIDTH}} {'Move':>3} {'Rec':>5} {'AP':>5} {'Avg':>5}"]
    lines += [f"{r['power_rank']:>2} {_name(r['team'])} {_move(r.get('power_change')):>3} {r['record']:>5} {r.get('all_play', ''):>5} {r.get('avg_score') or 0:>5.1f}" for r in rows]
    return _block(lines) if rows else ""


def _round_header(lines: list[str], games: list[dict], i: int) -> None:
    """A bracket game's round, above the first game of each round."""
    g = games[i]
    if "round" in g and (i == 0 or games[i - 1].get("round") != g["round"]):
        if lines:
            lines.append("")
        lines.append(g["round"])


def scoreboard_table(facts: dict) -> str:
    lines: list[str] = []
    games = [g for g in facts.get("games") or [] if "bye" not in g and "winner" in g]
    for i, g in enumerate(games):
        _round_header(lines, games, i)
        h, a = g["home"], g["away"]
        w, l = (h, a) if h["score"] >= a["score"] else (a, h)
        lines.append(f"{_name(w['team'])} {w['score']:>5.1f} - {l['score']:<5.1f} {_fit(l['team'], 9)}")
    return _block(lines)


def matchups_table(facts: dict) -> str:
    lines: list[str] = []
    games = facts.get("matchups") or facts.get("next_week_matchups") or []
    for i, g in enumerate(games):
        _round_header(lines, games, i)
        h, a = g["home"], g["away"]
        lines.append(f"{_name(h['team'])} {h['record']:>4} v {a['record']:<4} {_fit(a['team'], NAME_WIDTH)}")
        if o := g.get("odds"):
            ml = o["moneyline"]
            lines.append(f"  {ml[h['team'].strip()]} / {ml[a['team'].strip()]} · spread {o['spread']} · o/u {o['over_under']:g}")
    return _block(lines)


def dynasty_table(facts: dict) -> str:
    rows = facts.get("outlook") or []
    lines = [f"{'#':>2} {'Team':<{NAME_WIDTH}} {'Fut':>3} {'Now':>3} {'Age':>4} {'Pk':>2}"]
    for r in rows:
        age = f"{r['avg_age']:.1f}" if r.get("avg_age") else "-"
        lines.append(f"{r['future_rank']:>2} {_name(r['team'])} {r['future_score']:>3} #{r['win_now_rank']:<2} {age:>4} {r.get('pick_count', 0):>2} {r['window'].split()[0]}")
    return _block(lines) if rows else ""


def luck_table(facts: dict) -> str:
    """Luck bars and strength of schedule for every team."""
    rows = (facts.get("schedule_luck") or {}).get("teams") or []
    ahead = any(r.get("ahead_rank") for r in rows)
    lines = [f"{'Team':<{NAME_WIDTH}} {'Rec':>4} {'Luck':>4} {'':7} {'Pst':>3}" + (f" {'Nxt':>3}" if ahead else "")]
    for r in rows:
        n = min(3, round(abs(r["luck"]) * 2))
        bar = ("░" * n).rjust(3) + "|" + ("█" * n if r["luck"] > 0 else "").ljust(3) if r["luck"] < 0 else "   |" + ("█" * n).ljust(3)
        nxt = f" {r.get('ahead_rank') or '':>3}" if ahead else ""
        lines.append(f"{_name(r['team'])} {r['record']:>4} {r['luck']:>+4.1f} {bar} {r.get('faced_rank') or '':>3}{nxt}".rstrip())
    return _block(lines) if rows else ""


END_LINE = {"bracket": "CHAMPION", "losers_bracket": "LAST PLACE"}
ROUND_SHORT = {"Quarterfinals": "QF", "Semifinals": "SF"}
SLOT_WIDTH = 21  # seed, name and score: "  4 San Antoni… 110.3"


def _pad(text: str, width: int) -> str:
    return text + " " * max(width - _width(text), 0)


def _round_short(round_names: dict[int, str], rnd: int) -> str:
    return ROUND_SHORT.get(round_names.get(rnd, ""), f"rd {rnd}")


def _slot(side: dict, round_names: dict[int, str]) -> str:
    """One side of a bracket game: the team with its score, or the earlier game that fills the spot (never the teams
    that might, which would read as if one had already advanced)."""
    if "team" in side:
        score = f"{side['score']:>5.1f}" if "score" in side else ""
        return _pad(f"{side['seed']:>3} {_name(side['team'])} {score}", SLOT_WIDTH)
    f = side["feeder"]
    return _pad(f" {f['verb'].capitalize()} of {_round_short(round_names, f['round'])} game {f['game']}", SLOT_WIDTH)


def _bracket_table(facts: dict, key: str) -> str:
    """A bracket drawn round by round: each game joins its two teams and points to the one who moves on."""
    br = facts.get(key) or {}
    games = br.get("games") or []
    round_names = {g["round"]: g.get("round_name") or f"Round {g['round']}" for g in games}
    lines: list[str] = []
    for i, g in enumerate(games):
        if i == 0 or g["round"] != games[i - 1]["round"]:
            if lines:
                lines.append("")
            lines.append(f"{round_names[g['round']].removeprefix('Toilet Bowl ').upper()} · WK {g['week']}")
            if i == 0:
                byes = [f"{_slot(e, round_names)} ─── bye" for e in br.get("round_one_byes") or []]
                lines += byes + [""] * bool(byes)
        else:
            lines.append("")
        a, b = g["teams"]
        moved = _fit(g["advances"]) if g.get("status") == "final" else ""
        number = "" if g.get("is_final_round") else f" {_round_short(round_names, g['round'])} game {sum(x['round'] == g['round'] for x in games[:i + 1])}"
        lines += [f"{_slot(a, round_names)} ─┐{number}", f"{_slot(b, round_names)} ─┴─ {moved}".rstrip()]
        if g.get("is_final_round") and moved:
            lines += ["", f"{END_LINE[key]}: {_fit(g['advances'], 36 - len(END_LINE[key]))}"]
    return _block(lines)


def bracket_table(facts: dict) -> str:
    return _bracket_table(facts, "bracket")


def losers_table(facts: dict) -> str:
    return _bracket_table(facts, "losers_bracket")


def gameday_table(facts: dict) -> str:
    """Each bracket game so far: points banked, starters still to play and the chance to win."""
    lines = []
    for m in facts.get("matchups") or []:
        if lines:
            lines.append("")
        lines.append(("Toilet Bowl" if m["bracket"] != "playoffs" else "Playoffs") + f" · Round {m['round']}")
        for t in m["teams"]:
            pct = m["chance_to_win_pct"][t["team"]]
            if (done := m.get("decided")):
                odds = "won" if done["winner"] == t["team"] else "lost"
            else:
                odds = ">99.9%" if pct >= 99.95 else "<0.01%" if pct < 0.005 else pct_text(pct)
            lines.append(f"{_name(t['team'])} {t['points_so_far']:>5.1f} {t['starters_left']:>2} left {odds:>6}")
    return _block(lines)


def odds_table(facts: dict) -> str:
    """Title odds, and last-place odds when the league plays a Toilet Bowl."""
    lines = []
    for key, field, title in (("bracket", "title_odds_pct", "Title odds"), ("losers_bracket", "last_place_odds_pct", "Last-place odds")):
        rows = (facts.get(key) or {}).get(field) or []
        if not rows:
            continue
        if lines:
            lines.append("")
        lines.append(title)
        for r in rows:
            shown = pct_text(r["pct"]) if isinstance(r["pct"], (int, float)) else f"<{str(r['pct']).split()[-1]}%"  # older posts saved "under 1"
            lines.append(f"{_name(r['team'])} {shown:>6} {r.get('odds', ''):>5}".rstrip())
    return _block(lines)


def draft_table(facts: dict) -> str:
    """Next season's rookie draft: the lottery teams, the other playoff teams worst record first, and the champion last."""
    order = facts.get("rookie_draft_order")
    if not order:
        return ""
    lines = [f"Lottery · picks {order['lottery_picks']}", "   (order drawn later)"] + [f"   {_name(t['team'])} {t['record']:>5}" for t in order["lottery_teams"]]
    lines += ["", f"Picks {order['playoff_picks']} · worst record first"] + ["   (all but the champion)"] * (not order.get("champion"))
    lines += [f"{p.get('pick', ''):>2} {_name(p['team'])} {p['record']:>5}" for p in order["playoff_order"]]
    lines += ["", f"Pick {order['champion_pick']} · the champion"]
    if order.get("champion"):
        lines.append(f"{order['champion_pick']:>2} {_name(order['champion'])}")
    return _block(lines)


def pickem_table(facts: dict) -> str:
    """The season pick'em bankrolls with this week's net, and the chalk last."""
    pk = facts.get("pickem")
    if not pk:
        return ""
    net = lambda r: r["points"] - STAKE * r["picked"]
    week = {r["team_id"]: net(r) for r in pk["this_week"]["players"]}
    lines = [f"{'':>{NAME_WIDTH + 3}} {'Bank':>6} {'Week':>5} Hit"]
    for i, r in enumerate(pk["season"]["players"], 1):
        lines.append(f"{i:>2} {_name(r['team'])} {r['bankroll']:>6,} {week.get(r['team_id'], 0):>+5,} {r['right']}/{r['picked']}")
    chalk = pk["season"]["chalk"]
    lines.append(f"   {_name('The chalk')} {chalk['bankroll']:>6,} {net(pk['this_week']['chalk']):>+5,} {chalk['right']}/{chalk['picked']}")
    return _block(lines)


PLACEHOLDERS: dict[str, Callable[[dict], str]] = {
    "{{GAMEDAY_TABLE}}": gameday_table,
    "{{BRACKET_TABLE}}": bracket_table,
    "{{ODDS_TABLE}}": odds_table,
    "{{LOSERS_TABLE}}": losers_table,
    "{{LUCK_TABLE}}": luck_table,
    "{{STANDINGS_TABLE}}": standings_table,
    "{{SCOREBOARD_TABLE}}": scoreboard_table,
    "{{MATCHUPS_TABLE}}": matchups_table,
    "{{DYNASTY_TABLE}}": dynasty_table,
    "{{DRAFT_TABLE}}": draft_table,
    "{{PICKEM_TABLE}}": pickem_table,
}


REQUIRED = {
    "dynasty": [("{{DYNASTY_TABLE}}", "## 🔮 Dynasty Outlook")],
    "gameday": [("{{GAMEDAY_TABLE}}", "## 📍 Where It Stands")],
    "wrapped": [("{{STANDINGS_TABLE}}", "## 📊 Final Standings"), ("{{DRAFT_TABLE}}", "## 🎟️ Rookie Draft Order")],
}


def _required(facts: dict) -> list[tuple[str, str]]:
    if facts.get("report") in REQUIRED:
        return REQUIRED[facts["report"]]
    playoffs = (facts.get("league") or {}).get("is_playoffs")
    # The draft order gets its own section when it is first set and when the champion makes it final; in between the
    # writer adds it only if it writes about it.
    draft = not playoffs or "champion" in (facts.get("rookie_draft_order") or {})
    return ([] if playoffs else [("{{STANDINGS_TABLE}}", "## 📊 Standings")]) + [
        ("{{BRACKET_TABLE}}", "## 🏆 The Bracket"), ("{{LOSERS_TABLE}}", "## 🚽 Toilet Bowl")] + (
        [("{{DRAFT_TABLE}}", "## 🎟️ Draft Order")] if draft else []) + [("{{PICKEM_TABLE}}", "## 🗳️ Pick'em")]


def render_tables(text: str, facts: dict) -> str:
    """Swap placeholders for real tables; a report's required tables (those it has data for) are added at the end if the
    writer left them out."""
    required = _required(facts)
    missing = [(token, heading) for token, heading in required if token not in text]
    for token, build in PLACEHOLDERS.items():
        if token in text:
            text = text.replace(token, build(facts))
    for token, heading in missing:
        if (table := PLACEHOLDERS[token](facts)):
            text = text.rstrip() + f"\n\n{heading}\n" + table
    return PLACEHOLDER.sub("", text)
