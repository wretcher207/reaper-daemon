"""Voicings and voice leading.

A voicing type turns a chord into candidate note stacks; the `Voicer` keeps the
previous chord and picks, among the candidates that fit the range, the one that
moves least from it (summed semitone distance of the voices, plus a small pull
toward the middle of the range so a long progression does not drift to an edge).

Types:
  close     chord tones stacked inside an octave, any inversion
  open      close, with the second-lowest voice raised an octave
  drop2     close, with the second-highest voice dropped an octave
  spread    piano: left hand root + fifth low, right hand close chord above
  shell     root low, then 3rd and 7th (either order): the jazz left hand
  rootless  3-5-7-9 (A form) or 7-9-3-5 (B form), no root
  power     root, fifth, octave (synth leads, pads under guitars)

A slash chord puts its bass note at the bottom (close/open/drop2 make it the
lowest voice; spread and shell give it to the left hand). `bass=True` adds a
separate bass note under the voicing for any type.
"""
from dataclasses import dataclass, field

from .theory import Chord

VOICINGS = ("close", "open", "drop2", "spread", "shell", "rootless", "power")


@dataclass
class Voiced:
    right: tuple                     # sorted pitches (the chord hand / upper part)
    left: tuple = ()                 # sorted pitches (left hand / bass), may be empty
    revoiced: str = ""               # why the voicing had to bend, "" if it didn't

    @property
    def notes(self):
        return tuple(sorted(self.left + self.right))


def _role(iv):
    """Interval above the root -> 'root' | 'third' | 'fifth' | 'seventh' | 'ext'."""
    if iv >= 12:
        return "ext"
    return {0: "root", 2: "third", 3: "third", 4: "third", 5: "third",
            6: "fifth", 7: "fifth", 8: "fifth",
            9: "seventh", 10: "seventh", 11: "seventh", 1: "ext"}[iv]


def tones_by_priority(chord):
    """Pitch classes, most characteristic first: 3rd, 7th, extensions (top
    first), root, 5th. sus2/sus4 count as the third."""
    order = {"third": 0, "seventh": 1, "ext": 2, "root": 3, "fifth": 4}
    ivs = sorted(chord.intervals, key=lambda i: (order[_role(i)], -i))
    out = []
    for iv in ivs:
        pc = (chord.root + iv) % 12
        if pc not in out:
            out.append(pc)
    return out


def _tone(chord, role):
    """First pitch class of the chord with that role, or None."""
    for iv in chord.intervals:
        if _role(iv) == role:
            return (chord.root + iv) % 12
    return None


def _stack(pcs, bottom):
    """Stack pitch classes upward from MIDI note `bottom` (the first pc)."""
    out = [bottom]
    for pc in pcs[1:]:
        n = out[-1] + 1
        while n % 12 != pc:
            n += 1
        out.append(n)
    return out


def _bottoms(pc, lo, hi):
    n = lo + (pc - lo) % 12
    while n <= hi:
        yield n
        n += 12


def _close(pcs, lo, hi, bass=None):
    """Every close-position inversion of the pcs that fits [lo, hi]."""
    pcs = sorted(set(pcs))
    out = []
    for i in range(len(pcs)):
        rot = pcs[i:] + pcs[:i]
        if bass is not None and rot[0] != bass:
            continue
        for b in _bottoms(rot[0], lo - 12, hi):
            out.append(_stack(rot, b))
    return out


def _upper_set(chord, voices, need_bass):
    """The pcs a close-family voicing plays: `voices` of them by priority, with
    the slash bass forced in when it must sound at the bottom."""
    pcs = tones_by_priority(chord)[:max(1, voices)]
    if need_bass and chord.bass not in pcs:
        pcs = pcs[:max(1, voices - 1)] + [chord.bass]
    return pcs


def candidates(kind, chord, lo, hi, *, voices=4, bass=False):
    """Raw candidate stacks for one hand (before the range filter)."""
    slash = chord.bass != chord.root
    bottom_pc = chord.bass if (slash and not bass) else None
    if kind in ("close", "open", "drop2"):
        pcs = _upper_set(chord, voices, bottom_pc is not None)
        base = _close(pcs, lo, hi, bottom_pc)
        if kind == "close":
            return base
        out = []
        for c in base:
            c = list(c)
            if len(c) < 3:
                out.append(c)
            elif kind == "open":
                c[1] += 12
                out.append(sorted(c))
            else:
                c[-2] -= 12
                if bottom_pc is not None and c[-2] < c[0]:
                    continue                   # would put a non-bass note under the slash bass
                out.append(sorted(c))
        return out
    if kind == "shell":
        root = chord.bass
        third = _tone(chord, "third")
        seventh = _tone(chord, "seventh")
        if seventh is None:
            seventh = _tone(chord, "fifth")
        upper = [pc for pc in (third, seventh) if pc is not None]
        out = []
        for order in (upper, upper[::-1]):
            for b in _bottoms(root, lo - 12, hi):
                out.append(_stack([root] + order, b))
        return out
    if kind == "rootless":
        third = _tone(chord, "third")
        fifth = _tone(chord, "fifth")
        seventh = _tone(chord, "seventh")
        ninth = _tone(chord, "ext")
        if seventh is None:                          # triad: there is nothing to leave out
            return candidates("close", chord, lo, hi, voices=voices, bass=bass)
        if ninth is None:
            ninth = (chord.root + (5 if 6 in chord.intervals else 2)) % 12
        a = [pc for pc in (third, fifth, seventh, ninth) if pc is not None]
        b = [pc for pc in (seventh, ninth, third, fifth) if pc is not None]
        out = []
        for form in (a, b):
            for bt in _bottoms(form[0], lo - 12, hi):
                out.append(_stack(form, bt))
        return out
    if kind == "power":
        fifth = _tone(chord, "fifth")
        if fifth is None:
            fifth = (chord.root + 7) % 12
        return [[b, _stack([chord.root, fifth], b)[1], b + 12]
                for b in _bottoms(chord.root, lo - 12, hi)]
    raise ValueError(f"unknown voicing {kind!r} (use {', '.join(VOICINGS)})")


