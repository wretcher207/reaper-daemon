"""Taste and humanize: velocity contour, timing, hand lean, rolls, swing.

Same philosophy as the drum and guitar engines: a deterministic musical contour
carries the dynamics (metric accents, the top voice of a piano chord, a phrase
that rises and falls) and randomness is only garnish. Every number a musician
would argue about comes from the active style's "keys" section
(styles.section("keys")); DEFAULTS below is the fallback and matches
styles/neutral.json.
"""
import sys
from pathlib import Path

DEFAULTS = {
    # dynamic name -> velocity center (the drum engine's feel names)
    "dynamics": {"ppp": 30, "pp": 45, "p": 60, "mp": 72,
                 "mf": 88, "f": 104, "ff": 117, "fff": 125},
    "vel_spread": 24,        # a note stays within center +/- this
    "vel_sigma": 3.5,        # random garnish, velocity units
    "downbeat": 8,           # bar start
    "group": 4,              # start of every other beat group
    "backbeat": 3,           # 4/4 beats 2 and 4, 12/8 groups 2 and 4
    "offbeat": -4,           # anything between beat-group starts
    "accent": 12,            # an X in a grid
    "top_voice": 6,          # piano melody note on top of the chord
    "phrase": 8,             # phrase arc size, velocity units
    "jitter_ms": 6.0,        # timing spread (sigma), capped at twice this
    "lh_lag_ms": 8.0,        # left hand lands this much late
    "roll_ms": 30.0,         # chord roll, first to last note
    "legato_ms": 40.0,       # overlap into the next note for legato lines
    "stab_ms": 90.0,         # stab note length
    "gate": 0.9,             # comping note length as a fraction of its step
    "cc_floor": 40,          # swell / strings CC1 low point
    "cc_peak": 110,          # swell / strings CC1 high point
}

PHRASE_SHAPES = ("arc", "cresc", "decresc", "flat")


def taste(style=None):
    """DEFAULTS merged with the style's keys section."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    section = {}
    root = Path(__file__).resolve().parents[3]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        import styles
        section = styles.section("keys", name=style)
    except ImportError:                               # engine copied out of the repo
        if style:
            raise
    for k, v in section.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def ms_to_ticks(ms, tempo, ppq):
    return ms / 1000.0 * tempo / 60.0 * ppq


def dynamic_center(t, dynamic):
    dyn = t["dynamics"]
    if dynamic not in dyn:
        raise ValueError(f"unknown dynamic {dynamic!r} (use {', '.join(dyn)})")
    return dyn[dynamic]


def metric_weight(t, meter, pos, ppq):
    """Velocity offset for a note at tick `pos` within its bar."""
    starts = meter.group_starts(ppq)
    if pos == 0:
        return t["downbeat"]
    if pos in starts:
        g = starts.index(pos)
        back = (meter.num, meter.den) in ((4, 4), (12, 8)) and g in (1, 3)
        return t["group"] + (t["backbeat"] if back else 0)
    return t["offbeat"]


def phrase_weight(t, shape, tick, phrase_ticks):
    """-phrase/2 .. +phrase/2 across one phrase."""
    if shape == "flat" or phrase_ticks <= 0:
        return 0.0
    x = (tick % phrase_ticks) / phrase_ticks
    size = float(t["phrase"])
    if shape == "cresc":
        return size * (x - 0.5)
    if shape == "decresc":
        return size * (0.5 - x)
    if shape == "arc":
        return size * (0.5 - abs(x - 0.6) / 0.6)     # rises to 60%, eases off
    raise ValueError(f"unknown phrase shape {shape!r} (use {', '.join(PHRASE_SHAPES)})")


def swing_offset(tick, unit, amount):
    """Delay for the off half of each swing pair. amount 0 = straight,
    1 = full triplet swing (the off note lands at 2/3 of the pair)."""
    if amount <= 0 or unit <= 0:
        return 0
    if (tick // unit) % 2 == 1 and tick % unit == 0:
        return int(round(amount * unit / 3.0))
    return 0


def clamp(v, lo, hi):
    return int(round(max(lo, min(hi, v))))
