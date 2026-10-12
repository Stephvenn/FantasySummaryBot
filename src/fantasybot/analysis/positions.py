"""Which positions can fill each lineup slot (Sleeper's slot names; ESPN's are mapped to these)."""

SLOT_ELIGIBLE = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DEF": {"DEF"},
    "WRRB_FLEX": {"RB", "WR"}, "REC_FLEX": {"WR", "TE"}, "FLEX": {"RB", "WR", "TE"},
    "SUPER_FLEX": {"QB", "RB", "WR", "TE"},
}


def can_fill(slot: str, position: str) -> bool:
    return position in SLOT_ELIGIBLE.get(slot, {slot})
