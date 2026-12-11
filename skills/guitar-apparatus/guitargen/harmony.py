"""Keys, chord symbols, chord charts and guitar voicings for the riff engine.

Chord names are SOUNDING pitches. A map's pitch_offset turns them into the MIDI
notes the library needs, so "Am" on Argent (offset -3) sends C, E, A a minor
third up and still sounds A minor.

    chart = parse_chart("Am | F | C G", bars=4)      # loops to fill 4 bars
    chord_at(chart, step)                            # the chord sounding there
    voice(chord, gm, prev)                           # MIDI notes for a guitar map
"""
from functools import lru_cache
from itertools import product
import re

from composer import artic

# quality -> semitones above the root (14 = the 9th)
QUALITIES = {
    "":     (0, 4, 7),
    "m":    (0, 3, 7),
    "5":    (0, 7),
    "7":    (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "m7":   (0, 3, 7, 10),
    "dim":  (0, 3, 6),
    "aug":  (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "add9": (0, 4, 7, 14),
    "6":    (0, 4, 7, 9),
    "m6":   (0, 3, 7, 9),
    "9":    (0, 4, 7, 10, 14),
}
_CHORD = re.compile(r"^([A-G][#b]?)(maj7|m7|m6|sus2|sus4|add9|dim|aug|m|5|7|6|9)?"
                    r"(?:/([A-G][#b]?))?$")

# A riff token's interval (written in the key of E: m=b2, n=b3, f=5th, ...)
# -> the scale degree it stands for when the riff has a key. 0, the octave and
# the tritone tokens (v, b) stay as written: the tritone is colour, not scale.
TOKEN_DEGREE = {1: 1, 2: 1, 3: 2, 5: 3, 7: 4, 8: 5, 10: 6}
STRUM_MS = 6.0     # gap between strings of a strummed chord, low to high


def parse_chord(symbol):
    """"F#m7/C#" -> dict(symbol, root_pc, bass_pc, quality, intervals)."""
    m = _CHORD.match(symbol.strip())
    if not m:
        raise ValueError(f"bad chord {symbol!r} (root A-G with # or b, then one of "
                         f"{', '.join(q or 'major' for q in QUALITIES)}, optional /bass)")
    root = artic.note_pc(m.group(1))
    quality = m.group(2) or ""
    return dict(symbol=symbol.strip(), root_pc=root, quality=quality,
                bass_pc=artic.note_pc(m.group(3)) if m.group(3) else root,
                intervals=QUALITIES[quality])


def parse_chart(text, bars, steps_per_bar=16):
    """A per-bar chart -> [dict(step, chord...)] covering `bars` bars.

    Bars are separated by "|". Chords inside a bar split it evenly
    ("C G" = two beats each in 4/4). "." holds the previous chord for its
    share of the bar; "%" repeats the whole previous bar. A chart shorter than
    the riff loops; a longer one is an error.
    """
    cells = [c.strip() for c in text.replace("\n", "|").split("|")]
    while cells and not cells[-1]:
        cells.pop()
    while cells and not cells[0]:
        cells.pop(0)
    if not cells:
        raise ValueError("empty chord chart")
    if len(cells) > bars:
        raise ValueError(f"chord chart has {len(cells)} bars but the riff has {bars}")
    parsed, prev = [], None
    for i, cell in enumerate(cells):
        toks = cell.split()
        if not toks:
            raise ValueError(f"chart bar {i + 1} is empty (use % to repeat a bar)")
        if toks == ["%"]:
            if not parsed:
                raise ValueError("% repeats the previous bar, but chart bar 1 has none")
            parsed.append(parsed[-1])
            continue
        bar = []
        for k, tok in enumerate(toks):
            at = k * steps_per_bar // len(toks)
            if tok == ".":
                if prev is None:
                    raise ValueError("'.' holds the previous chord, but there is none yet")
                continue
            prev = parse_chord(tok)
            bar.append((at, prev))
        parsed.append(bar)
    out = []
    for b in range(bars):
        for at, chord in parsed[b % len(parsed)]:
            out.append(dict(chord, step=b * steps_per_bar + at))
    return out


def chord_at(chart, step):
    """The chord sounding at `step` (the last change at or before it)."""
    cur = None
    for c in chart or ():
        if c["step"] > step:
            break
        cur = c
    if cur is None and chart:
        cur = chart[0]     # a bar that only holds "." from a looped chart start
    return cur


def degree_interval(interval, scale):
    """A riff token's interval reinterpreted as a degree of `scale`."""
    if interval in TOKEN_DEGREE:
        return scale[TOKEN_DEGREE[interval]]
    return interval


def fold(pc, low):
    """Lowest MIDI note at/above `low` with pitch class `pc`."""
    return low + (pc - low) % 12


def _sent(pc, offset):
    return (pc - offset) % 12


@lru_cache(maxsize=512)
def _fretboard(strings, frets, chord_pcs, required, bass, lo, hi, min_notes):
    """Every playable shape: contiguous strings, one note each, the bass on the
    lowest string, every required tone present, a four-fret hand span."""
    out = set()
    n = len(strings)
    for f0 in range(0, 13):
        window = [0] + list(range(max(1, f0), f0 + 4))
        for size in range(min_notes, min(6, n) + 1):
            for i in range(0, n - size + 1):
                opts = []
                for s in range(i, i + size):
                    allowed = {bass} if s == i else chord_pcs
                    o = sorted({strings[s] + f for f in window
                                if f <= frets and lo <= strings[s] + f <= hi
                                and (strings[s] + f) % 12 in allowed})
                    if not o:
                        break
                    opts.append(o)
                else:
                    for combo in product(*opts):
                        if len(set(combo)) != len(combo) or min(combo) != combo[0]:
                            continue
                        if not required <= {p % 12 for p in combo}:
                            continue
                        fretted = [c - strings[i + k] for k, c in enumerate(combo)
                                   if c != strings[i + k]]
                        if fretted and max(fretted) - min(fretted) > 3:
                            continue
                        out.add(tuple(sorted(combo)))
    return tuple(sorted(out))


def _close(chord_pcs, bass, lo, hi, anchor):
    """No string layout known: bass near `anchor`, chord tones stacked above."""
    b = fold(bass, max(lo, anchor - 6))
    if b > hi:
        b = fold(bass, lo)
    notes = [b]
    for pc in chord_pcs:
        if pc == bass:
            continue
        p = fold(pc, notes[-1] + 1)
        if p <= hi:
            notes.append(p)
    return notes


def voice(chord, gm, prev=None):
    """MIDI notes (low to high) that play `chord` on guitar map `gm`.

    With the map's "strings": a real fretboard shape inside the map's range,
    closest to `prev` (the previous voicing), else the fullest shape near the
    middle of the neck. Without strings: a close voicing in range.
    """
    off = int(gm.get("pitch_offset", 0))
    root = chord["root_pc"]
    tones = [(root + i) % 12 for i in chord["intervals"]]
    chord_pcs = frozenset(_sent(pc, off) for pc in tones)
    bass = _sent(chord["bass_pc"], off)
    required = set(_sent(pc, off) for pc in tones)
    if len(chord["intervals"]) >= 4 and 7 in chord["intervals"]:
        required.discard(_sent((root + 7) % 12, off))    # the 5th may go
    lo = int(gm.get("floor", 0))
    hi = int(gm.get("top", 127))
    strings = tuple(gm.get("strings") or ())
    shapes = ()
    if strings:
        min_notes = 2 if chord["quality"] == "5" else min(3, len(required) + 1)
        shapes = _fretboard(strings, int(gm.get("frets", 22)), chord_pcs,
                            frozenset(required), bass, lo, hi,
                            max(min_notes, len(required)))
    if not shapes:
        anchor = prev[0] if prev else int(gm.get("low_string", lo)) + 12
        return _close(sorted(chord_pcs, key=lambda pc: (pc - bass) % 12), bass, lo, hi,
                      anchor)
    if prev and tuple(prev) in shapes:
        return list(prev)                    # same chord again: same shape
    if prev:
        target = sum(prev) / len(prev)

        def score(v):
            return (abs(sum(v) / len(v) - target) + 0.5 * abs(v[0] - prev[0])
                    - 0.6 * len(v), v)
    else:
        target = sum(strings) / len(strings) + 5

        def score(v):
            return (abs(sum(v) / len(v) - target) - 0.6 * len(v), v)
    return list(min(shapes, key=score))
