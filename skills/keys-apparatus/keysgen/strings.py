"""String-section writing: five lines from one chord chart.

  vln1  55-96  ch 1     top voice
  vln2  55-88  ch 2
  vla   48-81  ch 3
  vc    36-69  ch 4     the chord's bass note (slash bass included)
  cb    28-55  ch 5     the cello an octave down (sounding pitch)

The three upper voices take the chord's most characteristic tones (3rd, 7th,
extensions, then root and 5th), never cross, keep within an octave of their
neighbour, and each moves as little as it can from its previous note. Repeated
pitches on a line are tied into one long note, and a line that changes pitch
overlaps into the next note (legato_ms) so a legato patch slurs it.

Dynamics are a CC1 curve per section that follows --dynamic and the phrase
shape. A short articulation (spiccato, staccato, pizzicato, marcato, short) or
an explicit grid plays the chords on the grid instead of holding them.
A keyswitch map {"legato": 24, "spiccato": 25} puts the articulation's key on
every channel just ahead of the first note.
"""
from itertools import permutations

from .feel import clamp, dynamic_center, phrase_weight
from .patterns import N, SECTIONS, SHORT_ARTS, default_grid, grid_hits, parse_grid
from .theory import ChartError, note_name
from .voicing import tones_by_priority

CENTERS = {"vln1": 76, "vln2": 69, "vla": 62}
KS_LEAD = 30
KS_TICKS = 20


def _in(pc, lo, hi):
    return [n for n in range(lo, hi + 1) if n % 12 == pc]


def _upper_pcs(chord):
    prio = tones_by_priority(chord)
    pcs = [pc for pc in prio if pc != chord.bass][:3]
    for pc in prio:
        if len(pcs) >= 3:
            break
        if pc not in pcs:
            pcs.append(pc)
    k = 0
    while len(pcs) < 3:
        pcs.append(pcs[k % len(pcs)])
        k += 1
    return pcs


def voice(chord, prev, pull=0.25):
    """(vln1, vln2, vla, vc, cb) pitches for one chord, led from `prev`."""
    rng = {name: (lo, hi) for name, lo, hi, _ in SECTIONS}
    vc_opts = _in(chord.bass, *rng["vc"])
    vc = min(vc_opts, key=lambda n: abs(n - (prev[3] if prev else 48)))
    cb = vc - 12
    while cb > rng["cb"][1]:
        cb -= 12
    if cb < rng["cb"][0]:
        cb = vc
    best, why = None, ""
    for spacing in (12, 19, 99):
        for perm in sorted(set(permutations(_upper_pcs(chord)))):
            for p1 in _in(perm[0], *rng["vln1"]):
                for p2 in _in(perm[1], *rng["vln2"]):
                    if not 0 < p1 - p2 <= spacing:
                        continue
                    for p3 in _in(perm[2], *rng["vla"]):
                        if not 0 < p2 - p3 <= spacing or p3 < vc:
                            continue
                        up = (p1, p2, p3)
                        if prev:
                            cost = sum(abs(a - b) for a, b in zip(up, prev[:3]))
                            cost += pull * abs(p1 - CENTERS["vln1"])
                        else:
                            cost = sum(abs(p - CENTERS[n]) for p, n in zip(up, CENTERS))
                        key = (cost, up)
                        if best is None or key < best:
                            best = key
        if best is not None:
            if spacing > 12:
                why = f"{chord.symbol}: upper strings spaced wider than an octave"
            break
    if best is None:
        raise ChartError(f"{chord.symbol}: no string voicing fits the section ranges")
    return best[1] + (vc, cb), why


def _cc_curve(ctx, chan, start, end):
    t = ctx.taste
    center = dynamic_center(t, ctx.opts.get("dynamic") or "mf")
    shape = ctx.opts.get("phrase") or "arc"
    phrase = ctx.bar_ticks * int(ctx.opts.get("phrase_bars") or 4)
    lo, hi = t["cc_floor"], t["cc_peak"]
    base = lo + (hi - lo) * center / 127.0
    out = []
    for tick in range(start, end, ctx.count):
        v = clamp(base + 2 * phrase_weight(t, shape, tick, phrase), lo, hi)
        out.append({"type": "cc", "tick": tick, "cc": 1, "val": v, "chan": chan})
    return out


def write(ctx):
    art = str(ctx.opts.get("articulation") or "legato").lower()
    ks = ctx.opts.get("keyswitches") or {}
    if ks and art not in ks:
        raise ChartError(f"articulation {art!r} has no keyswitch in {sorted(ks)}")
    short = art in SHORT_ARTS or bool(ctx.opts.get("grid"))
    overlap = 0 if short else ctx.ms(ctx.taste["legato_ms"])
    grid = parse_grid(ctx.opts.get("grid") or default_grid(ctx.meter, "block"),
                      ctx.meter, ctx.ppq) if short else None
    lines = {name: [] for name, *_ in SECTIONS}
    prev = None
    for s in ctx.spans:
        if s.chord is None:
            for ln in lines.values():
                ln.append(None)                         # a rest breaks every line
            continue
        pitches, why = voice(s.chord, prev)
        if why:
            ctx.report.append({"bar": s.bar + 1, "chord": s.chord.symbol, "why": why})
        prev = pitches
        if short:
            hits = []
            for b0 in range(s.tick // ctx.bar_ticks, (s.tick + s.dur - 1) // ctx.bar_ticks + 1):
                bar = grid[b0 % len(grid)]
                for at, ln, acc in grid_hits(bar, ctx.bar_ticks):
                    t = b0 * ctx.bar_ticks + at
                    if s.tick <= t < s.tick + s.dur:
                        hits.append((t, min(max(1, ln // 2), s.tick + s.dur - t), acc))
        else:
            hits = [(s.tick, s.dur, False)]
        for t, d, acc in hits:
            gid = ctx.gid()
            for (name, _lo, _hi, chan), p in zip(SECTIONS, pitches):
                lines[name].append(N(t, d, p, "R", chan, acc, gid, name))
    notes, fixed = [], []
    for name, _lo, _hi, chan in SECTIONS:
        line = _tie(lines[name], overlap) if not short else [n for n in lines[name] if n]
        notes += line
        if not line:
            continue
        first = min(n.tick for n in line)
        if ks:
            fixed.append({"type": "note", "tick": max(0, first - KS_LEAD),
                          "pitch": int(ks[art]), "vel": 100, "dur": KS_TICKS, "chan": chan})
        fixed += _cc_curve(ctx, chan, max(0, first - KS_LEAD // 2),
                           max(n.tick + n.dur for n in line))
    return notes, fixed


def _tie(line, overlap):
    """Merge repeated pitches into one held note; overlap pitch changes."""
    out = []
    for n in line:
        if n is None:
            out.append(None)
            continue
        last = out[-1] if out else None
        if last is not None and last.pitch == n.pitch and last.tick + last.dur == n.tick:
            last.dur += n.dur
            continue
        if last is not None and last.tick + last.dur == n.tick:
            last.dur += overlap
        out.append(n)
    return [n for n in out if n is not None]


def section_ranges():
    return {name: f"{note_name(lo)}-{note_name(hi)} ({lo}-{hi})" for name, lo, hi, _ in SECTIONS}
