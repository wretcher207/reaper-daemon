"""Guided setup for a user's own guitar or bass library.

Pure steps an agent calls one at a time (skills/instrument-setup/SKILL.md walks
a user through them). Every function edits a plain dict, so nothing touches
REAPER or the disk until `save`. The live part (finding the sounding pitch) is
composer.measure; `record_pitch` takes its result.

    m = setup.new_map("my-strat", "guitar", "Ample Guitar SC", template="keyswitched")
    setup.set_range(m, 40, 86)
    setup.record_pitch(m, sent=52, analysis=measure.analyze(wav))
    setup.add_keyswitch(m, "sustain", 24, slot="sustain")
    setup.add_keyswitch(m, "mute", 25, slot="mute")
    setup.add_articulation(m, "sus", "sustain", "ring", (82, 112))
    print(setup.validate(m))          # [] when it is ready
    setup.save(m)                     # instruments/maps/user/my-strat.json
    events, info = setup.test_render(m)
"""
import copy
import json
import os
import re

from composer import artic, measure
from . import maps
from .perform import perform
from .riffs import make_spec

# The riff engine's articulation slots a keyswitch can serve (perform.py).
GUITAR_SLOTS = ("sustain", "mute", "staccato", "pwr_sustain", "pwr_mute",
                "pwr_staccato", "tremolo", "choke", "tapping", "nat_harmonic",
                "art_harmonic", "fx", "rake", "pinch_harmonic", "slide",
                "legato_on", "legato_off")
BASS_SLOTS = ("finger", "ghost", "slide", "fh_mute", "harmonic", "hammer_pull", "thump")
TEMPLATES = ("plain", "keyswitched")
TEST_BAR = {"guitar": "o_______x.x.5___", "bass": "o_______x.x.x___"}


def new_map(name, role, library, template="plain"):
    """A new map dict from the shipped plain-guitar / plain-bass file.

    template "keyswitched" starts the same but expects keyswitches: add them
    with add_keyswitch and point the tags at them with add_articulation.
    """
    if role not in ("guitar", "bass"):
        raise ValueError("role must be 'guitar' or 'bass'")
    if template not in TEMPLATES:
        raise ValueError(f"template must be one of {', '.join(TEMPLATES)}")
    m = copy.deepcopy(artic.read_map_file(artic.MAPS_DIR / f"plain-{role}.json"))
    m.update(name=name, library=library, notes=[], sources=[],
             pitch_offset_unverified=True)
    m["riff_maps"] = {name: {"bass_map": "plain-bass"} if role == "guitar" else {}}
    if template == "keyswitched":
        m.update(keyswitch_mode="latch", keyswitch_velocity=100, riff_slots={})
    return m


def set_range(m, low, high):
    """Lowest and highest playable MIDI notes (what the library SENDS)."""
    m["range"] = [int(low), int(high)]
    if m.get("root") is not None and not low <= m["root"] <= high:
        m["root"] = int(low)
    return m


def set_root(m, root):
    """The riff root (the MIDI note the riff's `x`/`o` cells send)."""
    m["root"] = int(root)
    return m


def set_strings(m, opens):
    """Open strings, low to high, as MIDI notes the library sends."""
    m["strings"] = [[measure.NAMES[int(p) % 12], int(p)] for p in opens]
    return m


def record_pitch(m, *, sent, sounding=None, analysis=None, label_midi=None, note=None):
    """Store a measured pitch offset.

    `sounding` is the scientific MIDI the probe heard (a float is fine), or pass
    `analysis` (composer.measure.analyze's result) and the lowest strong peak is
    used. `label_midi`: the scientific MIDI of the library's OWN label for the
    sent key (e.g. Kontakt says "E1" = 28), to record label_offset too.
    """
    if sounding is None:
        if analysis is None:
            raise ValueError("pass sounding= or analysis=")
        sounding = measure.fundamental(analysis)
        if sounding is None:
            raise ValueError("the capture has no pitch (silent?); re-probe")
    m["pitch_offset"] = measure.offset(int(sent), sounding)
    m["pitch_offset_unverified"] = False
    if label_midi is not None:
        m["label_offset"] = round(sounding) - int(label_midi)
    m.setdefault("notes", []).append(
        note or f"MEASURED: MIDI {sent} sounded {measure.name(sounding)} "
                f"(pitch_offset {m['pitch_offset']}).")
    return m


