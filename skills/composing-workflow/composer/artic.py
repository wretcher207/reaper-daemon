"""Articulation layer for sampled guitars and basses.

The library facts (keyswitches, velocity splits, palm-mute bands, playable
range, pitch offsets, slide and legato behaviour, source notes) live in one
JSON file per library in `instruments/maps/` (shipped: argent, umansky, nolly,
plain-guitar, plain-bass). A user's own file in `instruments/maps/user/`
(gitignored, written by skills/instrument-setup) wins over a shipped one with
the same name. This module loads those files and is what both writers use:

  * the token DSL below (`render`), used by the composing workflow
  * the shred/band riff engine (`guitargen.maps` / `guitargen.perform`)

The old module names (ARGENT_KS, UMANSKY_KS, GTAGS, BTAGS, PM_DEPTH,
PITCH_OFFSET, ...) are built from argent.json / umansky.json / nolly.json so
existing callers keep working. Taste (the 12 ms mute hold, the 3 ms clamp)
comes from the active style's "guitar" section (styles.py); the constants
below are the fallback.

Write a part as one string of tokens. Each token is

    <steps><tag>[!][:<note>[+12|-12]][@<vel>]

  steps  16th-note steps the event OCCUPIES (onset to next onset)
  tag    articulation tag (the map file's "tags", plus pm1-pm5/pm when the
         library has palm-mute layers); "r" is a rest
  !      accent (top of the tag's velocity band)
  note   letter name, folded to sit at/above the instrument root. Default: the
         root. Without `key=`, letters are written relative to a root called
         "E" (the riff's tonic letter); what that SOUNDS like depends on the
         patch -- measure it (composer.measure) and set `root`. With
         `key="F# minor"` (any root and mode), letters are ABSOLUTE sounding
         note names: the map's pitch_offset is applied for you, the default
         note is the key's tonic and the default root is the lowest playable
         note that sounds that tonic.
  vel    explicit velocity override
"|" is visual only. A phrase must be a whole number of 16-step bars.

    ev, steps = render("3pc! 2pm4 1pm2 3pcm!:F 2pm4 1st 4lr:G",
                       instrument="argent", bpm=140, swing=0.6, seed=7)
    ev, steps = render("4lr:A 4lr:C 4lr:E 4lr:G", instrument="plain-guitar",
                       bpm=90, key="A minor")

Returned events are insert_midi_events note dicts in beats relative to the item
start; keyswitch events carry ks=True, played notes carry tag=<tag>.
Sources: each map file's "sources" and "notes" (Argent manual p12/p19/p31-33,
Umansky manual p8-10, live plugin params). Anything marked UNVERIFIED there is
a best guess.
"""
import json
import os
import random
import re
import sys
from pathlib import Path

NOTE = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6,
        "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}

# Scale degrees (semitones above the tonic) for the modes a key can name.
MODES = {
    "major":          (0, 2, 4, 5, 7, 9, 11),
    "minor":          (0, 2, 3, 5, 7, 8, 10),
    "dorian":         (0, 2, 3, 5, 7, 9, 10),
    "phrygian":       (0, 1, 3, 5, 7, 8, 10),
    "lydian":         (0, 2, 4, 6, 7, 9, 11),
    "mixolydian":     (0, 2, 4, 5, 7, 9, 10),
    "locrian":        (0, 1, 3, 5, 6, 8, 10),
    "harmonic minor": (0, 2, 3, 5, 7, 8, 11),
}
_MODE_ALIAS = {"": "major", "maj": "major", "ionian": "major", "m": "minor",
               "min": "minor", "aeolian": "minor", "harmonic": "harmonic minor",
               "harm minor": "harmonic minor", "hminor": "harmonic minor"}

REPO = Path(__file__).resolve().parents[3]
MAPS_DIR = REPO / "instruments" / "maps"
USER_MAPS_DIR = MAPS_DIR / "user"
LENGTH_RULES = ("full", "ring", "short", "legato", "slide")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
_CACHE = {}


