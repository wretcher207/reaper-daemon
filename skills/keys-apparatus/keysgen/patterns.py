"""Patterns: how a voiced progression is played, on the grid, before humanize.

Each pattern is a function `(ctx) -> (notes, fixed)` registered in PATTERNS by
name. Notes are `N` records in exact grid time; `fixed` are finished SMF event
dicts (CC ramps, keyswitches) that humanize leaves alone. perform.py adds swing,
velocities, timing, hand lean and rolls afterwards, so every pattern gets the
same feel for free. All patterns are meter-aware: a bar is N*4/D quarter
notes, and "beat groups" (meter.groups) are the beats a player feels
(dotted quarters in 6/8 and 12/8, 2+2+3 in 7/8, 3+2 in 5/4).
"""
import random
from dataclasses import dataclass, field

from .feel import ms_to_ticks
from .theory import ChartError


@dataclass
class N:
    tick: int
    dur: int
    pitch: int
    hand: str = "R"          # "L": left hand / bass, lands a touch late
    chan: int = 0
    accent: bool = False
    group: int = 0           # notes struck together (a chord) share this id
    line: str = ""           # strings section name


@dataclass
class Ctx:
    spans: list              # chart.Span
    voiced: list             # voicing.Voiced per span (None for rests)
    meter: object
    ppq: int
    tempo: float
    bars: int
    opts: dict
    taste: dict
    seed: int = 0
    lo: int = 0
    hi: int = 127
    report: list = field(default_factory=list)      # chords that had to be revoiced
    _gid: list = field(default_factory=lambda: [0])

    @property
    def bar_ticks(self):
        return self.meter.bar_ticks(self.ppq)

    @property
    def count(self):
        return self.meter.count_ticks(self.ppq)

    def gid(self):
        self._gid[0] += 1
        return self._gid[0]

    def ms(self, ms):
        return int(round(ms_to_ticks(ms, self.tempo, self.ppq)))

    def span_at(self, tick):
        for i, s in enumerate(self.spans):
            if s.tick <= tick < s.tick + s.dur:
                return i, s
        return None, None


def _chord_notes(ctx, i, tick, dur, accent=False, left=True, right=True):
    v = ctx.voiced[i]
    gid = ctx.gid()
    out = [N(tick, dur, p, "L", accent=accent, group=gid) for p in (v.left if left else ())]
    out += [N(tick, dur, p, "R", accent=accent, group=gid) for p in (v.right if right else ())]
    return out


# ---- grids ---------------------------------------------------------------

def default_grid(meter, kind):
    """block: a hit on every beat group. stabs: the offbeats."""
    starts = set()
    at = 0
    for g in meter.groups:
        starts.add(at)
        at += g
    if kind == "block":
        return "".join("x" if c in starts else "." for c in range(meter.num))
    if meter.den == 8:
        return "".join("." if c in starts else "x" for c in range(meter.num))
    return ".x" * meter.num


def parse_grid(grid, meter, ppq):
    """'x..x..x.' (one bar) or several bars split by spaces or |. X accent,
    x hit, - hold the previous hit, . rest. Returns a list of bar strings."""
    bars = grid.replace("|", " ").split()
    if not bars:
        raise ChartError("the grid is empty")
    bt = meter.bar_ticks(ppq)
    for g in bars:
        bad = set(g) - set("Xx.-")
        if bad:
            raise ChartError(f"grid {g!r}: use X (accent), x (hit), - (hold), . (rest)")
        if bt % len(g):
            raise ChartError(f"grid {g!r}: {len(g)} steps don't divide a {meter} bar "
                             f"evenly (try {meter.num} or {meter.num * 2} steps)")
    return bars


def grid_hits(bar_grid, bar_ticks):
    """[(tick in bar, length in ticks, accent)] for one bar string."""
    step = bar_ticks // len(bar_grid)
    out = []
    for i, c in enumerate(bar_grid):
        if c not in "Xx":
            continue
        n = 1
        while i + n < len(bar_grid) and bar_grid[i + n] == "-":
            n += 1
        out.append((i * step, n * step, c == "X"))
    return out


