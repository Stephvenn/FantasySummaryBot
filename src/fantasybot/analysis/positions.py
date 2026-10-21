"""Which positions can fill each lineup slot (Sleeper's slot names; ESPN's are mapped to these)."""

SLOT_ELIGIBLE = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DEF": {"DEF"},
    "WRRB_FLEX": {"RB", "WR"}, "REC_FLEX": {"WR", "TE"}, "FLEX": {"RB", "WR", "TE"},
    "SUPER_FLEX": {"QB", "RB", "WR", "TE"},
}


ALIASES = {"D/ST": "DEF", "DST": "DEF", "D": "DEF", "PK": "K"}  # ESPN and older data name some positions differently


def can_fill(slot: str, position: str) -> bool:
    return ALIASES.get(position, position) in SLOT_ELIGIBLE.get(ALIASES.get(slot, slot), {ALIASES.get(slot, slot)})
