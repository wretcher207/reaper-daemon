"""Tuning + articulation maps for virtual guitars and basses.

A guitar map says how a riff's intervals become MIDI pitches and how an
articulation becomes a keyswitch. The keyswitch pitches, the sustain/rake/pinch
velocity split, the palm-mute bands and the pitch offsets all live in
`composer.artic` — this module does not keep a second copy.

Sounding pitch is `sent + pitch_offset` (scientific MIDI, A4 = MIDI 69).
Argent's offset is -3 (measured: MIDI 28 sounds C#1 with Transpose at 0).
Umansky's label offset is 0 (MIDI 40 is labelled E1 and measured at 41.2 Hz);
its scientific pitch_offset is -12 so a bass root derived from the guitar's
sounding pitch lands on 37, not on 40. Nolly's 0 is UNVERIFIED (never measured).
Bass `low_string` values below are that derivation, folded into each library's
range. `--low-string` still overrides a single render.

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

# Built from artic.ARGENT_KS so a manual correction lands in one place.
# Sustain KS velocity is 1-116 (NOT the old Hydra note that said 1-115);
# rake is 117-126; pinch is 127.
_KS = artic.ARGENT_KS
KS_NOTES = {
    "sustain": (_KS["sustain"], artic.ARGENT_SUSTAIN_VEL),
    "mute": (_KS["mute"], 64),
    "staccato": (_KS["staccato"], 64),
    "pwr_sustain": (_KS["pc_sustain"], 64),
    "pwr_mute": (_KS["pc_mute"], 64),
    "pwr_staccato": (_KS["pc_staccato"], 64),
    "tremolo": (_KS["tremolo"], 64),
    "choke": (_KS["choke"], 64),
    "tapping": (_KS["tapping"], 64),
    "nat_harmonic": (_KS["nat_harm"], 64),
    "art_harmonic": (_KS["art_harm"], 64),
    "fx": (_KS["fx"], 64),
    "rake": (_KS["sustain"], artic.ARGENT_RAKE_VEL),
    "pinch_harmonic": (_KS["sustain"], artic.ARGENT_PINCH_VEL),
    "slide": (_KS["slide_ks"], 100),
    "legato_on": (_KS["legato_on"], artic.ARGENT_LEGATO_VEL),
    "legato_off": (_KS["legato_off"], artic.ARGENT_LEGATO_VEL),
}

# Pitch of each named slot. Rake and pinch share sustain's pitch (0); the
# velocity in KS_NOTES is what selects them.
SHREDDAGE3_KS = {name: pitch for name, (pitch, _vel) in KS_NOTES.items()}

# Umansky articulation -> (keyswitch pitch, velocity). Finger is 0 and MUST be
# re-sent after another articulation: latch vs momentary has no documented default.
UMANSKY_KS_NOTES = {
    "finger": (artic.UMANSKY_KS["finger"], 100),
    "ghost": (artic.UMANSKY_KS["ghost"], 100),
    "slide": (artic.UMANSKY_KS["slide"], 100),
    "fh_mute": (artic.UMANSKY_KS["fh_mute"], 100),
    "harmonic": (artic.UMANSKY_KS["harmonic"], 100),
    "hammer_pull": (artic.UMANSKY_KS["hammer_pull"], 100),
    "thump": (artic.UMANSKY_KS["thump"], 100),
}


def _bass_root(guitar_midi, bass):
    return artic.matched_bass_root(guitar_midi, bass)


# Guitar roots are the MIDI notes we SEND. The sounded pitch is root + offset.
_ARGENT_E = 28
_ARGENT_CSHARP = 25          # the physical open low string

GUITAR_MAPS = {
    # Shreddage 3.5 Argent, 9-string, low C#. We send E (28). With the measured
    # offset it SOUNDS C#1. The paired Nolly root is derived from that sounding
    # pitch (and folded up into Nolly's E floor), not locked to the same MIDI
    # number. Umansky, which can actually play the same octave, is umansky_b.
    "argent_e": {
        "library": "Shreddage 3.5 Argent (9-string, low C#)",
        "instrument": "argent",
        "engine": "argent",
        "ks_notes": KS_NOTES,
        "low_string": _ARGENT_E,
        "floor": artic.ARGENT_FLOOR,
        "pitch_offset": artic.PITCH_OFFSET["argent"],
        "label_offset": artic.LABEL_OFFSET["argent"],
        "modwheel_mute": False,
        "power_chords": True,
        "legato": True,
        "keyswitches": True,
        "bass_map": "nolly_e",
        "umansky_map": "umansky_b",
    },
    "argent_csharp": {
        "library": "Shreddage 3.5 Argent (9-string, low C#)",
        "instrument": "argent",
        "engine": "argent",
        "ks_notes": KS_NOTES,
        "low_string": _ARGENT_CSHARP,
        "floor": artic.ARGENT_FLOOR,
        "pitch_offset": artic.PITCH_OFFSET["argent"],
        "label_offset": artic.LABEL_OFFSET["argent"],
        "modwheel_mute": False,
        "power_chords": True,
        "legato": True,
        "keyswitches": True,
        # Below C# the notes fall in the keyswitch zone. Retune in Argent's
        # own engine page; this map will not silently drop them.
        "bass_map": "nolly_csharp",
        "umansky_map": "umansky_csharp",
    },
}

BASS_MAPS = {
    # GGD Nolly: plain notes, no keyswitches. pitch_offset 0 is UNVERIFIED.
    # low_string is the root that matches argent_e's SOUNDING pitch, folded
    # up into E0..G4 (the library cannot play the guitar's C#1).
    "nolly_e": {
        "library": "GGD Nolly Bass (Dingwall NG2 6-string)",
        "instrument": "nolly",
        "engine": "plain",
        "low_string": _bass_root(_ARGENT_E, "nolly"),
        "floor": 28,
        "top": 79,
        "pitch_offset": artic.PITCH_OFFSET["nolly"],
        "label_offset": artic.LABEL_OFFSET["nolly"],
        "pitch_offset_unverified": True,
        "modwheel_mute": False,
        "power_chords": False,
        "keyswitches": False,
    },
    "nolly_csharp": {
        "library": "GGD Nolly Bass (Dingwall NG2 6-string)",
        "instrument": "nolly",
        "engine": "plain",
        "low_string": _bass_root(_ARGENT_CSHARP, "nolly"),
        "floor": 28,
        "top": 79,
        "pitch_offset": artic.PITCH_OFFSET["nolly"],
        "label_offset": artic.LABEL_OFFSET["nolly"],
        "pitch_offset_unverified": True,
        "modwheel_mute": False,
        "power_chords": False,
        "keyswitches": False,
    },
    # Submission Audio Umansky. Fingerstyle keyswitches, force-string on slides.
    # low_string 37 sounds the same pitch as Argent MIDI 28.
    "umansky_b": {
        "library": "Submission Audio Umansky Bass",
        "instrument": "umansky",
        "engine": "umansky",
        "ks_notes": UMANSKY_KS_NOTES,
        "low_string": _bass_root(_ARGENT_E, "umansky"),
        "floor": artic.UMANSKY_STD_LOW,
        "top": artic.UMANSKY_PLAY[1],
        "pitch_offset": artic.PITCH_OFFSET["umansky"],
        "label_offset": artic.LABEL_OFFSET["umansky"],
        "modwheel_mute": False,
        "power_chords": False,
        "legato": False,
        "keyswitches": True,
    },
    "umansky_csharp": {
        "library": "Submission Audio Umansky Bass",
        "instrument": "umansky",
        "engine": "umansky",
        "ks_notes": UMANSKY_KS_NOTES,
        "low_string": _bass_root(_ARGENT_CSHARP, "umansky"),
        "floor": artic.UMANSKY_STD_LOW,
        "top": artic.UMANSKY_PLAY[1],
        "pitch_offset": artic.PITCH_OFFSET["umansky"],
        "label_offset": artic.LABEL_OFFSET["umansky"],
        "modwheel_mute": False,
        "power_chords": False,
        "legato": False,
        "keyswitches": True,
    },
}


def get_map(name):
    if name in GUITAR_MAPS:
        return dict(GUITAR_MAPS[name])
    if name in BASS_MAPS:
        return dict(BASS_MAPS[name])
    raise KeyError(f"unknown guitar/bass map: {name!r} "
                   f"(have {sorted(GUITAR_MAPS)} / {sorted(BASS_MAPS)})")