def add_keyswitch(m, name, note, *, velocity=None, slot=None):
    """A keyswitch: name -> MIDI note. `slot` says which riff-engine
    articulation it serves (GUITAR_SLOTS / BASS_SLOTS)."""
    m.setdefault("keyswitches", {})[name] = int(note)
    if velocity is not None:
        m.setdefault("keyswitch_velocities", {})[name] = int(velocity)
    if slot is not None:
        m.setdefault("riff_slots", {})[slot] = name
    return m


def add_split(m, key, name, low, high, send, *, slot=None):
    """One articulation selected by the keyswitch's own velocity (Argent:
    key 0 at 1-116 sustain, 117-126 rake, 127 pinch)."""
    parts = m.setdefault("velocity_splits", {}).setdefault(key, [])
    parts[:] = [p for p in parts if p["name"] != name]
    parts.append({"name": name, "range": [int(low), int(high)], "send": int(send)})
    parts.sort(key=lambda p: p["range"][0])
    if slot is not None:
        m.setdefault("riff_slots", {})[slot] = name
    return m


def add_articulation(m, tag, key, length, band, *, velocity=None):
    """A token-DSL tag: which keyswitch (or None), the length rule
    (full/ring/short/legato/slide) and the played-velocity band."""
    t = {"key": key, "length": length, "band": [int(band[0]), int(band[1])]}
    if velocity is not None:
        t["velocity"] = int(velocity)
    m.setdefault("tags", {})[tag] = t
    return m


def set_palm_mute(m, key, bands, *, tag_depth=None, length="full"):
    """Palm-mute layers chosen by the played note's velocity:
    bands {depth: (lo, hi)}, 1 = most muted."""
    bands = {str(int(d)): [int(b[0]), int(b[1])] for d, b in bands.items()}
    m["palm_mute"] = {"key": key, "bands": bands, "length": length,
                      "tag_depth": int(tag_depth or max(int(d) for d in bands))}
    return m


def set_legato(m, on, off, *, velocity=None):
    """Legato on/off keyswitch names (they must be added as keyswitches too)."""
    m["legato"] = {"on": on, "off": off}
    if velocity is not None:
        m["legato"]["velocity"] = int(velocity)
    for slot, key in (("legato_on", on), ("legato_off", off)):
        m.setdefault("riff_slots", {})[slot] = key
    return m


def set_slide(m, mode, *, key=None, velocity=None):
    """mode "into_next": a keyswitch that slides into the next note (Argent).
    mode "force_string": a slide articulation plus a force-string key (Umansky,
    see set_force_string). None turns slides off."""
    if mode is None:
        m["slide"] = None
        return m
    m["slide"] = {"mode": mode, "key": key}
    if velocity is not None:
        m["slide"]["velocity"] = int(velocity)
    return m


def set_force_string(m, keys, *, velocity=None):
    """Force-string keyswitches by string name, e.g. {"E": 126, "A": 125}."""
    m["force_string"] = {"keys": {k: int(v) for k, v in keys.items()}}
    if velocity is not None:
        m["force_string"]["velocity"] = int(velocity)
    return m


def set_keyswitch_mode(m, mode):
    """"latch" (a key stays selected) or "momentary" (held for the note)."""
    m["keyswitch_mode"] = mode
    return m


def add_note(m, text, *, source=False):
    m.setdefault("sources" if source else "notes", []).append(text)
    return m


def _midi(v):
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 127


