"""Story angles for the weekly posts: the most interesting things in the data, each with its evidence and the question it raises.

A list of results and transactions is what the plain template already gives. What a post needs is a take: why something
happened and what it means for the playoff race. These hooks find the angles (an odds swing, a record that disagrees with the
roster, a must-win game, a trap game) and attach the numbers behind them, so the writer explains and argues instead of reciting.
Everything here is plain facts from the report's own data; the writer supplies the opinion."""

from __future__ import annotations


def _rows(facts: dict) -> list[dict]:
    return [r for r in facts.get("standings") or [] if r.get("team")]


def _pct(x) -> str:
    return f"{x:.0f}%" if x is not None else "?"


def _result(facts: dict, team: str) -> str | None:
    """How the team's game went this week, e.g. 'won by 1.4 over St. Brown Town' (recap only)."""
    for g in facts.get("games") or []:
        if "winner" not in g or "home" not in g:
            continue
        sides = {g["home"]["team"].strip(): g["away"], g["away"]["team"].strip(): g["home"]}
        if team in sides:
            opp = sides[team]["team"].strip()
            if g["winner"].strip() == team:
                return f"won by {g['margin']:.1f} over {opp}"
            return f"lost by {g['margin']:.1f} to {opp}"
    return None


def _bubble(rows: list[dict], lo: float = 15, hi: float = 85) -> list[dict]:
    return [r for r in rows if r.get("playoff_pct") is not None and lo <= r["playoff_pct"] <= hi]


def recap_hooks(facts: dict, limit: int = 8) -> list[dict]:
    rows = _rows(facts)
    hooks: list[tuple[float, dict]] = []
    add = lambda score, angle, teams, evidence, question: hooks.append((score, {"angle": angle, "teams": teams, "evidence": evidence, "question": question}))  # noqa: E731

    # Playoff odds swings: the clearest "what this week changed".
    moved = [r for r in rows if r.get("playoff_pct_change") not in (None, 0)]
    for r in sorted(moved, key=lambda r: -abs(r["playoff_pct_change"]))[:2]:
        ch, how = r["playoff_pct_change"], _result(facts, r["team"].strip())
        if abs(ch) >= 5:
            add(abs(ch) + 20, "odds swing", [r["team"].strip()],
                f"{r['team'].strip()}'s playoff odds {'rose' if ch > 0 else 'fell'} by about {abs(ch):.0f} points this week"
                + (f" after they {how}" if how else "") + f"; they are {r['record']} with {_pct(r.get('playoff_pct'))} odds now",
                "Is this a real turning point for their season, or noise? What decides the next two weeks?")

    # Record vs. roster and power rank: is the record lying?
    for r in rows:
        gap = r["rank"] - (r.get("power_rank") or r["rank"])
        strength = r.get("roster_strength_pct")
        if abs(gap) >= 3:
            lk = next((x for x in (facts.get("schedule_luck") or {}).get("teams", []) if x["team"].strip() == r["team"].strip()), None)
            extra = f"; wins vs an average schedule: expected {lk['expected_wins']}, actual {lk['wins']:g}" if lk else ""
            add(abs(gap) * 3, "record vs power rank", [r["team"].strip()],
                f"{r['team'].strip()} is {r['record']} (#{r['rank']} in the standings) but #{r['power_rank']} in the power rankings"
                + (f", with a roster strength of {strength} (100 is average)" if strength else "") + extra,
                "Is the record flattering them or hiding how good they are? Should the league trust it?")

    # Luck at the extremes.
    sl = facts.get("schedule_luck") or {}
    for key, word in (("luckiest", "lucky"), ("unluckiest", "unlucky")):
        t = next((x for x in sl.get("teams", []) if x["team"].strip() == (sl.get(key) or "")), None)
        if t and abs(t["luck"]) >= 1.0:
            add(abs(t["luck"]) * 6, f"the {word} team", [t["team"].strip()],
                f"{t['team'].strip()} is {t['record']} but an average schedule would have given them {t['expected_wins']} wins (luck {t['luck']:+.1f}); all-play record {t['all_play']}",
                "Does the schedule keep helping or hurting them, and what do the rest of their opponents look like?")

    # Streaks worth a headline.
    for r in rows:
        s = r.get("streak") or ""
        if s[:1] in "WL" and s[1:].isdigit() and int(s[1:]) >= 4:
            add(int(s[1:]) * 3, "a streak", [r["team"].strip()],
                f"{r['team'].strip()} has {r['streak_plain']} and sits at {r['record']} with {_pct(r.get('playoff_pct'))} playoff odds",
                "What is driving it, and who ends it?")

    # The playoff cut line.
    bubble = _bubble(rows)
    if len(bubble) >= 2:
        add(25, "the bubble", [r["team"].strip() for r in bubble],
            "Teams still genuinely in the race (15% to 85% playoff odds): " + ", ".join(f"{r['team'].strip()} {_pct(r['playoff_pct'])}" for r in bubble),
            "Who gets in, who is out of time, and which of them has the easier road?")

    # Close games decided by one player or one lineup choice.
    for g in (facts.get("what_decided_each_game") or [])[:3]:
        if g.get("heartbreaker") or g.get("loser_would_have_won_by_starting"):
            bits = [f"{g['winner']} beat {g['loser']} by {g['margin']:.1f}"]
            for k in ("carried_by", "loser_would_have_won_by_starting", "loser_sunk_by"):
                if g.get(k):
                    bits.append(g[k])
            add(30 - g["margin"], "a game that turned on one thing", [g["winner"], g["loser"]], "; ".join(bits),
                "Was it skill, luck or a lineup mistake, and what does it do to each team's season?")

    bad = (facts.get("awards") or {}).get("bad_beat")
    if bad:
        add(22, "the bad beat", [bad["team"]], f"{bad['team']} scored {bad['score']:.1f}, the highest score of anyone who lost", "Does the schedule owe them?")
    up = (facts.get("awards") or {}).get("biggest_upset")
    if up:
        add(24, "the upset", [up["winner"], up["loser"]],
            f"{up['winner']} (expected {up['winner_expected']:.1f}) beat {up['loser']} (expected {up['loser_expected']:.1f}), underdogs by {up['underdog_by']:.1f}",
            "A one-week fluke or a sign the ranking is wrong?")
    for b in (facts.get("lineup_blunders") or [])[:2]:
        if b.get("cost_them_the_game"):
            add(35, "a lineup mistake that cost a game", [b["team"]], f"{b['team']} benched {b['benched']} for {b['started_instead']}, leaving {b['points_left']:.1f} points on the bench in a loss they could have won",
                "How much does one decision like this matter to their playoff chances?")
    for a in facts.get("playoff_alerts") or []:
        add(40, "a playoff milestone", [], a if isinstance(a, str) else str(a), "What does it change for everyone else?")

    return [h for _, h in sorted(hooks, key=lambda x: -x[0])][:limit]