def _gridded(ctx, kind, length):
    """Shared by block, stabs and short strings: one chord per grid hit.
    `length(step_len) -> ticks`. Returns notes."""
    bars = parse_grid(ctx.opts.get("grid") or default_grid(ctx.meter, kind), ctx.meter, ctx.ppq)
    out = []
    for b in range(ctx.bars):
        for at, ln, acc in grid_hits(bars[b % len(bars)], ctx.bar_ticks):
            tick = b * ctx.bar_ticks + at
            i, s = ctx.span_at(tick)
            if s is None or ctx.voiced[i] is None:
                continue
            dur = max(1, min(length(ln), s.tick + s.dur - tick))
            out += _chord_notes(ctx, i, tick, dur, acc)
    return out


# ---- patterns ------------------------------------------------------------

def pad(ctx, tie=None):
    """Held chords. Common tones are held through the change (opts tie, on by
    default); `legato` lets the outgoing notes overlap the next chord;
    `swell` cc1|cc11 rides a ramp across each chord."""
    tie = ctx.opts.get("tie", True) if tie is None else tie
    overlap = ctx.ms(ctx.taste["legato_ms"]) if ctx.opts.get("legato") else 0
    out, ringing = [], {}
    for i, s in enumerate(ctx.spans):
        v = ctx.voiced[i]
        if v is None:
            ringing = {}
            continue
        now = {}
        gid = ctx.gid()
        for hand, pitches in (("L", v.left), ("R", v.right)):
            for p in pitches:
                held = ringing.get(p)
                if tie and held is not None and held.tick + held.dur == s.tick:
                    held.dur += s.dur
                    now[p] = held
                else:
                    n = N(s.tick, s.dur, p, hand, group=gid)
                    out.append(n)
                    now[p] = n
        if overlap:
            for p, n in ringing.items():
                if p not in now and n.tick + n.dur == s.tick:
                    n.dur += overlap
        ringing = now
    return out, _swell(ctx)


