"""Meters and swing: bar length, metric accents and swung positions.

A meter is (num, den, groups). The bar is num * 4 / den quarter notes long. A
DSL section's `grid` is its cells per bar, so one step is bar_qn / grid quarter
notes: grid 16 in 4/4 is 16ths, grid 12 in 4/4 is 8th-note triplets, grid 12 in
6/8 is 16ths, grid 14 in 7/8 is 16ths.

Accents (the pulse a player leans on):
  x/2, x/4      every beat; 5/4 = 3+2, 6/4 = 3+3, 7/4 = 4+3 also lift the
                start of the second group
  6/8, 9/8, 12/8 (and 3/8)  every dotted quarter
  other x/8, x/16  grouped in 2s with a closing 3 when odd: 5/8 = 2+3,
                7/8 = 2+2+3. Each group start is a pulse.
`groups` overrides the default grouping, counted in denominator notes
("7/8 3+2+2").

Times are Fractions so a 4/4 bar classifies exactly as the old float checks did.
"""
from fractions import Fraction

DEFAULT = (4, 4, None)
DENOMINATORS = (1, 2, 4, 8, 16, 32)

# Swing: the late note of each pair lands at `amount` percent of the pair.
# 50 = straight, 66.7 = triplet swing (shuffle), 75 = dotted.
SWING_MIN, SWING_MAX = 50.0, 75.0
SWING_UNITS = (8, 16)
SHUFFLE = 66.67


class MeterError(ValueError):
    pass


def parse_meter(text):
    """'7/8' or '7/8 2+2+3' -> (7, 8, (2, 2, 3)) / (7, 8, None)."""
    parts = str(text).split()
    if not parts or len(parts) > 2 or "/" not in parts[0]:
        raise MeterError(f"meter {text!r} must look like 4/4 or 7/8 2+2+3")
    try:
        num, den = (int(x) for x in parts[0].split("/", 1))
    except ValueError:
        raise MeterError(f"meter {text!r} must look like 4/4 or 7/8 2+2+3") from None
    if not 1 <= num <= 32 or den not in DENOMINATORS:
        raise MeterError(f"meter {num}/{den}: numerator 1-32, denominator one of "
                         f"{', '.join(map(str, DENOMINATORS))}")
    groups = None
    if len(parts) == 2:
        groups = parse_groups(parts[1], num)
    return num, den, groups


def parse_groups(text, num):
    try:
        groups = tuple(int(g) for g in str(text).split("+"))
    except ValueError:
        raise MeterError(f"grouping {text!r} must look like 2+2+3") from None
    if any(g < 1 for g in groups) or sum(groups) != num:
        raise MeterError(f"grouping {text!r} must add up to {num}")
    return groups


def bar_qn(meter):
    """Bar length in quarter notes, as a Fraction."""
    num, den = meter[0], meter[1]
    return Fraction(num * 4, den)


def default_groups(num, den):
    if den <= 4:
        return {5: (3, 2), 6: (3, 3), 7: (4, 3)}.get(num)
    if num % 3 == 0:
        return (3,) * (num // 3)
    if num % 2 == 0:
        return (2,) * (num // 2)
    return (2,) * ((num - 3) // 2) + (3,)


def accents(meter):
    """-> (pulses, group_starts): sets of Fraction quarter-note offsets in the
    bar. Pulses get the beat lift; group starts (beat meters with a grouping)
    get a smaller extra lift. The downbeat is in both."""
    num, den = meter[0], meter[1]
    groups = meter[2] if len(meter) > 2 and meter[2] else default_groups(num, den)
    unit = Fraction(4, den)
    starts, at = [], Fraction(0)
    for g in groups or (num,):
        starts.append(at)
        at += g * unit
    if den <= 4:
        pulses = [i * unit for i in range(num)]
    else:
        pulses = list(starts)
    return pulses, set(starts)


def backbeats(meter):
    """Odd-numbered pulses: beats 2 and 4 in 4/4, pulse 2 in 6/8, 2 and 4 in
    12/8. Where a backbeat snare or clap is expected to sit."""
    pulses, _ = accents(meter)
    return set(pulses[1::2])


def swing_qn(pos, amount, unit):
    """Move a bar-relative position (quarter notes) by swing.

    Each pair of `unit` notes (8 -> a quarter note, 16 -> an 8th) is remapped
    piecewise: the first half of the pair stretches to `amount` percent, the
    second half shrinks into the rest. The pair's off note lands exactly at
    `amount`; finer notes keep their order. amount 50 returns pos unchanged."""
    if not amount or amount == 50:
        return pos
    pair = 8.0 / unit                    # quarter notes per pair
    k = int(pos // pair)
    r = pos - k * pair
    a = amount / 100.0
    half = pair / 2
    if r <= half:
        r2 = r * (a * pair) / half
    else:
        r2 = a * pair + (r - half) * ((1 - a) * pair) / half
    return k * pair + r2


def parse_swing(value, unit=None):
    """'shuffle' | 'straight' | a number 50-75 -> float amount."""
    v = str(value).strip().lower().rstrip("%")
    if v in ("straight", "off"):
        return 50.0
    if v in ("shuffle", "triplet"):
        return SHUFFLE
    try:
        amount = float(v)
    except ValueError:
        raise MeterError(f"swing {value!r}: a percent 50-75, 'shuffle' or "
                         "'straight'") from None
    if not SWING_MIN <= amount <= SWING_MAX:
        raise MeterError(f"swing {amount:g} out of range "
                         f"({SWING_MIN:g}-{SWING_MAX:g}; 50 = straight)")
    return amount


def parse_unit(value):
    v = str(value).strip().lower().rstrip("ths").rstrip("s")
    try:
        unit = int(v)
    except ValueError:
        unit = None
    if unit not in SWING_UNITS:
        raise MeterError(f"swing unit {value!r} must be 8 or 16")
    return unit


def label(meter):
    s = f"{meter[0]}/{meter[1]}"
    if len(meter) > 2 and meter[2]:
        s += " " + "+".join(map(str, meter[2]))
    return s
