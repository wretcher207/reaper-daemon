"""Pitch names, chord symbols, Roman numerals, keys and meters.

Everything here is plain data in, plain data out. A parsed chord is a `Chord`:
its root pitch class, the intervals above the root (semitones, extensions above
the octave kept as 13/14/17/21), and the pitch class the bass should play
(the root, or the note after a slash).

MIDI note names are scientific: C4 = 60 (middle C), C-1 = 0.
"""
import re
from dataclasses import dataclass


class ChartError(ValueError):
    """Anything in a chord chart, key, meter or range that cannot be read."""


_LETTER = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# quality suffix -> intervals above the root. Aliases point at one canonical name.
QUALITIES = {
    "":      (0, 4, 7),
    "m":     (0, 3, 7),
    "5":     (0, 7),
    "6":     (0, 4, 7, 9),
    "m6":    (0, 3, 7, 9),
    "69":    (0, 4, 7, 9, 14),
    "7":     (0, 4, 7, 10),
    "maj7":  (0, 4, 7, 11),
    "m7":    (0, 3, 7, 10),
    "mmaj7": (0, 3, 7, 11),
    "m7b5":  (0, 3, 6, 10),
    "dim":   (0, 3, 6),
    "dim7":  (0, 3, 6, 9),
    "aug":   (0, 4, 8),
    "aug7":  (0, 4, 8, 10),
    "sus2":  (0, 2, 7),
    "sus4":  (0, 5, 7),
    "7sus4": (0, 5, 7, 10),
    "add9":  (0, 4, 7, 14),
    "madd9": (0, 3, 7, 14),
    "9":     (0, 4, 7, 10, 14),
    "maj9":  (0, 4, 7, 11, 14),
    "m9":    (0, 3, 7, 10, 14),
    "11":    (0, 7, 10, 14, 17),          # dominant 11: the 3rd is left out
    "m11":   (0, 3, 7, 10, 14, 17),
    "13":    (0, 4, 7, 10, 14, 21),       # the 11th is left out
    "7b9":   (0, 4, 7, 10, 13),
    "7#9":   (0, 4, 7, 10, 15),
    "alt":   (0, 4, 10, 13, 15, 20),      # 7alt: 3, b7, b9, #9, b13
}
ALIASES = {
    "M": "", "maj": "", "major": "",
    "min": "m", "-": "m", "minor": "m",
    "M7": "maj7", "Maj7": "maj7", "^7": "maj7", "Δ7": "maj7", "Δ": "maj7",
    "min7": "m7", "-7": "m7",
    "m(maj7)": "mmaj7", "mM7": "mmaj7", "minmaj7": "mmaj7",
    "ø": "m7b5", "ø7": "m7b5", "min7b5": "m7b5", "-7b5": "m7b5",
    "o": "dim", "°": "dim", "o7": "dim7", "°7": "dim7",
    "+": "aug", "#5": "aug", "+7": "aug7", "7#5": "aug7", "7+": "aug7",
    "sus": "sus4", "7sus": "7sus4",
    "6/9": "69", "add2": "add9", "madd2": "madd9",
    "M9": "maj9", "min9": "m9", "-9": "m9", "min11": "m11", "-11": "m11",
    "7alt": "alt",
}

# Roman numerals: lowercase means a minor triad, so the suffix is read through
# this table first ("ii7" is m7, "vii°" is dim, "viiø7" is m7b5).
_MINOR_SUFFIX = {"": "m", "7": "m7", "6": "m6", "9": "m9", "11": "m11",
                 "maj7": "mmaj7", "M7": "mmaj7", "add9": "madd9"}
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7}
ROMAN_RE = re.compile(r"^([b#]?)(VII|VI|V|IV|III|II|I|vii|vi|v|iv|iii|ii|i)(.*)$")