def preview_hooks(facts: dict, limit: int = 8) -> list[dict]:
    rows = _rows(facts)
    by = {r["team"].strip(): r for r in rows}
    hooks: list[tuple[float, dict]] = []
    add = lambda score, angle, teams, evidence, question: hooks.append((score, {"angle": angle, "teams": teams, "evidence": evidence, "question": question}))  # noqa: E731
    injured: dict[str, int] = {}
    for i in facts.get("injured_starters") or []:
        injured[i["team"].strip()] = injured.get(i["team"].strip(), 0) + 1
    edges = {frozenset((e["home"].strip(), e["away"].strip())): e["edges"] for e in facts.get("position_edges") or []}

    for g in facts.get("matchups") or []:
        h, a = g["home"], g["away"]
        ht, at = h["team"].strip(), a["team"].strip()
        ho, ao = h.get("playoff_pct"), a.get("playoff_pct")
        pair = f"{ht} ({h['record']}) vs {at} ({a['record']})"
        if ho is not None and ao is not None and 15 <= ho <= 85 and 15 <= ao <= 85:
            add(60 - abs(ho - ao) / 2, "a must-win game", [ht, at], f"{pair}: playoff odds {_pct(ho)} and {_pct(ao)}, both still in the race",
                "Who needs this one more, and what does the loser's season look like afterwards?")
        gap = (h.get("power_rank") or 0) - (a.get("power_rank") or 0)
        if h.get("power_rank") and a.get("power_rank") and abs(gap) >= 5:
            fav, dog = (at, ht) if gap > 0 else (ht, at)
            add(abs(gap) * 3, "a mismatch", [fav, dog], f"{pair}: power rank #{by.get(fav, {}).get('power_rank')} against #{by.get(dog, {}).get('power_rank')}"
                + (f"; {injured[fav]} starters questionable for {fav}" if injured.get(fav, 0) >= 2 else ""),
                "Is it as lopsided as it looks, or is there a trap in it?")
        sh, sa = h.get("streak") or "", a.get("streak") or ""
        for hot, cold, hs, cs in ((ht, at, sh, sa), (at, ht, sa, sh)):
            if hs[:1] == "W" and hs[1:].isdigit() and int(hs[1:]) >= 3 and cs[:1] == "L" and cs[1:].isdigit() and int(cs[1:]) >= 2:
                add(35, "hot against cold", [hot, cold], f"{pair}: {hot} has won {hs[1:]} straight and {cold} has lost {cs[1:]} in a row", "Does the streak mean anything, or does the matchup decide it?")
        if frozenset((ht, at)) in edges and edges[frozenset((ht, at))]:
            add(18, "where the lineups differ", [ht, at], f"{pair}: " + "; ".join(edges[frozenset((ht, at))]), "Which position battle decides it?")

    for r in rows:
        st = r.get("roster_strength_pct")
        w, l = (int(x) for x in (r["record"].split("-")[:2])) if "-" in r["record"] else (0, 0)
        if st and w + l:
            if st >= 108 and w / (w + l) <= 0.5:
                add(30, "a good roster with a bad record", [r["team"].strip()], f"{r['team'].strip()} is {r['record']} but has a roster strength of {st} (100 is average) and the #{r.get('power_rank')} power rank",
                    "Is a bounce-back coming, or is something holding them back?")
            elif st <= 95 and w / (w + l) >= 0.67:
                add(30, "a good record on a thin roster", [r["team"].strip()], f"{r['team'].strip()} is {r['record']} but has a roster strength of only {st} (100 is average) and the #{r.get('power_rank')} power rank",
                    "How long can they keep winning, and when does it catch up with them?")

    bubble = _bubble(rows)
    if len(bubble) >= 2:
        add(25, "the bubble", [r["team"].strip() for r in bubble], "Teams still genuinely in the race (15% to 85% playoff odds): " + ", ".join(f"{r['team'].strip()} {_pct(r['playoff_pct'])}" for r in bubble),
            "Which of these games moves the race the most?")
    return [h for _, h in sorted(hooks, key=lambda x: -x[0])][:limit]
