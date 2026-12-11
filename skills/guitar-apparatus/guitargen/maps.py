"""Tuning + articulation maps for virtual guitars and basses.

A guitar map says how a riff's intervals become MIDI pitches and how an
articulation becomes a keyswitch. Every map is built from an instrument file in
`instruments/maps/` (user files in `instruments/maps/user/` win by name), loaded
through `composer.artic`; this module keeps no second copy of any table.

One instrument file can define several riff maps under "riff_maps" (argent.json
has argent_e and argent_csharp: same library, different low string). A file
without "riff_maps" gives one map named after the file.

Sounding pitch is `sent + pitch_offset` (scientific MIDI, A4 = MIDI 69).
Argent's offset is -3 (measured: MIDI 28 sounds C#1 with Transpose at 0).
Umansky's label offset is 0 (MIDI 40 is labelled E1 and measured at 41.2 Hz);
its scientific pitch_offset is -12 so a bass root derived from the guitar's
sounding pitch lands on 37, not on 40. Nolly's 0 is UNVERIFIED (never measured).
A bass `low_string` written as {"match": "argent", "guitar_root": 28} is that
derivation, folded into the library's range. `--low-string` still overrides a
single render.

THE RANGE KNOB: Argent's playable floor is MIDI 25. MIDI 24 is the thrash
keyswitch. `low_string` is the riff root we SEND, not the sounded pitch.
"""
import sys
from pathlib import Path

_COMPOSER = Path(__file__).resolve().parents[2] / "composing-workflow"
if str(_COMPOSER) not in sys.path:
    sys.path.insert(0, str(_COMPOSER))

from composer import artic  # noqa: E402

MODWHEEL = 1  # CC1. Argent mutes via the Mute keyswitch, not the mod wheel.


def _engine(inst):
    if not inst["ks"]:
        return "plain"
    return "keyswitch_bass" if inst["role"] == "bass" else "keyswitch"


def _low_string(value, lib):
    if isinstance(value, dict):
        return artic.matched_bass_root(int(value["guitar_root"]), lib,
                                       guitar=value["match"])
    return int(value)


def maps_from(lib, inst, ref=None):
    """{riff map name: map dict} for one resolved instrument file. `ref` is
    what composer.artic is handed for this instrument (its name, or the raw
    dict of a file loaded from a path)."""
    ref = lib if ref is None else ref
    raw = inst["raw"]
    ks_notes = {slot: artic.ks_note(inst, key)
                for slot, key in (raw.get("riff_slots") or {}).items()} if inst["ks"] else {}
    slide = inst["slide"] or {}
    base = {
        "library": raw.get("library", lib),
        "instrument": ref,
        "role": raw["role"],
        "engine": _engine(inst),
        "floor": inst["range"][0],
        "top": inst["range"][1],
        "pitch_offset": inst["pitch_offset"],
        "label_offset": inst["label_offset"],
        "modwheel_mute": bool(raw.get("modwheel_mute")),
        "power_chords": "pwr_sustain" in ks_notes,
        "legato": inst["legato"] is not None,
        "keyswitches": bool(ks_notes),
        "keyswitch_mode": inst["mode"],
        "slide_mode": slide.get("mode"),
        "strings": [p for _n, p in inst["strings"]],
        "frets": int(raw.get("frets", 22)),
    }
    if inst["unverified"]:
        base["pitch_offset_unverified"] = True
    if ks_notes:
        base["ks_notes"] = ks_notes
    if inst["force"]:
        base["force_vel"] = inst["force"]["vel"]
    out = {}
    for name, over in (raw.get("riff_maps") or {lib: {}}).items():
        m = dict(base)
        m.update({k: v for k, v in over.items() if k != "low_string"})
        m["low_string"] = (_low_string(over["low_string"], ref) if "low_string" in over
                           else artic.default_root(ref))
        out[name] = m
    return out


def load_all(maps_dir=None, user_dir=None):
    """(GUITAR_MAPS, BASS_MAPS) from every instrument file, user files last."""
    guitar, bass = {}, {}
    for lib in artic.map_names(maps_dir, user_dir):
        inst = artic.resolve(artic.load_map(lib, maps_dir, user_dir))
        for name, m in maps_from(lib, inst).items():
            (bass if m["role"] == "bass" else guitar)[name] = m
    return guitar, bass


GUITAR_MAPS, BASS_MAPS = load_all()

# The old names. Built from argent.json / umansky.json so a manual correction
# lands in one place. Sustain KS velocity is 1-116 (NOT the old Hydra note that
# said 1-115); rake is 117-126; pinch is 127.
KS_NOTES = GUITAR_MAPS["argent_e"]["ks_notes"]
# Pitch of each named slot. Rake and pinch share sustain's pitch (0); the
# velocity in KS_NOTES is what selects them.
SHREDDAGE3_KS = {name: pitch for name, (pitch, _vel) in KS_NOTES.items()}
# Umansky articulation -> (keyswitch pitch, velocity). Finger is 0 and MUST be
# re-sent after another articulation: latch vs momentary has no documented default.
UMANSKY_KS_NOTES = BASS_MAPS["umansky_b"]["ks_notes"]


def register(raw):
    """Add one instrument map dict (not saved anywhere) to GUITAR_MAPS /
    BASS_MAPS for this process. Returns its riff map names."""
    names = []
    for name, m in maps_from(raw["name"], artic.resolve(raw), ref=raw).items():
        (BASS_MAPS if m["role"] == "bass" else GUITAR_MAPS)[name] = m
        names.append(name)
    return names


def register_file(path):
    """Load one instrument file from any path (for --instrument-map x.json).
    Returns its riff map names."""
    return register(dict(artic.read_map_file(path)))


def resolve_name(name):
    """A riff map name, an instrument file name, or a path to a .json file ->
    the riff map name to render with (a file's first riff map)."""
    if name in GUITAR_MAPS or name in BASS_MAPS:
        return name
    if name.endswith(".json") or Path(name).is_file():
        return register_file(name)[0]
    first = next(iter(maps_from(name, artic.instrument_spec(name))))
    return first


def get_map(name):
    if name in GUITAR_MAPS:
        return dict(GUITAR_MAPS[name])
    if name in BASS_MAPS:
        return dict(BASS_MAPS[name])
    raise KeyError(f"unknown guitar/bass map: {name!r} "
                   f"(have {sorted(GUITAR_MAPS)} / {sorted(BASS_MAPS)})")