def _swell(ctx):
    kind = ctx.opts.get("swell")
    if not kind:
        return []
    cc = {"cc1": 1, "cc11": 11}.get(str(kind).lower())
    if cc is None:
        raise ChartError(f"swell {kind!r}: use cc1 or cc11")
    lo, hi = ctx.taste["cc_floor"], ctx.taste["cc_peak"]
    step = max(1, ctx.ppq // 4)
    out = []
    for i, s in enumerate(ctx.spans):
        if ctx.voiced[i] is None:
            continue
        for t in range(0, s.dur, step):
            x = t / s.dur
            level = x / 0.6 if x < 0.6 else 1.0 - (x - 0.6) / 0.4 * 0.5
            out.append({"type": "cc", "tick": s.tick + t, "cc": cc,
                        "val": int(round(lo + (hi - lo) * level))})
    return out


def organ(ctx):
    """Held chords with common tones tied, at one velocity (an organ has no
    touch). `swell` cc11 is the expression pedal."""
    return pad(ctx, tie=True)


def block(ctx):
    """Comping on a step grid (opts grid, default a hit per beat group)."""
    gate = float(ctx.taste["gate"])
    return _gridded(ctx, "block", lambda ln: int(ln * gate)), []


def stabs(ctx):
    """Short chords on a step grid (default: the offbeats). Funk, house."""
    stab = ctx.ms(ctx.taste["stab_ms"])
    return _gridded(ctx, "stabs", lambda ln: min(stab, int(ln * 0.6))), []


ARP_RATES = {"4": 1.0, "8": 0.5, "16": 0.25, "32": 0.125,
             "4t": 2 / 3, "8t": 1 / 3, "16t": 1 / 6}
ARP_ORDERS = ("up", "down", "updown", "downup", "random")


def _arp_sequence(tones, order, rng):
    if order == "up":
        return tones
    if order == "down":
        return tones[::-1]
    if order == "updown":
        return tones + tones[-2:0:-1]
    if order == "downup":
        r = tones[::-1]
        return r + r[-2:0:-1]
    if order == "random":
        return None
    try:
        idx = [int(x) for x in str(order).replace(",", " ").split()]
    except ValueError:
        raise ChartError(f"arp order {order!r}: use {', '.join(ARP_ORDERS)} "
                         "or chord-tone indices like '0 2 1 3'") from None
    if not idx:
        raise ChartError("arp order is empty")
    return [tones[k % len(tones)] + 12 * (k // len(tones)) for k in idx]


def arp(ctx):
    """One chord tone per step. opts: rate 4|8|16|32|8t|16t, order
    up|down|updown|downup|random|'0 2 1 3', octaves (1-4), legato."""
    rate = str(ctx.opts.get("rate") or "8")
    if rate not in ARP_RATES:
        raise ChartError(f"arp rate {rate!r}: use {', '.join(ARP_RATES)}")
    step = int(round(ctx.ppq * ARP_RATES[rate]))
    order = ctx.opts.get("order") or "up"
    octaves = int(ctx.opts.get("octaves") or 1)
    if not 1 <= octaves <= 4:
        raise ChartError("arp octaves must be 1-4")
    gate = float(ctx.taste["gate"])
    overlap = ctx.ms(ctx.taste["legato_ms"]) if ctx.opts.get("legato") else 0
    rng = random.Random(ctx.seed ^ 0xA2B)
    out = []
    for i, s in enumerate(ctx.spans):
        v = ctx.voiced[i]
        if v is None:
            continue
        base = list(v.notes)
        tones = sorted({p + 12 * o for o in range(octaves) for p in base if p + 12 * o <= ctx.hi})
        seq = _arp_sequence(tones, order, rng)
        k, last = 0, None
        t = s.tick
        while t < s.tick + s.dur:
            if seq is None:
                choice = [p for p in tones if p != last] or tones
                p = rng.choice(choice)
            else:
                p = seq[k % len(seq)]
            while p > ctx.hi:
                p -= 12
            dur = min(step + overlap if overlap else int(step * gate), s.tick + s.dur - t + overlap)
            out.append(N(t, max(1, dur), p, "L" if p in v.left else "R", group=ctx.gid()))
            last, k, t = p, k + 1, t + step
    return out, []


FIGURES = ("alberti", "rolling", "waltz")


def broken(ctx):
    """Broken chords. opts figure alberti (low-high-mid-high) | rolling
    (up and back) | waltz (bass, then chord on the other beat groups);
    rate as for arp (default 8). With a two-hand voicing (spread, --bass)
    the left hand holds while the right hand plays the figure."""
    figure = ctx.opts.get("figure") or "alberti"
    if figure not in FIGURES:
        raise ChartError(f"figure {figure!r}: use {', '.join(FIGURES)}")
    rate = str(ctx.opts.get("rate") or "8")
    if rate not in ARP_RATES:
        raise ChartError(f"rate {rate!r}: use {', '.join(ARP_RATES)}")
    step = int(round(ctx.ppq * ARP_RATES[rate]))
    gate = float(ctx.taste["gate"])
    out = []
    for i, s in enumerate(ctx.spans):
        v = ctx.voiced[i]
        if v is None:
            continue
        end = s.tick + s.dur
        if figure == "waltz":
            out += _waltz(ctx, i, s, v)
            continue
        if v.left:
            out += _chord_notes(ctx, i, s.tick, s.dur, right=False)
            tones = list(v.right)
        else:
            tones = list(v.notes)
        lo, hi, mid = tones[0], tones[-1], tones[len(tones) // 2]
        seq = [lo, hi, mid, hi] if figure == "alberti" else tones + tones[-2:0:-1]
        k, t = 0, s.tick
        while t < end:
            p = seq[k % len(seq)]
            out.append(N(t, max(1, min(int(step * gate), end - t)), p,
                         "R" if v.left else ("L" if p == lo else "R"), group=ctx.gid()))
            k, t = k + 1, t + step
    return out, []


def _waltz(ctx, i, s, v):
    out = []
    bass = v.left or v.right[:1]
    upper = v.right if v.left else v.right[1:] or v.right
    bar_ticks = ctx.bar_ticks
    starts = ctx.meter.group_starts(ctx.ppq)
    bar0 = s.tick // bar_ticks * bar_ticks
    gate = float(ctx.taste["gate"])
    for b in range(bar0, s.tick + s.dur, bar_ticks):
        for gi, g in enumerate(starts):
            t = b + g
            if not s.tick <= t < s.tick + s.dur:
                continue
            nxt = b + (starts[gi + 1] if gi + 1 < len(starts) else bar_ticks)
            dur = max(1, int(min(nxt, s.tick + s.dur) - t) * (1 if gi == 0 else gate))
            pitches = bass if gi == 0 else upper
            gid = ctx.gid()
            for p in pitches:
                out.append(N(t, int(dur), p, "L" if gi == 0 else "R", group=gid))
    if not out:          # a chord that starts off a beat group: just strike it
        out = _chord_notes(ctx, i, s.tick, s.dur)
    return out


def ballad(ctx):
    """Ballad piano: the left hand holds the bass (re-struck at mid-bar when a
    chord lasts the whole bar), the right hand strikes the chord on every beat
    group, softer after the first. Pedal on by default."""
    out = []
    starts = ctx.meter.group_starts(ctx.ppq)
    mid = starts[len(starts) // 2] if len(starts) > 1 else None
    gate = float(ctx.taste["gate"])
    for i, s in enumerate(ctx.spans):
        v = ctx.voiced[i]
        if v is None:
            continue
        left = v.left or tuple(p - 12 for p in v.right[:1] if p - 12 >= ctx.lo) or v.right[:1]
        right = v.right if v.left else (v.right[1:] or v.right)
        end = s.tick + s.dur
        lh_hits = [s.tick]
        bar0 = s.tick // ctx.bar_ticks * ctx.bar_ticks
        if mid is not None and s.tick == bar0 and s.dur >= ctx.bar_ticks:
            lh_hits.append(s.tick + mid)
        for k, t in enumerate(lh_hits):
            dur = (lh_hits[k + 1] if k + 1 < len(lh_hits) else end) - t
            gid = ctx.gid()
            for p in (left if k == 0 else left[-1:]):
                out.append(N(t, dur, p, "L", group=gid, accent=(k == 0)))
        hits = sorted({b + g for b in range(bar0, end, ctx.bar_ticks) for g in starts
                       if s.tick <= b + g < end} | {s.tick})
        for k, t in enumerate(hits):
            nxt = hits[k + 1] if k + 1 < len(hits) else end
            gid = ctx.gid()
            for p in right:
                out.append(N(t, max(1, int((nxt - t) * gate)), p, "R", group=gid,
                             accent=(k == 0)))
    return out, []


# strings: (name, low, high, channel). Sounding pitch; the contrabass sounds
# an octave below its written part, and these are its sounding notes.
SECTIONS = (("vln1", 55, 96, 0), ("vln2", 55, 88, 1), ("vla", 48, 81, 2),
            ("vc", 36, 69, 3), ("cb", 28, 55, 4))
SHORT_ARTS = {"spiccato", "staccato", "pizzicato", "pizz", "marcato", "short"}


def strings(ctx):
    """Section writing; see strings.py."""
    from .strings import write
    return write(ctx)


PATTERNS = {"pad": pad, "block": block, "arp": arp, "broken": broken,
            "stabs": stabs, "strings": strings, "organ": organ, "ballad": ballad}
