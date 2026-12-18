"""The preview's upset candidates and dark horses: where an underdog has a case, and the long shots worth a bold call."""

from __future__ import annotations

UPSET_CANDIDATES = 2
DARK_HORSES = 3
RANK_POINTS = 5.0
EDGE_POINTS = 6.0


def _favorite(g: dict) -> tuple[dict, dict, float] | None:
    """(favorite, underdog, gap): by projection when both sides have one, else by power rank."""
    h, a = g.get("home") or {}, g.get("away") or {}
    if not h.get("team") or not a.get("team"):
        return None
    if h.get("projected") is not None and a.get("projected") is not None:
        fav, dog = (h, a) if h["projected"] >= a["projected"] else (a, h)
        return fav, dog, fav["projected"] - dog["projected"]
    if h.get("power_rank") and a.get("power_rank"):
        fav, dog = (h, a) if h["power_rank"] <= a["power_rank"] else (a, h)
        return fav, dog, RANK_POINTS * (dog["power_rank"] - fav["power_rank"])
    return None


def upset_watch(facts: dict) -> list[dict]:
    """The underdogs with the best case this week, closest games and most edges first; a game in the Toilet Bowl doesn't count."""
    edges = {frozenset((e["home"].strip(), e["away"].strip())): e["edges"] for e in facts.get("position_edges") or []}
    injured = facts.get("injured_starters") or []
    out = []
    for g in facts.get("matchups") or []:
        if "Toilet" in (g.get("round") or "") or not (fav_dog := _favorite(g)):
            continue
        fav, dog, gap = fav_dog
        f, d = fav["team"].strip(), dog["team"].strip()
        case = [e for e in edges.get(frozenset((f, d)), []) if f": {d} by " in e]
        case += [f"{f}'s {r['player']} ({r['position']}) is {r['status'].lower()}" for r in injured if r.get("team", "").strip() == f]
        if str(dog.get("streak", "")).startswith("W") and str(fav.get("streak", "")).startswith("L"):
            case.append(f"{d} is on {dog['streak']}, {f} on {fav['streak']}")
        row = {"underdog": d, "favorite": f, "case": case}
        if dog.get("projected") is not None and fav.get("projected") is not None:
            row["projected"] = f"{d} {dog['projected']:.1f}, {f} {fav['projected']:.1f}"
        out.append((gap - EDGE_POINTS * len(case), row))
    return [row for _, row in sorted(out, key=lambda x: x[0])[:UPSET_CANDIDATES]]


def dark_horses(facts: dict) -> list[dict]:
    """Long shots to win it all: by title odds once the bracket is set, else by playoff odds."""
    odds = (facts.get("bracket") or {}).get("title_odds_pct")
    if odds:
        alive = [r for r in odds if r.get("pct")]
        return [{"team": r["team"], "title_odds_pct": r["pct"], "odds": r.get("odds")} for r in alive[len(alive) // 2:]][-DARK_HORSES:]
    rows = [r for r in facts.get("standings") or [] if r.get("playoff_pct") is not None and 5 <= r["playoff_pct"] <= 60]
    return [{"team": r["team"].strip(), "record": r["record"], "power_rank": r.get("power_rank"), "playoff_pct": r["playoff_pct"]}
            for r in sorted(rows, key=lambda r: r.get("power_rank") or 99)[:DARK_HORSES]]
