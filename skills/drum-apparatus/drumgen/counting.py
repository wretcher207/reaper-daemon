"""counting: odd groupings like 3+3+5+5 turned into step-grid lanes.

A phrase is a run of blocks ("3+3+5+5"). Laid across some bars it gives lane
rows for the groove DSL, so the result renders through groovekit like any
other part: this module writes cells, never MIDI or velocities.

The short form, the limits and the layout rules match the Drum Apparatus web
app (src/lib/phrase/notation.ts and compiler.ts). tests/fixtures/
counting_vectors.json is a copy of the web app's own fixture and pins the two
layouts together.

    python -m drumgen.counting "3+3+5+5" --bars 4
    python -m drumgen.counting --file riff.phrase.json
"""

import argparse
import json
import sys
from math import gcd

from .groovekit import CELL_REST, LANE_ROLE, VALID_CELLS

MAX_BLOCK_LENGTH = 32
MAX_PHRASE_STEPS = 256
MIN_REPEAT = 2
MAX_REPEAT = 16
REST_SPLIT = 16      # a silent gap longer than MAX_BLOCK_LENGTH splits into these

PHRASE_FILE_FORMAT = "drum-apparatus-phrase"
PHRASE_FILE_VERSION = 1


class CountingError(ValueError):
    """A bad short form, part or phrase file. `index` is the character
    position in the short form, or None when the problem is elsewhere."""

    def __init__(self, message, index=None):
        if index is not None:
            message = f"{message} (at character {index})"
        super().__init__(message)
        self.index = index


# ---- short form -------------------------------------------------------------

def _label(index):
    """0 -> 'A', 25 -> 'Z', 26 -> 'AA', 27 -> 'AB', ..."""
    label = ""
    n = index
    while True:
        label = chr(65 + n % 26) + label
        n = n // 26 - 1
        if n < 0:
            return label


def _parse_lengths(text):
    pos = 0

    def skip():
        nonlocal pos
        while pos < len(text) and text[pos] == " ":
            pos += 1

    def read_int(lo, hi, what):
        nonlocal pos
        skip()
        start = pos
        while pos < len(text) and "0" <= text[pos] <= "9":
            pos += 1
        if pos == start:
            raise CountingError(f"Expected {what}", start)
        value = int(text[start:pos])
        if not lo <= value <= hi:
            raise CountingError(
                f"{what[0].upper()}{what[1:]} must be {lo} to {hi}", start)
        return value

    def read_group():
        nonlocal pos
        skip()
        if text[pos:pos + 1] != "(":
            return [read_int(1, MAX_BLOCK_LENGTH, "a block length")]
        pos += 1
        inner = read_phrase()
        skip()
        if text[pos:pos + 1] != ")":
            raise CountingError("Missing closing bracket", pos)
        pos += 1
        skip()
        if text[pos:pos + 1] not in ("x", "X") or pos >= len(text):
            return inner
        pos += 1
        return inner * read_int(MIN_REPEAT, MAX_REPEAT, "a repeat count")

    def read_phrase():
        nonlocal pos
        out = read_group()
        skip()
        while text[pos:pos + 1] == "+":
            pos += 1
            out += read_group()
            skip()
        return out

    lengths = read_phrase()
    if pos < len(text):
        raise CountingError(f'Unexpected "{text[pos]}"', pos)
    total = sum(lengths)
    if total > MAX_PHRASE_STEPS:
        raise CountingError(
            f"Phrase is {total} steps, the limit is {MAX_PHRASE_STEPS}", 0)
    return lengths


def parse_short_form(text):
    """'3+3+5+5' -> [('A', 3), ('A', 3), ('B', 5), ('B', 5)].

    Blocks of the same length share a label, given in order of first
    appearance. Repeats are expanded: '(3+3+2)x2' comes back as six blocks.
    """
    labels = {}
    out = []
    for length in _parse_lengths(text):
        if length not in labels:
            labels[length] = _label(len(labels))
        out.append((labels[length], length))
    return out


# ---- layout -----------------------------------------------------------------

def _reset_steps(reset, bars, steps_per_bar):
    if reset == "loop":
        return bars * steps_per_bar
    if isinstance(reset, bool) or not isinstance(reset, int) or reset < 1:
        raise CountingError(f"reset must be 'loop' or a bar count, got {reset!r}")
    return reset * steps_per_bar