# ------------------------------------------------------------- map files ----
def map_names(maps_dir=None, user_dir=None):
    """Every instrument map name, shipped and user, sorted."""
    names = set()
    for d in (maps_dir or MAPS_DIR, user_dir or USER_MAPS_DIR):
        try:
            names |= {f[:-5] for f in os.listdir(d) if f.endswith(".json")}
        except OSError:
            pass
    return sorted(names)


def map_path(name, maps_dir=None, user_dir=None):
    """The file for `name`: the user folder first, then the shipped one."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise ValueError(f"bad instrument map name {name!r} "
                         "(lowercase letters, digits, - or _)")
    for d in (user_dir or USER_MAPS_DIR, maps_dir or MAPS_DIR):
        path = Path(d) / f"{name}.json"
        if path.is_file():
            return path
    raise ValueError(f"unknown instrument {name!r} (have "
                     f"{', '.join(map_names(maps_dir, user_dir))})")


def read_map_file(path):
    """Parsed map file, cached until it changes on disk. Treat it as read-only."""
    path = Path(path)
    st = path.stat()
    key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    if key not in _CACHE:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"{path} is not a JSON object")
        data.setdefault("name", path.stem)
        _CACHE[key] = data
    return _CACHE[key]


def load_map(name, maps_dir=None, user_dir=None):
    return read_map_file(map_path(name, maps_dir, user_dir))


def resolve(m):
    """A raw map dict -> the tables the writers use.

    tags: tag -> (keyswitch name or None, keyswitch velocity or None,
                  length rule, (vel lo, vel hi))
    """
    ks = {k: int(v) for k, v in (m.get("keyswitches") or {}).items()}
    kvel = int(m.get("keyswitch_velocity", 64))
    kvels = m.get("keyswitch_velocities") or {}
    splits = {}
    for base, parts in (m.get("velocity_splits") or {}).items():
        for part in parts:
            splits[part["name"]] = (base, int(part["send"]))

    def ref(name):
        if name in splits:
            return splits[name]
        if name in ks:
            return name, int(kvels.get(name, kvel))
        raise ValueError(f"{m.get('name')}: no keyswitch or velocity split named {name!r}")

    tags = {}
    for tag, t in (m.get("tags") or {}).items():
        k, v = ref(t["key"]) if t.get("key") is not None else (None, None)
        if t.get("velocity") is not None:
            v = int(t["velocity"])
        tags[tag] = (k, v, t["length"], tuple(t["band"]))
    pm = {}
    if m.get("palm_mute"):
        p = m["palm_mute"]
        k, v = ref(p["key"])
        pm = {int(d): tuple(b) for d, b in p["bands"].items()}
        for d, band in sorted(pm.items()):
            tags[f"pm{d}"] = (k, v, p.get("length", "full"), band)
        depth = int(p.get("tag_depth", max(pm)))
        tags["pm"] = tags[f"pm{depth}"]
    leg = m.get("legato")
    legato = (ks[leg["on"]], ks[leg["off"]], int(leg.get("velocity", kvel))) if leg else None
    slide = dict(m["slide"]) if m.get("slide") else None
    if slide and slide.get("mode") == "into_next":
        slide["pitch"] = ks[slide["key"]]
        slide["velocity"] = int(slide.get("velocity", kvel))
    strings = [(n, int(p)) for n, p in (m.get("strings") or [])]
    force = None
    if m.get("force_string"):
        fs = m["force_string"]
        force = dict(keys={k: int(v) for k, v in fs["keys"].items()},
                     vel=int(fs.get("velocity", kvel)))
    lo, hi = (int(x) for x in m["range"])
    return dict(
        name=m.get("name"), role=m.get("role"), library=m.get("library"), raw=m,
        ks=ks, ks_vel=kvel, splits=splits, split_keys=set(m.get("velocity_splits") or {}),
        tags=tags, pm=pm, legato=legato, slide=slide, force=force,
        strings=strings, opens=tuple(reversed(strings)),
        range=(lo, hi), play_range=(lo, int(m.get("verify_top", hi))),
        pitch_offset=int(m.get("pitch_offset", 0)),
        label_offset=int(m.get("label_offset", 0)),
        unverified=bool(m.get("pitch_offset_unverified")),
        mode=m.get("keyswitch_mode", "latch"))


def instrument_spec(name):
    """Resolved tables for a map name (user file first) or a raw map dict."""
    return resolve(name if isinstance(name, dict) else load_map(name))


def ks_note(inst, name):
    """(MIDI pitch, velocity) for a keyswitch or velocity-split name."""
    if name in inst["splits"]:
        base, vel = inst["splits"][name]
        return inst["ks"][base], vel
    kvels = inst["raw"].get("keyswitch_velocities") or {}
    return inst["ks"][name], int(kvels.get(name, inst["ks_vel"]))


# ------------------------------------------------- the owner's libraries ----
# Built from the map files so the old names keep working. Edit the JSON, not
# these lines.
_ARGENT = instrument_spec("argent")
_UMANSKY = instrument_spec("umansky")
_NOLLY = instrument_spec("nolly")

ARGENT_KS = dict(_ARGENT["ks"])
ARGENT_SUSTAIN_VEL = _ARGENT["splits"]["sustain"][1]
ARGENT_RAKE_VEL = _ARGENT["splits"]["rake"][1]
ARGENT_PINCH_VEL = _ARGENT["splits"]["pinch"][1]
ARGENT_LEGATO_VEL = _ARGENT["legato"][2]
ARGENT_FLOOR = _ARGENT["range"][0]           # low open string; 24 is Thrash
ARGENT_TOP = _ARGENT["play_range"][1]        # practical ceiling used by verify ranges
ARGENT_ROOT = int(_ARGENT["raw"]["root"])
PM_DEPTH = dict(_ARGENT["pm"])               # splits UNVERIFIED (argent.json)
GTAGS = dict(_ARGENT["tags"])

UMANSKY_KS = dict(_UMANSKY["ks"])
UMANSKY_FORCE = dict(_UMANSKY["force"]["keys"])
UMANSKY_PLAY = tuple(_UMANSKY["raw"]["manual_range"])
UMANSKY_STD_LOW = _UMANSKY["range"][0]
UMANSKY_ROOT = 40             # labelled E1 (MIDI 40). Not the guitar-matched root.
UMANSKY_OPENS = _UMANSKY["opens"]
UMANSKY_FORCE_VEL = _UMANSKY["force"]["vel"]
BTAGS = {t: (k, rule, band) for t, (k, _v, rule, band) in _UMANSKY["tags"].items()}

# Note-length rules, in milliseconds. Muted notes hold until this long before
# the next pick; every non-legato note is then clamped to end this long before
# the next onset (release is short, and an overlap becomes an unwanted slur).
# These are the fallbacks; the active style's guitar section can set them.
MUTE_HOLD_MS = 12.0
NONLEGATO_CLAMP_MS = 3.0

# pitch_offset: add to the MIDI note number to get the scientific sounding
# pitch (what composer.measure.offset returns; MIDI 69 = A4 = 440 Hz).
# label_offset: how far that sound sits from the library's OWN label.
# The values and the evidence for them are in each map file's "notes".
_OWNER = {"argent": _ARGENT, "umansky": _UMANSKY, "nolly": _NOLLY}
PITCH_OFFSET = {n: i["pitch_offset"] for n, i in _OWNER.items()}
LABEL_OFFSET = {n: i["label_offset"] for n, i in _OWNER.items()}
PITCH_OFFSET_UNVERIFIED = {n for n, i in _OWNER.items() if i["unverified"]}
PLAY_RANGE = {n: i["play_range"] for n, i in _OWNER.items()}

LEGATO_TAGS = {"lg", "sl", "pcsl", "tap", "hp"}

# ------------------------------------------------- rig-specific measurements --
# MEASURED on ONE user's patches (2026-10-21, FFT of isolated probe renders).
# They are NOT properties of the libraries. Re-measure on any new rig/patch with
# composer.measure before trusting them, and pass root= / the offsets explicitly.
# The *_sounding_offset keys are the scientific pitch_offset values, kept under
# the old names so existing callers still find them. Umansky's label_offset is 0.
EXAMPLE_RIG = {
    "argent_pitch_offset": PITCH_OFFSET["argent"],
    "argent_label_offset": LABEL_OFFSET["argent"],
    "argent_sounding_offset": PITCH_OFFSET["argent"],
    "umansky_pitch_offset": PITCH_OFFSET["umansky"],
    "umansky_label_offset": LABEL_OFFSET["umansky"],
    "umansky_sounding_offset": PITCH_OFFSET["umansky"],
    "nolly_pitch_offset": PITCH_OFFSET["nolly"],       # UNVERIFIED
    "nolly_label_offset": LABEL_OFFSET["nolly"],       # UNVERIFIED
    "umansky_root_for_argent_28": 37,  # derived; see matched_bass_root
    "mysteria_atmosphere_pitched": False,  # that snapshot ignored note pitch
}


def length_rules():
    """(mute hold ms, non-legato clamp ms) from the active style."""
    g = {}
    try:
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        import styles
        g = styles.section("guitar")
    except ImportError:
        pass
    return (float(g.get("mute_hold_ms", MUTE_HOLD_MS)),
            float(g.get("nonlegato_clamp_ms", NONLEGATO_CLAMP_MS)))


# ------------------------------------------------------------------ keys ----
def note_pc(name):
    """Pitch class of a note name ("C#", "eb", "Bb")."""
    key = name[:1].upper() + name[1:]
    if key not in NOTE:
        raise ValueError(f"bad note name {name!r}")
    return NOTE[key]


def parse_key(text):
    """"F# minor" -> (6, "minor", (0, 2, 3, 5, 7, 8, 10)).

    Any root letter with # or b, then a mode: major, minor, dorian, phrygian,
    lydian, mixolydian, locrian, harmonic minor. A bare root is major; "Em"
    is E minor.
    """
    m = re.match(r"^\s*([A-Ga-g])([#b]?)\s*(.*?)\s*$", text or "")
    if not m:
        raise ValueError(f"bad key {text!r} (e.g. 'E minor', 'F# dorian', 'Bb')")
    tonic = note_pc(m.group(1) + m.group(2))
    mode = re.sub(r"[\s_-]+", " ", m.group(3).lower())
    mode = _MODE_ALIAS.get(mode, mode)
    if mode not in MODES:
        raise ValueError(f"bad mode {m.group(3)!r} in key {text!r} "
                         f"(use {', '.join(MODES)})")
    return tonic, mode, MODES[mode]


def key_root(instrument, tonic_pc, floor=None):
    """Lowest MIDI note at/above the floor that SOUNDS the tonic pitch class."""
    inst = instrument_spec(instrument)
    lo = inst["range"][0] if floor is None else floor
    sent_pc = (tonic_pc - inst["pitch_offset"]) % 12
    return lo + (sent_pc - lo) % 12


# --------------------------------------------------------------- tokens -----
TOK = re.compile(r"^(\d+)([a-z]+[0-9]?)(!)?(?::([A-G][#b]?)([+-]\d+)?)?(?:@(\d+))?$")


def parse(text, steps_per_bar=16):
    out, pos = [], 0
    for raw in text.replace("|", " ").split():
        m = TOK.match(raw)
        if not m:
            raise ValueError(f"bad token {raw!r}")
        steps, tag, acc, note, octv, vel = m.groups()
        steps = int(steps)
        if tag != "r":
            out.append(dict(step=pos, steps=steps, tag=tag, accent=bool(acc),
                            note=note or "E", named=bool(note), oct=int(octv or 0),
                            vel=int(vel) if vel else None))
        pos += steps
    if pos % steps_per_bar:
        raise ValueError(f"phrase is {pos} steps, not a whole number of bars")
    return out, pos


def pitch_of(root, note, octv=0):
    base = root - NOTE["E"] + NOTE[note]
    if base < root:
        base += 12
    return base + octv


def absolute_pitch(root, pc, octv=0, offset=0):
    """Lowest MIDI note at/above `root` that SOUNDS pitch class `pc`."""
    sent_pc = (pc - offset) % 12
    return root + (sent_pc - root) % 12 + octv


def sounding_midi(sent, instrument=None, offset=None):
    """Scientific MIDI the note sounds as.

    Pass `instrument` (any map name: "argent", "umansky", "nolly", ...) or an
    explicit `offset` (the semitone correction measure.offset returns).
    Nolly's 0 is UNVERIFIED.
    """
    if offset is None:
        if instrument is None:
            raise ValueError("unknown instrument None")
        offset = instrument_spec(instrument)["pitch_offset"]
    return sent + offset


def force_string_for(pitch, instrument="umansky"):
    """Force-string keyswitch for a sounded-label MIDI pitch (Umansky: 122-127).

    Highest open string strictly below `pitch`, so the note is fretted. The
    manual says a slide cannot land on an open string. Pitch 42 stays on E
    (open 40). The lowest open string has no lower string; it still gets its
    own key, and that slide will not glide. The engine's own string choice is
    UNVERIFIED.
    """
    inst = instrument_spec(instrument)
    keys = inst["force"]["keys"]
    for name, open_midi in inst["opens"]:  # high string to low
        if open_midi < pitch:
            return keys[name]
    return keys[inst["opens"][-1][0]]


def ks_pitch_set(instrument="argent"):
    """Pitches `verify.replace_section` must treat as keyswitches.

    Argent's low zone is 0-24. Legato on/off are 114 and 115, outside it.
    Umansky's force-string keys are 122-127. A set of only range(25) makes
    those notes look like played pitches, and the range check then fails.
    A plain map has none.
    """
    inst = instrument_spec(instrument)
    out = set(inst["ks"].values())
    if inst["force"]:
        out |= set(inst["force"]["keys"].values())
    return out


def matched_bass_root(guitar_midi, bass="umansky", *, guitar="argent",
                      guitar_offset=None, bass_offset=None, floor=None, top=None):
    """MIDI note to send `bass` so it sounds the same pitch as `guitar_midi`.

    sounding = guitar_midi + guitar pitch_offset
    bass_midi = sounding - bass pitch_offset
    then folded by octaves into the bass's playable range (a Nolly cannot play
    the guitar's sounded C#1, so it takes the same pitch class an octave up).

    Argent MIDI 28 (offset -3, sounds scientific 25) matches Umansky 37
    (offset -12) and, once folded into E0..G4, Nolly 37.
    """
    b = instrument_spec(bass)
    g_off = instrument_spec(guitar)["pitch_offset"] if guitar_offset is None else guitar_offset
    b_off = b["pitch_offset"] if bass_offset is None else bass_offset
    lo, hi = b["play_range"]
    if floor is None:
        floor = lo
    if top is None:
        top = hi
    raw = (guitar_midi + g_off) - b_off
    while raw < floor:
        raw += 12
    while raw > top:
        raw -= 12
    if not floor <= raw <= top:
        raise ValueError(
            f"{bass}: guitar MIDI {guitar_midi} (sounding {guitar_midi + g_off}) "
            f"does not fit {floor}..{top}")
    return raw


def ms_to_ticks(ms, bpm, ppq):
    """Absolute milliseconds as MIDI ticks at `bpm` and `ppq`."""
    return float(ms) * float(bpm) * float(ppq) / 60000.0


def default_root(instrument):
    """MIDI root `render` uses when the caller does not pass one.

    The map file's "root", or for a bass with "root_match" the note that
    sounds the same pitch as that guitar's root. Argent stays on the sent note
    28. Umansky does NOT stay on 40: that is labelled E1, a minor third above
    the C#1 that Argent 28 actually sounds. The matched root is 37.
    """
    m = instrument_spec(instrument)["raw"]
    if m.get("root_match"):
        return matched_bass_root(default_root(m["root_match"]), instrument,
                                 guitar=m["root_match"])
    if m.get("root") is not None:
        return int(m["root"])
    raise ValueError(f"{instrument}: map has no root")


def swing_pos(step, amt):
    """Beat position of a 16th step inside a beat-pair; amt 0.5 = straight."""
    return (step // 2) * 0.5 + (step % 2) * 0.5 * amt


def _t(step, swing):
    return (step // 16) * 4 + swing_pos(step % 16, swing)


def render(text, *, instrument, bpm, swing=0.5, seed=1, lean_ms=0.0,
           jitter_ms=3.0, level=1.0, root=None, start_step=0, floor=None, key=None):
    """-> (events, total_steps). instrument: any map name ("argent", "umansky",
    "nolly", "plain-guitar", a user map). key: optional, makes note letters
    absolute sounding names (see the module docstring)."""
    rng = random.Random(seed)
    ms = bpm / 60000.0                       # beats per millisecond
    inst = instrument_spec(instrument)
    tags = inst["tags"]
    hold_ms, clamp_ms = length_rules()
    tonic = parse_key(key)[0] if key is not None else None
    if root is None:
        root = default_root(instrument) if tonic is None else key_root(instrument, tonic)
    floor = floor if floor is not None else inst["range"][0]
    hi = inst["range"][1]
    leg = inst["legato"]
    slide = inst["slide"] or {}
    legato_tags = {t for t, s in tags.items() if s[2] in ("legato", "slide")}
    notes, total = parse(text)
    ev, cur = [], None
    legato_on = None
    prev_legato = False
    for i, n in enumerate(notes):
        if n["tag"] not in tags:
            raise ValueError(f"{instrument}: unknown tag {n['tag']!r}")
        ks_name, ks_vel, rule, (vlo, vhi) = tags[n["tag"]]
        if tonic is None:
            p = pitch_of(root, n["note"], n["oct"])
        else:
            pc = note_pc(n["note"]) if n["named"] else tonic
            p = absolute_pitch(root, pc, n["oct"], inst["pitch_offset"])
        if not floor <= p <= hi:
            raise ValueError(f"{instrument}: pitch {p} outside {floor}..{hi}")
        st = start_step + n["step"]
        t = max(0.0, _t(st, swing) + rng.gauss(lean_ms, jitter_ms) * ms)
        nxt = notes[i + 1] if i + 1 < len(notes) else None
        slot_t = _t(st + n["steps"], swing)
        contig = nxt is not None and nxt["step"] == n["step"] + n["steps"]
        span = slot_t - t
        if rule == "full":
            ln = span - hold_ms * ms         # hold to just before the next pick
        elif rule == "ring":
            ln = span - 4 * ms
        elif rule == "short":
            ln = max(span * 0.55, 70 * ms)
        else:                                # legato / slide
            ln = span + (40 * ms if contig else -4 * ms)
        ln = max(ln, 40 * ms)
        if n["vel"]:
            v = n["vel"]
        else:
            mid = vlo + (vhi - vlo) * (0.55 + 0.25 * (level - 1.0))
            if n["accent"]:
                mid = vhi - 2
            v = round(min(vhi, max(vlo, rng.gauss(mid, (vhi - vlo) / 8))))
        # Legato mode is on by default (Argent 114). A legato tag overlaps the
        # NEXT note, so the destination attack still needs legato on — turning
        # it off at that onset makes the hammer a fresh pick. The off key waits
        # until a note that is neither a legato source nor the note one lands
        # on. A phrase with no legato tags does not send it.
        if leg:
            outgoing = n["tag"] in legato_tags
            needs_legato = outgoing or prev_legato
            if needs_legato and legato_on is not True:
                ev.append(dict(time=t, duration=0.02, pitch=leg[0],
                               velocity=leg[2], ks=True))
                legato_on = True
            elif not needs_legato and legato_on is True:
                ev.append(dict(time=t, duration=0.02, pitch=leg[1],
                               velocity=leg[2], ks=True))
                legato_on = False
            prev_legato = outgoing
        if rule == "slide" and slide.get("mode") == "force_string":
            # A force-string slide (Umansky) is this note's articulation; the
            # force-string key has to land at or before it. Into-next slides
            # (Argent) are retimed below, onto the note they slide INTO.
            ev.append(dict(time=t, duration=0.02, pitch=force_string_for(p, instrument),
                           velocity=inst["force"]["vel"], ks=True))
        if ks_name is not None and (ks_name != cur or ks_name in inst["split_keys"]
                                    or inst["mode"] == "momentary"):
            # Velocity-split keys (Argent sustain/pinch/rake on KS 0) are
            # re-sent every time. Other keys are re-sent on every change,
            # including back to the default (Umansky finger, 0): latch vs
            # momentary has no documented default there. A momentary key is
            # held for the whole note.
            ev.append(dict(time=t, duration=ln if inst["mode"] == "momentary" else 0.02,
                           pitch=inst["ks"][ks_name], velocity=ks_vel, ks=True))
            cur = ks_name
        ev.append(dict(time=t, duration=ln, pitch=p, velocity=int(v), tag=n["tag"]))
    # An into-next slide keyswitch (Argent 21) glides INTO the next note. It
    # has to land at or before that note. Placing it at the end of the source
    # (length + 40 ms) put it after the destination.
    played_at = [i for i, e in enumerate(ev) if not e.get("ks")]
    slides = []
    if slide.get("mode") == "into_next":
        for a, b in zip(played_at, played_at[1:]):
            if tags[ev[a]["tag"]][2] == "slide":
                slides.append((b, dict(time=ev[b]["time"], duration=0.02,
                                       pitch=slide["pitch"], velocity=slide["velocity"],
                                       ks=True)))
    for idx, event in sorted(slides, key=lambda pair: -pair[0]):
        ev.insert(idx, event)
    # overlap clamp: a non-legato note must end 3 ms before the next played note
    # (accidental overlap = unwanted slur; same-pitch overlap = 0-length in REAPER)
    played = [e for e in ev if not e.get("ks")]
    for a, b in zip(played, played[1:]):
        if a["tag"] in legato_tags:
            continue
        lim = b["time"] - a["time"] - clamp_ms * ms
        if a["duration"] > lim:
            a["duration"] = max(20 * ms, lim)
    return ev, total


def stats(ev, bpm):
    """Per-tag share, median length (ms) and velocity span. Keep any one tag
    under ~60% of a section."""
    msb = 60000.0 / bpm
    played = [e for e in ev if not e.get("ks")]
    by = {}
    for e in played:
        by.setdefault(e["tag"], []).append(e)
    return {t: dict(n=len(v), share=round(100 * len(v) / len(played)),
                    med_ms=round(sorted(x["duration"] for x in v)[len(v) // 2] * msb),
                    vel=f"{min(x['velocity'] for x in v)}-{max(x['velocity'] for x in v)}")
            for t, v in by.items()}


def to_events(ev, ndigits=5):
    """Strip helper keys -> insert_midi_events 'events' list."""
    return [dict(type="note", time=round(e["time"], ndigits),
                 duration=round(e["duration"], ndigits),
                 pitch=e["pitch"], velocity=e["velocity"]) for e in ev]


def pitch_classes(ev, offset=0):
    """Sounding pitch classes of played notes (apply a measured offset)."""
    return [((e["pitch"] + offset) % 12) for e in ev if not e.get("ks")]
