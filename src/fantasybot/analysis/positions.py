"""Which positions can fill each lineup slot (Sleeper's slot names; ESPN's are mapped to these)."""

SLOT_ELIGIBLE = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DEF": {"DEF"},
    "WRRB_FLEX": {"RB", "WR"}, "REC_FLEX": {"WR", "TE"}, "FLEX": {"RB", "WR", "TE"},
    "SUPER_FLEX": {"QB", "RB", "WR", "TE"},
}


ALIASES = {"D/ST": "DEF", "DST": "DEF", "D": "DEF", "PK": "K"}


def can_fill(slot: str, position: str) -> bool:
    return ALIASES.get(position, position) in SLOT_ELIGIBLE.get(ALIASES.get(slot, slot), {ALIASES.get(slot, slot)})


def known_slots(lineup) -> list[str] | None:
    """The starters' slot names, or None if there are none or any isn't a slot we know."""
    slots = [ALIASES.get(p.slot, p.slot) for p in lineup if p.starter]
    return None if not slots or any(s not in SLOT_ELIGIBLE for s in slots) else slots


def best_lineup(items, slots: list[str], position, points) -> list[tuple[str, object]]:
    """Greedy best lineup as (slot, item) pairs: the tightest slots first, each taking the highest-scoring item that can fill it."""
    pool = sorted(items, key=lambda x: -points(x))
    chosen = []
    for slot in sorted(slots, key=lambda s: len(SLOT_ELIGIBLE.get(s, {s}))):
        pick = next((x for x in pool if can_fill(slot, position(x))), None)
        if pick:
            pool.remove(pick)
            chosen.append((slot, pick))
    return chosen
