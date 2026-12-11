import json
from pathlib import Path

DRUMGEN_DIR = Path(__file__).resolve().parent.parent
_CATALOG = DRUMGEN_DIR / "catalog"
# User overlay: discovered / hand-added maps live here (gitignored), one JSON
# file per map. They merge ON TOP of the built-in catalog/maps.json, so a user
# can add a kit without touching a tracked file (and a `git pull` never
# clobbers it). Keys (map names) in the overlay win on collision.
_OVERLAY = DRUMGEN_DIR / "maps"

ROLE_KEYS = [
    "KICK_R", "KICK_L", "SNARE", "SNARE_FLAM", "SNARE_RIM", "SNARE_GHOST",
    "TOM_1", "TOM_2", "TOM_3", "TOM_4",
    "HH_CLOSED_TIP", "HH_CLOSED_EDGE", "HH_OPEN_1", "HH_OPEN_2", "HH_OPEN_3", "HH_PEDAL",
    "RIDE_TIP", "RIDE_BELL", "RIDE_CRASH",
    "CRASH_L", "CRASH_R", "BIG_CRASH",
    "CHINA_L", "CHINA_R", "STACK",
    "SPLASH_L", "SPLASH_R", "BELL",
]

# Hand percussion and electronic voices. OPTIONAL: a map carries them only when
# its note is known (GM Standard: General MIDI Level 1 percussion keys 37 side
# stick, 39 hand clap, 54 tambourine, 56 cowbell, 70 maracas). They have no
# fallback, so on a kit without them groovekit drops the hits and warns.
OPTIONAL_ROLE_KEYS = ["CLAP", "SIDE_STICK", "TAMBOURINE", "SHAKER", "COWBELL"]


def load_maps():
    """Return all available drum-kit maps: built-in catalog + user overlay.

    The overlay (skills/drum-apparatus/maps/*.json) wins on name collision,
    so discovered/added kits override built-ins of the same name. Built-in
    maps.json is the source of truth for the shipped kits and is never
    written to by tooling.
    """
    maps = {}
    built_in = _CATALOG / "maps.json"
    if built_in.is_file():
        data = json.loads(built_in.read_text())
        if isinstance(data, dict):
            maps.update(data)
    if _OVERLAY.is_dir():
        for p in sorted(_OVERLAY.glob("*.json")):
            try:
                d = json.loads(p.read_text())
            except Exception:
                continue
            if isinstance(d, dict):
                # A single map file may be either {name: {role:pitch}} or a
                # bare {role:pitch} (named after the file stem).
                if len(d) == 1 and isinstance(next(iter(d.values())), dict):
                    maps.update(d)
                else:
                    maps[p.stem] = d
    return maps


# Fallbacks for roles a sparse map does not carry: try each candidate in
# order. Consumed two ways: mapdetect fills a discovered map by trying each
# candidate against the directly-matched roles, and groovekit's renderer
# walks a single-parent chain built from the FIRST candidate of each list.
ROLE_FALLBACKS = {
    "KICK_L":          ["KICK_R"],
    "SNARE_FLAM":      ["SNARE"],
    "SNARE_GHOST":     ["SNARE"],
    "SNARE_RIM":       ["SNARE"],
    "HH_CLOSED_EDGE":  ["HH_CLOSED_TIP"],
    "HH_OPEN_2":       ["HH_OPEN_1"],
    "HH_OPEN_3":       ["HH_OPEN_1"],
    "HH_PEDAL":        ["HH_CLOSED_TIP"],
    "RIDE_CRASH":      ["RIDE_TIP", "RIDE_BELL"],
    "RIDE_BELL":       ["RIDE_TIP"],
    "BIG_CRASH":       ["CRASH_R", "CRASH_L"],
    "CRASH_L":         ["CRASH_R"],
    "CHINA_L":         ["CHINA_R"],
    "SPLASH_L":        ["SPLASH_R"],
    "TOM_2":           ["TOM_1"],
    "TOM_3":           ["TOM_2", "TOM_1"],
    "TOM_4":           ["TOM_3", "TOM_2", "TOM_1"],
    "BELL":            ["RIDE_BELL"],
    "STACK":           ["CHINA_R", "CRASH_R"],
    # Choke articulations (hit-and-grab) are OPTIONAL roles — not in
    # ROLE_KEYS, so maps aren't required to have them. A map without choke
    # notes (GM, ...) degrades to the open cymbal instead of dropping the
    # hit.
    "CHINA_CHOKE":     ["CHINA_R"],
    "CRASH_CHOKE":     ["CRASH_R"],
    "SPLASH_CHOKE":    ["SPLASH_R"],
}


def load_grooves():
    return json.loads((_CATALOG / "grooves.json").read_text(encoding="utf-8"))


# grooves.json holds two kinds of entry, both {category, name, ...}:
#   legacy  the metal vocabulary: "kick"/"snare" step strings (K k S - ...) and
#           an optional "cymbal" accent lane, 16 cells per 4/4 bar. Transcribed
#           into the DSL by hand.
#   lanes   every other genre: "lanes" {DSL lane: DSL cells}, "grid" (cells per
#           bar), "meter" ("N/D"), "dynamic" (pp-fff), "tempo" [lo, hi]
#           quarter-note BPM, and optional "swing" (50-75 or "shuffle"),
#           "swing_unit" (8|16), "timing" (human|quantized|laidback).
#           groove_dsl() turns one into a ready DSL section.
GENRE_FAMILIES = ("ROCK / POP / INDIE", "FUNK / SOUL / R&B",
                  "ELECTRONIC / HIP-HOP", "JAZZ / BLUES / COUNTRY")


def groove_dsl(groove, tempo=None, bars=None, map_name=None):
    """A lanes-style catalog groove as DSL text, ready for groovekit.build.

    tempo defaults to the middle of the groove's range; bars to the length of
    its pattern (1 or 2); map_name adds an @map line.
    """
    if "lanes" not in groove:
        raise ValueError(f"{groove.get('name')!r} is a legacy step-string groove; "
                         "transcribe it into the DSL by hand")
    lo, hi = groove["tempo"]
    grid = groove["grid"]
    pattern_bars = max(len(c) for c in groove["lanes"].values()) // grid
    lines = [f"@tempo {int(tempo or round((lo + hi) / 2))}"]
    if map_name:
        lines.append(f"@map {map_name}")
    lines.append(f"@meter {groove['meter']}")
    if groove.get("swing") not in (None, 50):
        lines.append(f"@swing {groove['swing']} {groove.get('swing_unit', 8)}")
    if groove.get("timing"):
        lines.append(f"@timing {groove['timing']}")
    lines.append(f"[{groove['name']}] bars={bars or pattern_bars} "
                 f"feel={groove['dynamic']}")
    lines.append(f"grid {grid}")
    for lane, cells in groove["lanes"].items():
        lines.append(f"{lane} | {cells} |")
    return "\n".join(lines) + "\n"