def movement(prev, cand):
    """Summed semitone motion between two stacks. Equal sizes pair voices in
    order; otherwise each note is matched to its nearest partner both ways."""
    if not prev:
        return 0.0
    if len(prev) == len(cand):
        return float(sum(abs(a - b) for a, b in zip(sorted(prev), sorted(cand))))
    there = sum(min(abs(n - p) for p in prev) for n in cand)
    back = sum(min(abs(p - n) for n in cand) for p in prev)
    return (there + back) / 2.0


def pick(cands, prev, center, pull=0.25):
    """The candidate with the least movement from `prev` (plus a pull toward
    `center`). With no previous chord, the one closest to the center."""
    def cost(c):
        mean = sum(c) / len(c)
        if not prev:
            return abs(mean - center)
        return movement(prev, c) + pull * abs(mean - center)
    return min(cands, key=lambda c: (cost(c), tuple(c)))


def _fit(cands, lo, hi):
    return [c for c in cands if c and min(c) >= lo and max(c) <= hi]


def _fold(notes, lo, hi):
    out = []
    for n in notes:
        while n < lo:
            n += 12
        while n > hi:
            n -= 12
        out.append(n)
    return sorted(set(out))


@dataclass
class Voicer:
    """Voice-leads a progression. One instance per part, fed chords in order."""
    kind: str = "close"
    lo: int = 48
    hi: int = 84
    voices: int = 4
    bass: bool = False
    center: float = None
    split: int = None                  # spread/bass: left hand below, right hand from here up
    pull: float = 0.25
    _prev_r: tuple = field(default=(), repr=False)
    _prev_l: tuple = field(default=(), repr=False)

    def __post_init__(self):
        if self.kind not in VOICINGS:
            raise ValueError(f"unknown voicing {self.kind!r} (use {', '.join(VOICINGS)})")
        two_hands = self.kind == "spread" or self.bass
        if self.split is None:
            self.split = min(max(self.lo + 12, 60), self.hi - 12) if two_hands else self.lo
        if self.center is None:
            # the middle of the range, but a right hand above a split stays
            # within an octave of it instead of climbing to the top of a piano
            rlo = self.split if two_hands else self.lo
            self.center = (rlo + self.hi) / 2.0
            if two_hands:
                self.center = min(self.center, rlo + 12.0)

    def _hand(self, kind, chord, lo, hi, prev, center, voices, bass):
        full = candidates(kind, chord, lo, hi, voices=voices, bass=bass)
        want = max((len(c) for c in full), default=0)
        for v in range(voices, 0, -1):
            fits = _fit(candidates(kind, chord, lo, hi, voices=v, bass=bass), lo, hi)
            if fits:
                notes = pick(fits, prev, center, self.pull)
                why = (f"{chord.symbol}: dropped to {len(notes)} voices to fit {lo}-{hi}"
                       if len(notes) < want else "")
                return tuple(notes), why
        notes = pick([_fold(c, lo, hi) for c in full], prev, center, self.pull)
        return tuple(notes), f"{chord.symbol}: folded into {lo}-{hi}"

    def _left(self, chord, lo, hi):
        """Spread left hand: root + fifth (root + octave when the chord has no
        plain fifth or is a slash chord), the root always at the bottom."""
        root = chord.bass
        fifth = _tone(chord, "fifth")
        step = (fifth - root) % 12 if fifth is not None and chord.bass == chord.root else 12
        cands = [[b, b + step] for b in _bottoms(root, lo, hi)]
        fits = _fit(cands, lo, hi) or _fit([[b] for b in _bottoms(root, lo, hi)], lo, hi)
        if not fits:
            return (_fold([root], lo, hi)[0],), f"{chord.symbol}: left hand folded into {lo}-{hi}"
        return tuple(pick(fits, self._prev_l, (lo + hi) / 2.0, self.pull)), ""

    def voice(self, chord: Chord) -> Voiced:
        if self.kind == "spread":
            left, lwhy = self._left(chord, self.lo, self.split - 1)
            upper = Chord(chord.symbol, chord.root, chord.intervals, chord.root)
            right, rwhy = self._hand("close", upper, self.split, self.hi, self._prev_r,
                                     self.center, self.voices, False)
            why = "; ".join(w for w in (lwhy, rwhy) if w)
        elif self.bass:
            right, why = self._hand(self.kind, chord, self.split, self.hi, self._prev_r,
                                    self.center, self.voices, True)
            lhi = min(self.split - 1, min(right) - 1)
            cands = _fit([[b] for b in _bottoms(chord.bass, self.lo, lhi)], self.lo, lhi)
            if cands:
                left = tuple(pick(cands, self._prev_l, (self.lo + lhi) / 2.0, self.pull))
            else:
                left = (_fold([chord.bass], self.lo, self.split - 1)[0],)
                why = "; ".join(w for w in (why, f"{chord.symbol}: bass folded") if w)
        else:
            right, why = self._hand(self.kind, chord, self.lo, self.hi, self._prev_r,
                                    self.center, self.voices, False)
            left = ()
        self._prev_r, self._prev_l = right, left
        return Voiced(tuple(right), tuple(left), why)
