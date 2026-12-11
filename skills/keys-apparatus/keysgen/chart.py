"""Chord charts: text in, a timeline of chord spans out.

    C | Am | F G | C/E:3 G7:1 | %

* `|` separates bars, and so does a line break: a chart can be written one
  line per phrase. A leading or trailing `|` on a line is ignored.
* Several chords in a bar share it evenly. `chord:N` gives a chord N counts,
  where a count is the meter's bottom note (a quarter in 4/4, an eighth in 6/8
  and 7/8). Chords without a length split what the explicit ones left over.
* `%` repeats the previous bar. `NC` (or `N.C.`) is a rest.
* With a key, Roman numerals work too: `I | vi | IV | V7`, `i bVII bVI V`,
  `ii7 V7 Imaj7`, `V7/V`.

A chart shorter than the requested bar count loops; a longer one is cut.
"""
from dataclasses import dataclass
from fractions import Fraction

from .theory import ChartError, Chord, parse_chord

REST = {"NC", "N.C.", "N.C", "-"}


@dataclass(frozen=True)
class Span:
    chord: Chord         # None for a rest
    tick: int
    dur: int
    bar: int             # 0-based bar index


def _bar_tokens(text):
    bars = []
    for line in text.splitlines():
        cells = [b.split() for b in line.split("|")]
        while cells and not cells[0]:
            cells.pop(0)
        while cells and not cells[-1]:
            cells.pop()
        for c in cells:
            if not c:
                raise ChartError(f"bar {len(bars) + 1} is empty (write NC for a bar of rest)")
            bars.append(c)
    if not bars:
        raise ChartError("the chord chart is empty")
    return bars


def _split_bar(tokens, meter, bar_no):
    """[(token, length in counts as a Fraction)] for one bar."""
    named, free = [], 0
    for tok in tokens:
        name, sep, length = tok.rpartition(":") if ":" in tok else (tok, "", "")
        if sep:
            try:
                n = Fraction(length)
            except (ValueError, ZeroDivisionError):
                raise ChartError(f"bar {bar_no}: {tok!r} has a bad length "
                                 f"(write {name}:2 for two counts)") from None
            if n <= 0:
                raise ChartError(f"bar {bar_no}: {tok!r} needs a positive length")
            named.append((name, n))
        else:
            named.append((tok, None))
            free += 1
    fixed = sum(n for _, n in named if n is not None)
    left = meter.num - fixed
    if left < 0 or (free == 0 and left != 0):
        raise ChartError(f"bar {bar_no}: chord lengths add up to {fixed} counts, "
                         f"a {meter} bar has {meter.num}")
    if free and left == 0:
        raise ChartError(f"bar {bar_no}: no counts left for the chords without a length")
    each = Fraction(left, free) if free else 0
    return [(name, n if n is not None else each) for name, n in named]


def parse_chart(text, meter, *, tonic=None, mode="major", bars=None, ppq=480):
    """Chart text -> (spans, bar count). Rests are spans with chord None."""
    raw = _bar_tokens(text)
    count = meter.count_ticks(ppq)
    bar_ticks = meter.bar_ticks(ppq)
    parsed, prev = [], None
    for i, tokens in enumerate(raw):
        if tokens == ["%"]:
            if prev is None:
                raise ChartError("bar 1 can't be % (nothing to repeat)")
            parsed.append(prev)
            continue
        cells = []
        for name, length in _split_bar(tokens, meter, i + 1):
            chord = None if name.upper() in REST else _chord(name, tonic, mode, i + 1)
            cells.append((chord, length))
        parsed.append(cells)
        prev = cells
    total = len(parsed) if bars is None else int(bars)
    if total < 1:
        raise ChartError("bars must be at least 1")
    spans = []
    for b in range(total):
        at = Fraction(0)
        for chord, length in parsed[b % len(parsed)]:
            start = b * bar_ticks + int(at * count)
            at += length
            end = b * bar_ticks + int(at * count)
            if end <= start:
                raise ChartError(f"bar {b % len(parsed) + 1}: a chord is shorter than one tick")
            spans.append(Span(chord, start, end - start, b))
    return spans, total


def _chord(name, tonic, mode, bar_no):
    try:
        return parse_chord(name, tonic, mode)
    except ChartError as exc:
        raise ChartError(f"bar {bar_no}: {exc}") from None