MODES = {
    "major":          (0, 2, 4, 5, 7, 9, 11),
    "minor":          (0, 2, 3, 5, 7, 8, 10),
    "dorian":         (0, 2, 3, 5, 7, 9, 10),
    "phrygian":       (0, 1, 3, 5, 7, 8, 10),
    "lydian":         (0, 2, 4, 6, 7, 9, 11),
    "mixolydian":     (0, 2, 4, 5, 7, 9, 10),
    "locrian":        (0, 1, 3, 5, 6, 8, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
    "melodic_minor":  (0, 2, 3, 5, 7, 9, 11),
}
MODE_ALIASES = {"ionian": "major", "maj": "major", "aeolian": "minor", "min": "minor",
                "m": "minor", "harmonic-minor": "harmonic_minor",
                "melodic-minor": "melodic_minor"}
MAJOR = MODES["major"]


@dataclass(frozen=True)
class Chord:
    symbol: str
    root: int            # pitch class 0..11
    intervals: tuple     # semitones above the root, sorted, starting with 0
    bass: int            # pitch class the lowest note should be

    @property
    def pcs(self):
        """Pitch classes of the chord, the slash bass included, no repeats."""
        out = []
        for i in self.intervals:
            pc = (self.root + i) % 12
            if pc not in out:
                out.append(pc)
        if self.bass not in out:
            out.append(self.bass)
        return out


def pc_of(name):
    """'C' -> 0, 'F#' -> 6, 'Bb' -> 10, 'Cb' -> 11."""
    m = re.match(r"^([A-G])([#b]*)$", name)
    if not m:
        raise ChartError(f"not a note name: {name!r}")
    return (_LETTER[m.group(1)] + m.group(2).count("#") - m.group(2).count("b")) % 12


def note_number(text):
    """'60' -> 60, 'C4' -> 60, 'F#2' -> 42, 'Bb-1' -> 10. Scientific octaves."""
    text = str(text).strip()
    if re.fullmatch(r"\d{1,3}", text):
        n = int(text)
    else:
        m = re.fullmatch(r"([A-G][#b]?)(-?\d)", text)
        if not m:
            raise ChartError(f"not a MIDI note: {text!r} (use 60 or C4, middle C = C4 = 60)")
        n = pc_of(m.group(1)) + 12 * (int(m.group(2)) + 1)
    if not 0 <= n <= 127:
        raise ChartError(f"MIDI note {text!r} is outside 0-127")
    return n


def note_name(n):
    return f"{_SHARP_NAMES[n % 12]}{n // 12 - 1}"


def parse_range(text):
    """'36-84' or 'C2-C6' -> (36, 84)."""
    m = re.fullmatch(r"\s*([A-G]?[#b]?-?\d{1,3})\s*-\s*([A-G]?[#b]?-?\d{1,3})\s*", str(text))
    if not m:
        raise ChartError(f"range {text!r}: write LO-HI, e.g. 36-84 or C2-C6")
    lo, hi = note_number(m.group(1)), note_number(m.group(2))
    if hi - lo < 12:
        raise ChartError(f"range {text!r} is narrower than an octave")
    return lo, hi


def quality(suffix):
    """Chord-quality suffix -> intervals. Raises ChartError if unknown."""
    key = ALIASES.get(suffix, suffix)
    if key not in QUALITIES:
        raise ChartError(f"unknown chord quality {suffix!r} (known: "
                         f"{', '.join(repr(q) for q in QUALITIES if q) } and major)")
    return QUALITIES[key]


def parse_symbol(token):
    """'Ebm7', 'C/E', 'F#7b9', 'Bbmaj7/D' -> Chord."""
    m = re.fullmatch(r"([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?", token)
    if not m:
        raise ChartError(f"can't read chord {token!r}: expected a root A-G, "
                         "an optional # or b, a quality, and an optional /bass")
    root = pc_of(m.group(1))
    ivs = quality(m.group(2))
    bass = pc_of(m.group(3)) if m.group(3) else root
    return Chord(token, root, ivs, bass)


def parse_key(key, mode=None):
    """'C', 'F#', 'Am', 'E phrygian' (+ optional mode) -> (tonic pc, mode name)."""
    if key is None:
        raise ChartError("Roman numerals need a key (--key C, --key 'A minor')")
    parts = str(key).replace("_", " ").split()
    if not parts:
        raise ChartError("empty key")
    tonic = parts[0]
    implied = None
    if re.fullmatch(r"[A-G][#b]?m", tonic):   # "Am", "Bbm", "F#m": minor
        tonic, implied = tonic[:-1], "minor"
    name = mode or (" ".join(parts[1:]) if len(parts) > 1 else None) or implied or "major"
    name = name.strip().lower().replace(" ", "_")
    name = MODE_ALIASES.get(name, name)
    if name not in MODES:
        raise ChartError(f"unknown mode {name!r} (known: {', '.join(MODES)})")
    return pc_of(tonic), name


def _degree_root(tonic, mode, accidental, numeral):
    """A plain numeral uses the mode's own degree; a b/# alters the MAJOR-scale
    degree. So in A minor both 'VI' and 'bVI' are F, and 'bVII' is G."""
    deg = _ROMAN[numeral.lower()] - 1
    if accidental:
        return (tonic + MAJOR[deg] + (1 if accidental == "#" else -1)) % 12
    return (tonic + MODES[mode][deg]) % 12


def parse_roman(token, tonic, mode):
    """'ii7', 'bVII', 'V7/V', 'IV/A' in a key -> Chord."""
    head, _, tail = token.partition("/")
    m = ROMAN_RE.match(head)
    if not m:
        raise ChartError(f"can't read Roman numeral {token!r}")
    acc, numeral, suffix = m.groups()
    target_root, target_mode = tonic, mode
    bass = None
    if tail:
        t = ROMAN_RE.match(tail)
        if t and not t.group(3):
            # secondary function: V7/V is V7 of the major key on V
            target_root = _degree_root(tonic, mode, t.group(1), t.group(2))
            target_mode = "major"
        else:
            try:
                bass = pc_of(tail)
            except ChartError:
                raise ChartError(f"can't read {token!r}: after / put a note (IV/A) "
                                 "or a plain numeral (V7/V)") from None
    root = _degree_root(target_root, target_mode, acc, numeral)
    if numeral.islower():
        suffix = _MINOR_SUFFIX.get(suffix, suffix)
    ivs = quality(suffix)
    return Chord(token, root, ivs, root if bass is None else bass)


def parse_chord(token, tonic=None, mode="major"):
    """A chord symbol or (with a key) a Roman numeral."""
    if ROMAN_RE.match(token.partition("/")[0]):
        if tonic is None:
            raise ChartError(f"{token!r} is a Roman numeral: give a key (--key C)")
        return parse_roman(token, tonic, mode)
    return parse_symbol(token)


# ---- meter ---------------------------------------------------------------

@dataclass(frozen=True)
class Meter:
    num: int
    den: int
    groups: tuple        # beat groups in counts of 1/den, e.g. 7/8 -> (2, 2, 3)

    @property
    def bar_quarters(self):
        return self.num * 4 / self.den

    def count_ticks(self, ppq):
        return ppq * 4 // self.den

    def bar_ticks(self, ppq):
        return self.num * self.count_ticks(ppq)

    def group_starts(self, ppq):
        """Tick offsets in the bar where each beat group begins."""
        out, t = [], 0
        for g in self.groups:
            out.append(t)
            t += g * self.count_ticks(ppq)
        return out

    @property
    def compound(self):
        return self.den == 8 and self.num % 3 == 0 and self.num > 3

    def __str__(self):
        return f"{self.num}/{self.den}"


_DEFAULT_GROUPS = {(5, 4): (3, 2), (7, 8): (2, 2, 3), (5, 8): (3, 2),
                   (7, 4): (4, 3), (11, 8): (3, 3, 3, 2)}


def parse_meter(text, groups=None):
    """'4/4', '6/8', '7/8' (+ optional grouping '3+2+2') -> Meter."""
    m = re.fullmatch(r"\s*(\d{1,2})\s*/\s*(\d{1,2})\s*", str(text))
    if not m:
        raise ChartError(f"meter {text!r}: write N/D, e.g. 4/4 or 7/8")
    num, den = int(m.group(1)), int(m.group(2))
    if den not in (1, 2, 4, 8, 16) or not 1 <= num <= 32:
        raise ChartError(f"meter {text!r}: the bottom number must be 1, 2, 4, 8 or 16")
    if groups:
        try:
            g = tuple(int(x) for x in str(groups).split("+"))
        except ValueError:
            raise ChartError(f"grouping {groups!r}: write counts like 2+2+3") from None
        if sum(g) != num or min(g) < 1:
            raise ChartError(f"grouping {groups!r} must add up to {num}")
    elif (num, den) in _DEFAULT_GROUPS:
        g = _DEFAULT_GROUPS[(num, den)]
    elif den == 8 and num % 3 == 0:
        g = (3,) * (num // 3)                  # 6/8, 9/8, 12/8: dotted quarters
    else:
        g = (1,) * num                         # simple meters: one count per beat
    return Meter(num, den, g)