def validate(m):
    """Every problem with the map, as plain sentences ([] = ready to save)."""
    out = []
    p = out.append
    name = m.get("name")
    if not isinstance(name, str) or not re.match(r"^[a-z0-9][a-z0-9_-]{0,40}$", name):
        p("name: lowercase letters, digits, - or _ (max 41 characters)")
    role = m.get("role")
    if role not in ("guitar", "bass"):
        p("role must be 'guitar' or 'bass'")
    if not isinstance(m.get("library"), str) or not m["library"].strip():
        p("library: say which sample library this is")
    rng = m.get("range")
    if not (isinstance(rng, list) and len(rng) == 2 and all(_midi(x) for x in rng)
            and rng[0] < rng[1]):
        p("range must be [lowest, highest] MIDI notes, lowest first")
        rng = None
    for k in ("pitch_offset", "label_offset"):
        v = m.get(k, 0)
        if not isinstance(v, int) or not -48 <= v <= 48:
            p(f"{k} must be a whole number of semitones (-48..48)")
    if m.get("root") is None and not m.get("root_match"):
        p("root: set the riff root (set_root)")
    elif m.get("root") is not None and rng and not rng[0] <= m["root"] <= rng[1]:
        p(f"root {m['root']} is outside the playable range {rng[0]}..{rng[1]}")
    if m.get("root_match") and m["root_match"] not in artic.map_names():
        p(f"root_match {m['root_match']!r} is not an instrument map")
    ks = m.get("keyswitches") or {}
    by_note = {}
    for k, v in ks.items():
        if not _midi(v):
            p(f"keyswitch {k!r}: {v!r} is not a MIDI note 0-127")
            continue
        by_note.setdefault(v, []).append(k)
        if rng and rng[0] <= v <= rng[1]:
            p(f"keyswitch {k!r} ({v}) is inside the playable range {rng[0]}..{rng[1]}: "
              "it would sound as a note. Move it or narrow the range")
    for v, names in by_note.items():
        if len(names) > 1:
            p(f"keyswitches {', '.join(names)} share note {v}; use add_split for "
              "articulations chosen by keyswitch velocity")
    if m.get("keyswitch_mode", "latch") not in ("latch", "momentary"):
        p("keyswitch_mode must be 'latch' or 'momentary'")
    refs = set(ks)
    for base, parts in (m.get("velocity_splits") or {}).items():
        if base not in ks:
            p(f"velocity split on {base!r}, which is not a keyswitch")
        prev_hi = 0
        for part in parts:
            lo, hi = part.get("range", [0, 0])
            if not (1 <= lo <= hi <= 127) or lo <= prev_hi:
                p(f"velocity split {part.get('name')!r} on {base!r}: ranges must be "
                  "1-127, low to high, not overlapping")
            elif not lo <= part.get("send", 0) <= hi:
                p(f"velocity split {part.get('name')!r}: send must be inside {lo}-{hi}")
            prev_hi = max(prev_hi, hi)
            refs.add(part.get("name"))
    for tag, t in (m.get("tags") or {}).items():
        if not re.match(r"^[a-z]+[0-9]?$", tag) or tag == "r":
            p(f"tag {tag!r}: lowercase letters with at most one trailing digit, not 'r'")
        if t.get("key") is not None and t["key"] not in refs:
            p(f"tag {tag!r} uses keyswitch {t['key']!r}, which does not exist")
        if t.get("length") not in artic.LENGTH_RULES:
            p(f"tag {tag!r}: length must be one of {', '.join(artic.LENGTH_RULES)}")
        b = t.get("band")
        if not (isinstance(b, list) and len(b) == 2 and 1 <= b[0] <= b[1] <= 127):
            p(f"tag {tag!r}: band must be [low, high] velocities 1-127")
    if not m.get("tags"):
        p("tags: add at least one articulation (add_articulation)")
    pm = m.get("palm_mute")
    if pm:
        if pm.get("key") not in refs:
            p(f"palm_mute uses keyswitch {pm.get('key')!r}, which does not exist")
        bands = sorted((int(d), b) for d, b in (pm.get("bands") or {}).items())
        prev_hi = 0
        for d, (lo, hi) in bands:
            if not (1 <= lo <= hi <= 127) or lo <= prev_hi:
                p(f"palm_mute band {d}: bands must be 1-127, depth 1 lowest, "
                  "not overlapping")
            prev_hi = hi
        if not bands:
            p("palm_mute needs at least one band")
    leg = m.get("legato")
    if leg:
        for k in ("on", "off"):
            if leg.get(k) not in ks:
                p(f"legato {k} key {leg.get(k)!r} is not a keyswitch")
    slide = m.get("slide")
    if slide:
        if slide.get("mode") not in ("into_next", "force_string"):
            p("slide mode must be 'into_next' or 'force_string'")
        if slide.get("mode") == "into_next" and slide.get("key") not in ks:
            p(f"slide key {slide.get('key')!r} is not a keyswitch")
        if slide.get("mode") == "force_string" and not m.get("force_string"):
            p("a force_string slide needs set_force_string")
    strings = m.get("strings") or []
    for s in strings:
        if not (isinstance(s, list) and len(s) == 2 and _midi(s[1])):
            p(f"string {s!r}: use [name, MIDI note]")
        elif rng and not rng[0] <= s[1] <= rng[1]:
            p(f"open string {s[0]} ({s[1]}) is outside the playable range")
    if [s[1] for s in strings if isinstance(s, list)] != sorted(
            s[1] for s in strings if isinstance(s, list)):
        p("strings must run low to high")
    fs = m.get("force_string")
    if fs:
        names = {s[0] for s in strings if isinstance(s, list)}
        for k, v in (fs.get("keys") or {}).items():
            if names and k not in names:
                p(f"force-string key {k!r} names no string in 'strings'")
            if not _midi(v) or (rng and rng[0] <= v <= rng[1]):
                p(f"force-string key {k!r} ({v}) must be a MIDI note outside the range")
    slots = GUITAR_SLOTS if role == "guitar" else BASS_SLOTS
    for slot, key in (m.get("riff_slots") or {}).items():
        if slot not in slots:
            p(f"riff slot {slot!r} is not one of {', '.join(slots)}")
        if key not in refs:
            p(f"riff slot {slot!r} uses keyswitch {key!r}, which does not exist")
    for rm, over in (m.get("riff_maps") or {}).items():
        low = over.get("low_string")
        if isinstance(low, int) and rng and not rng[0] <= low <= rng[1]:
            p(f"riff map {rm!r}: low_string {low} is outside the range")
    if not out:
        try:
            maps.maps_from(name, artic.resolve(m), ref=m)
        except (KeyError, ValueError, TypeError) as exc:
            p(f"the writers cannot load it: {exc}")
    return out


def save(m, *, user_dir=None, overwrite=False):
    """Validate and write instruments/maps/user/<name>.json. Returns the path.
    A user map with a shipped map's name replaces it for every writer."""
    problems = validate(m)
    if problems:
        raise ValueError("map is not ready:\n  " + "\n  ".join(problems))
    d = str(user_dir or artic.USER_MAPS_DIR)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{m['name']}.json")
    if os.path.exists(path) and not overwrite:
        raise ValueError(f"{path} exists; pass overwrite=True to replace it")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return path


def test_render(m, bars=None, *, seed=1, tempo=120, key=None, chords=None):
    """Render a riff (default: one bar) on the map, offline. -> (events, info).
    Write it with guitargen.write_smf and insert it for the live listen."""
    name = maps.register(dict(m))[0]
    spec = make_spec(list(bars or [TEST_BAR[m["role"]]]), name, tempo=tempo,
                     key=key, chords=chords)
    return perform(spec, name, seed=seed, is_bass=m["role"] == "bass")