def layout(blocks, bars, steps_per_bar=16, reset="loop"):
    """Lay blocks end to end across the bars, starting over at every reset
    boundary and looping the sequence when it runs out. A block that would
    cross a boundary is cut there. Returns [(start, played, sequence_index)].
    """
    if bars < 1 or steps_per_bar < 1:
        raise CountingError("bars and steps_per_bar must be at least 1")
    span = bars * steps_per_bar
    every = _reset_steps(reset, bars, steps_per_bar)
    slots = []
    pos = n = 0
    while blocks and pos < span:
        if pos % every == 0:
            n = 0
        index = n % len(blocks)
        boundary = min(span, (pos // every + 1) * every)
        played = min(blocks[index][1], boundary - pos)
        slots.append((pos, played, index))
        pos += played
        n += 1
    return slots


def _check_part(lane, cells, label, length):
    if lane not in LANE_ROLE:
        raise CountingError(
            f"unknown lane '{lane}' in part {label} "
            f"(lanes: {', '.join(sorted(LANE_ROLE))})")
    bad = [c for c in cells if c not in VALID_CELLS]
    if bad:
        raise CountingError(f"bad cell '{bad[0]}' in part {label}.{lane}")
    if len(cells) > length:
        raise CountingError(
            f"part {label}.{lane} has {len(cells)} cells but block {label} "
            f"is {length} long")


def expand(text, bars, steps_per_bar=16, reset="loop", parts=None):
    """Short form -> {lane: cells}, each `bars * steps_per_bar` cells long.

    With no parts the only lane is `kick`, hitting the first step of every
    block. `parts` gives a block its own cells per lane:
        {'A': {'kick': 'x.x'}, 'B': {'kick': 'x..x.', 'china': 'X....'}}
    A part shorter than its block is padded with rests. A block with no kick
    part keeps the default kick. No other lane is ever invented.
    """
    blocks = parse_short_form(text)
    parts = parts or {}
    lengths = dict(blocks)
    for label, lanes in parts.items():
        if label not in lengths:
            raise CountingError(
                f"part names block {label}, but the phrase has "
                f"{', '.join(sorted(lengths))}")
        for lane, cells in lanes.items():
            _check_part(lane, cells, label, lengths[label])

    span = bars * steps_per_bar
    names = ["kick"] + sorted({l for lanes in parts.values() for l in lanes} - {"kick"})
    out = {lane: [CELL_REST] * span for lane in names}
    for start, played, index in layout(blocks, bars, steps_per_bar, reset):
        label, length = blocks[index]
        mine = parts.get(label, {})
        for lane in names:
            cells = mine.get(lane)
            if cells is None:
                cells = "x" if lane == "kick" else ""
            cells = cells.ljust(length, CELL_REST)
            out[lane][start:start + played] = cells[:played]
    return {lane: "".join(cells) for lane, cells in out.items()}


def readout(phrase_steps, steps_per_bar):
    """The same line the web app shows under the phrase box."""
    realign = phrase_steps // gcd(phrase_steps, steps_per_bar)
    if realign == 1:
        return f"{phrase_steps} / {steps_per_bar} steps"
    return (f"{phrase_steps} steps against {steps_per_bar}, "
            f"lines up again after {realign} bars")


# ---- detect a counting from a grid -------------------------------------------

def _split_rest(length, split=False):
    out = []
    split = split or length > MAX_BLOCK_LENGTH
    while split and length > REST_SPLIT:
        out.append(REST_SPLIT)
        length -= REST_SPLIT
    if length:
        out.append(length)
    return out


def _count(cells):
    """One string of cells -> (block lengths, indexes of blocks with no hit)."""
    hits = [i for i, c in enumerate(cells) if c != CELL_REST]
    lengths, rests = [], []

    def rest(length, split=False):
        for piece in _split_rest(length, split):
            rests.append(len(lengths))
            lengths.append(piece)

    if not hits:
        rest(len(cells))
        return lengths, rests
    rest(hits[0])
    for here, nxt in zip(hits, hits[1:] + [len(cells)]):
        gap = nxt - here
        if gap > MAX_BLOCK_LENGTH:
            lengths.append(REST_SPLIT)
            rest(gap - REST_SPLIT, split=True)
        else:
            lengths.append(gap)
    return lengths, rests


def detect_counting(cells, steps_per_bar=16):
    """Read the counting off a lane: the gaps between hits become block
    lengths, and the last block runs to the end. Hits at 0, 3, 6 and 11 in a
    16-step bar give '3+3+5+5'.

    Returns {'short_form', 'reset', 'rest_blocks'}. When every bar counts the
    same, that one-bar form with reset 1; otherwise the whole window with
    reset 'loop'. `rest_blocks` are the indexes of blocks that carry no hit (a
    silent lead-in, or the tail of a long gap).
    """
    cells = "".join(c for c in cells if not c.isspace())
    if not cells or len(cells) % steps_per_bar:
        raise CountingError(
            f"{len(cells)} cells is not a whole number of {steps_per_bar}-step bars")
    bars = [_count(cells[i:i + steps_per_bar])
            for i in range(0, len(cells), steps_per_bar)]
    if all(b == bars[0] for b in bars):
        lengths, rests = bars[0]
        reset = 1
    else:
        lengths, rests = _count(cells)
        reset = "loop"
    return {"short_form": "+".join(str(n) for n in lengths),
            "reset": reset, "rest_blocks": rests}


def describe(found):
    """One line for a detect_counting result."""
    text = found["short_form"]
    text += ", every bar" if found["reset"] == 1 else ", across the whole window"
    if found["rest_blocks"]:
        which = ", ".join(str(i + 1) for i in found["rest_blocks"])
        text += f" (block {which} is silent)"
    return text


# ---- phrase files from the web app -------------------------------------------

# Every web-app kit piece and the DSL lane it lands on.
PIECE_LANE = {
    "KICK_R": "kick", "KICK_L": "kick",
    "SNARE": "snare", "SNARE_RIM": "snare", "SNARE_GHOST": "snare", "SNARE_FLAM": "snare",
    "TOM_1": "tom1", "TOM_2": "tom2", "TOM_3": "tom3", "TOM_4": "tom4",
    "HH_CLOSED_TIP": "hat_c", "HH_CLOSED_EDGE": "hat_c",
    "HH_OPEN_1": "hat_o", "HH_OPEN_2": "hat_o", "HH_OPEN_3": "hat_o",
    "HH_PEDAL": "hat_pedal",
    "RIDE_TIP": "ride", "RIDE_BELL": "ride_bell", "RIDE_CRASH": "ride",
    "CRASH_L": "crash_l", "CRASH_R": "crash_r", "BIG_CRASH": "crash",
    "CHINA_L": "china", "CHINA_R": "china", "STACK": "stack",
    "SPLASH_L": "splash", "SPLASH_R": "splash", "BELL": "bell",
}

_STRENGTH = {"o": 0, "x": 1, "f": 2, "X": 3}


def _hit_cell(hit, lane):
    art = hit.get("articulation")
    if lane == "snare" and (art == "ghost" or hit["piece"] == "SNARE_GHOST"):
        return "o"
    if lane == "snare" and (art == "flam" or hit["piece"] == "SNARE_FLAM"):
        return "f"
    return "x" if art in ("soft", "ghost") else "X"


def from_phrase_file(source, bars=None):
    """A `.phrase.json` exported by the web app -> lanes for the DSL.

    `source` is a path or the parsed dict. The file already holds the compiled
    hits, modifiers applied, so nothing is recomputed here. The web app's
    velocities are dropped: groovekit sets its own. A lane whose hits are all
    the same strength is written as plain `x`, so a part with no accents does
    not come out as a wall of them.

    `bars` repeats (or trims) the file's loop to that many bars.
    Returns {'name', 'short_form', 'steps_per_bar', 'bars', 'reset', 'lanes'}.
    """
    if isinstance(source, dict):
        data = source
    else:
        try:
            with open(source, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise CountingError(f"could not read phrase file: {e}")
    if not isinstance(data, dict) or data.get("format") != PHRASE_FILE_FORMAT:
        raise CountingError(
            "not a Drum Apparatus phrase file (use Export phrase file in the "
            "Phrase Builder)")
    if data.get("version") != PHRASE_FILE_VERSION:
        raise CountingError(
            f"phrase file version {data.get('version')!r} is not supported "
            f"(this reads version {PHRASE_FILE_VERSION})")
    try:
        steps_per_bar = int(data["stepsInBar"])
        file_bars = int(data["bars"])
        hits = data["hits"]
        span = steps_per_bar * file_bars
        if span < 1:
            raise ValueError("empty loop")
        grid = {}
        for hit in hits:
            piece = hit["piece"]
            if piece not in PIECE_LANE:
                raise CountingError(f"unknown kit piece {piece!r} in phrase file")
            lane = PIECE_LANE[piece]
            step = int(hit["step"])
            if not 0 <= step < span:
                continue
            cell = _hit_cell(hit, lane)
            row = grid.setdefault(lane, {})
            if step not in row or _STRENGTH[cell] > _STRENGTH[row[step]]:
                row[step] = cell
    except (KeyError, TypeError, ValueError) as e:
        if isinstance(e, CountingError):
            raise
        raise CountingError(f"phrase file is missing or has a bad field: {e}")

    out_bars = file_bars if bars is None else bars
    if out_bars < 1:
        raise CountingError("bars must be at least 1")
    lanes = {}
    for lane in LANE_ROLE:               # DSL lane order
        row = grid.get(lane)
        if not row:
            continue
        if not {"x", "X"} <= set(row.values()):
            row = {s: ("x" if c == "X" else c) for s, c in row.items()}
        loop = "".join(row.get(s, CELL_REST) for s in range(span))
        total = out_bars * steps_per_bar
        lanes[lane] = (loop * (total // span + 1))[:total]
    return {"name": data.get("name", ""), "short_form": data.get("shortForm", ""),
            "steps_per_bar": steps_per_bar, "bars": out_bars,
            "reset": data.get("reset", "loop"), "lanes": lanes}


# ---- printing ---------------------------------------------------------------

def format_rows(lanes, steps_per_bar=16):
    """Lane rows ready to paste under a `grid N` line in a DSL section.
    Spaces are visual only: the DSL ignores them."""
    width = max(len(lane) for lane in lanes)
    rows = []
    for lane, cells in lanes.items():
        bars = [cells[i:i + steps_per_bar] for i in range(0, len(cells), steps_per_bar)]
        shown = "  ".join(
            " ".join(bar[i:i + 4] for i in range(0, len(bar), 4)) for bar in bars)
        rows.append(f"{lane.ljust(width)} | {shown} |")
    return "\n".join(rows)


def parse_part_args(items):
    """['A.kick=x.x', 'B.china=X....'] -> {'A': {'kick': 'x.x'}, 'B': {...}}"""
    parts = {}
    for item in items or []:
        head, eq, cells = item.partition("=")
        label, dot, lane = head.partition(".")
        if not (eq and dot and label and lane):
            raise CountingError(
                f"bad part {item!r}: write it as BLOCK.lane=cells, like A.kick=x.x")
        parts.setdefault(label.strip().upper(), {})[lane.strip().lower()] = cells.strip()
    return parts


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="counting", description="Turn a counting like 3+3+5+5 into DSL lane rows.")
    ap.add_argument("phrase", nargs="?", help='short form, e.g. "3+3+5+5"')
    ap.add_argument("--file", help="a .phrase.json exported from the web app")
    ap.add_argument("--bars", type=int, help="bars to fill (default 1, or the file's own)")
    ap.add_argument("--steps-per-bar", type=int, default=16,
                    help="16 for 4/4, 12 for 3/4, 14 for 7/8, 20 for 5/4 (default 16)")
    ap.add_argument("--reset", default="loop",
                    help="start the phrase over every N bars, or 'loop' (default)")
    ap.add_argument("--part", action="append", metavar="BLOCK.lane=cells",
                    help="give a block its own cells on a lane; repeatable")
    args = ap.parse_args(argv)
    try:
        if bool(args.phrase) == bool(args.file):
            raise CountingError("give a short form or --file, one of the two")
        if args.file:
            got = from_phrase_file(args.file, bars=args.bars)
            lanes, spb, bars = got["lanes"], got["steps_per_bar"], got["bars"]
            title = got["short_form"] or got["name"]
            if not lanes:
                raise CountingError("the phrase file has no hits")
        else:
            reset = args.reset if args.reset == "loop" else int(args.reset)
            spb, bars = args.steps_per_bar, args.bars or 1
            lanes = expand(args.phrase, bars, spb, reset, parse_part_args(args.part))
            title = args.phrase
            steps = sum(n for _, n in parse_short_form(args.phrase))
            title += "   " + readout(steps, spb)
    except (CountingError, ValueError) as e:
        print(f"[count] ERROR: {e}", file=sys.stderr)
        return 1
    print(f"# {title}   ({bars} bar{'s' if bars != 1 else ''})")
    print(f"grid {spb}")
    print(format_rows(lanes, spb))
    return 0


if __name__ == "__main__":
    sys.exit(main())
