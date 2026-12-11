"""Instrument map files, guided setup, keys, chord charts and voicings."""
import hashlib
import json
import shutil

import pytest

from composer import artic
from guitargen import harmony, maps, riffs, setup
from guitargen.perform import perform
from guitargen.smf import parse_smf


def _played(events, ks=()):
    return sorted((e for e in events if e["type"] == "note" and e["pitch"] not in ks),
                  key=lambda e: (e["tick"], e["pitch"]))


# ---- byte-identical owner output --------------------------------------------
# Digest of the owner's renders taken on the code BEFORE the map files existed
# (commit 7bb102f): shredgen SMF bytes for the demo/dropcs/probe riffs on
# Argent, Nolly and Umansky, plus artic.render event lists. Under the metal
# style the instrument files must reproduce them exactly.
OWNER_DIGEST = "58047a460c59acc5237dd67e161b2fafd179df87ae5f1bd18b264e8fcb1361b8"
_SHRED = [
    ["--riff", "demo", "--part", "guitar", "--seed", "101"],
    ["--riff", "demo", "--part", "guitar", "--seed", "202", "--tempo", "188"],
    ["--riff", "demo", "--part", "bass", "--seed", "303"],
    ["--riff", "demo", "--part", "bass", "--seed", "303", "--bass-map", "umansky_b"],
    ["--riff", "dropcs", "--part", "guitar", "--map", "argent_csharp", "--seed", "7"],
    ["--riff", "dropcs", "--part", "bass", "--map", "argent_csharp", "--seed", "7",
     "--bass-map", "umansky_csharp"],
    ["--riff", "probe", "--part", "guitar", "--seed", "1"],
]
_ARTIC = [
    ("3pc! 2pm4 1pm2 3pcm!:F 2pm4 1st 4lr:G", "argent", dict(swing=0.6, seed=7, root=28)),
    ("1pc 1pc 2pc 4lg 4sus:F 4pm", "argent", dict(jitter_ms=8, seed=3)),
    ("4sus 4ph 4rk 4sus 4sl 4sus:G 2trem 2chk 2tap:A 2tap:B", "argent", {}),
    ("4f 4gh 8sl 4hp 4hp:F 4hm 4th", "umansky", dict(root=37)),
]


def _owner_digest(tmp_path):
    import shredgen
    h = hashlib.sha256()
    for i, a in enumerate(_SHRED):
        out = tmp_path / f"{i}.mid"
        assert shredgen.main(a + ["--out", str(out)]) == 0
        h.update(out.read_bytes())
    for text, inst, kw in _ARTIC:
        ev, n = artic.render(text, instrument=inst, bpm=140, **kw)
        h.update(json.dumps([ev, n], sort_keys=True).encode())
    return h.hexdigest()


def test_owner_renders_are_byte_identical_under_metal(tmp_path, monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    assert _owner_digest(tmp_path) == OWNER_DIGEST


def test_neutral_style_changes_velocity_only(monkeypatch):
    spec = riffs.demo_guitar_spec()
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    metal, _ = perform(spec, "argent_e", seed=101)
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    neutral, _ = perform(spec, "argent_e", seed=101)
    strip = [[(e["tick"], e["pitch"], e["dur"]) for e in ev] for ev in (metal, neutral)]
    assert strip[0] == strip[1]
    assert [e["vel"] for e in metal] != [e["vel"] for e in neutral]


# ---- loading ------------------------------------------------------------------

def test_shipped_maps_load_and_keep_their_names():
    assert {"argent", "umansky", "nolly", "plain-guitar", "plain-bass"} <= set(
        artic.map_names())
    assert {"argent_e", "argent_csharp", "plain-guitar"} <= set(maps.GUITAR_MAPS)
    assert {"nolly_e", "nolly_csharp", "umansky_b", "umansky_csharp",
            "plain-bass"} <= set(maps.BASS_MAPS)
    assert artic.GTAGS["ph"] == ("sustain", 127, "ring", (127, 127))
    assert artic.BTAGS["gh"] == ("ghost", "short", (40, 70))
    assert maps.get_map("plain-guitar")["keyswitches"] is False
    assert maps.get_map("plain-guitar")["bass_map"] == "plain-bass"


def test_user_map_wins_over_shipped_by_name(tmp_path):
    shipped, user = tmp_path / "maps", tmp_path / "maps" / "user"
    user.mkdir(parents=True)
    for name in ("argent", "nolly", "umansky"):
        shutil.copy(artic.MAPS_DIR / f"{name}.json", shipped / f"{name}.json")
    mine = json.loads((artic.MAPS_DIR / "argent.json").read_text(encoding="utf-8"))
    mine["pitch_offset"] = -5
    (user / "argent.json").write_text(json.dumps(mine), encoding="utf-8")
    assert artic.load_map("argent", shipped, user)["pitch_offset"] == -5
    assert artic.load_map("nolly", shipped, user)["pitch_offset"] == 0
    guitar, _bass = maps.load_all(shipped, user)
    assert guitar["argent_e"]["pitch_offset"] == -5
    with pytest.raises(ValueError, match="unknown instrument"):
        artic.load_map("nope", shipped, user)


def test_instrument_map_path_flag_renders_a_file_anywhere(tmp_path):
    import shredgen
    m = setup.new_map("tmp-ukulele-ish", "guitar", "test guitar")
    path = tmp_path / "x.json"
    path.write_text(json.dumps(m), encoding="utf-8")
    out = tmp_path / "x.mid"
    assert shredgen.main(["--riff", "demo", "--instrument-map", str(path),
                          "--out", str(out)]) == 0
    notes = parse_smf(out.read_bytes())["notes"]
    assert notes and min(n["pitch"] for n in notes) >= 40   # no keyswitch zone


def test_plain_guitar_writes_power_chords_out():
    spec = riffs.make_spec(["E_______x.x.x.x."], "plain-guitar", timing_sigma=0.0)
    ev, _ = perform(spec, "plain-guitar", seed=1)
    first = [e["pitch"] for e in ev if e["tick"] < 60]
    assert first == [40, 47, 52]                     # root, 5th, octave
    assert min(e["pitch"] for e in ev) >= 40


# ---- validation and setup ---------------------------------------------------

def _keyswitched():
    m = setup.new_map("my-gtr", "guitar", "Test Library", template="keyswitched")
    setup.set_range(m, 36, 84)
    setup.set_root(m, 40)
    setup.add_keyswitch(m, "sustain", 24, slot="sustain")
    setup.add_keyswitch(m, "mute", 25, slot="mute")
    setup.add_keyswitch(m, "power", 26, slot="pwr_sustain")
    setup.add_split(m, "sustain", "sustain", 1, 100, 64)
    setup.add_split(m, "sustain", "pinch", 101, 127, 127, slot="pinch_harmonic")
    setup.set_palm_mute(m, "mute", {1: (30, 70), 2: (72, 120)})
    setup.add_articulation(m, "sus", "sustain", "ring", (80, 110))
    setup.add_articulation(m, "ph", "pinch", "ring", (100, 120))
    return m


def test_setup_builds_validates_saves_and_renders(tmp_path):
    m = _keyswitched()
    setup.record_pitch(m, sent=40, analysis={"peaks": [(73.4, 37.02, "C#2", 1.0)]})
    assert m["pitch_offset"] == -3 and m["pitch_offset_unverified"] is False
    assert setup.validate(m) == []
    path = setup.save(m, user_dir=tmp_path)
    assert json.loads(open(path, encoding="utf-8").read())["keyswitches"]["mute"] == 25
    with pytest.raises(ValueError, match="exists"):
        setup.save(m, user_dir=tmp_path)
    events, info = setup.test_render(m)
    ks = [e for e in events if e["pitch"] < 36]
    played = [e for e in events if e["pitch"] >= 36]
    assert {25, 26} <= {e["pitch"] for e in ks}       # mute chugs, power-chord root
    assert played and all(36 <= e["pitch"] <= 84 for e in played)
    assert info["map"] == "my-gtr"
    ev, _ = artic.render("8sus 4ph 4pm1", instrument=m, bpm=120)
    assert [(e["pitch"], e["velocity"]) for e in ev if e.get("ks")] == [
        (24, 64), (24, 127), (25, 100)]


@pytest.mark.parametrize("change, message", [
    (lambda m: setup.add_keyswitch(m, "bad", 50), "inside the playable range"),
    (lambda m: setup.add_keyswitch(m, "dup", 25), "share note 25"),
    (lambda m: setup.add_articulation(m, "xx", "nothing", "ring", (1, 2)),
     "does not exist"),
    (lambda m: setup.add_articulation(m, "yy", "sustain", "forever", (1, 2)),
     "length must be"),
    (lambda m: setup.add_split(m, "sustain", "rake", 90, 110, 100), "not overlapping"),
    (lambda m: setup.set_range(m, 80, 40), "lowest first"),
    (lambda m: setup.set_palm_mute(m, "mute", {1: (60, 90), 2: (80, 100)}),
     "not overlapping"),
    (lambda m: setup.add_keyswitch(m, "x", 3, slot="warp_drive"), "riff slot"),
    (lambda m: setup.set_legato(m, "on", "off"), "legato on key"),
])
def test_validation_names_the_problem(change, message):
    m = _keyswitched()
    change(m)
    problems = setup.validate(m)
    assert any(message in p for p in problems), problems
    with pytest.raises(ValueError, match="not ready"):
        setup.save(m, user_dir="unused")


def test_plain_template_is_valid_as_is():
    for role in ("guitar", "bass"):
        assert setup.validate(setup.new_map(f"t-{role}", role, "x")) == []


# ---- keys -----------------------------------------------------------------------

def test_parse_key_modes_and_spellings():
    assert artic.parse_key("A minor")[:2] == (9, "minor")
    assert artic.parse_key("F# harmonic minor")[2] == (0, 2, 3, 5, 7, 8, 11)
    assert artic.parse_key("Bb")[:2] == (10, "major")
    assert artic.parse_key("em")[:2] == (4, "minor")
    assert artic.parse_key("D dorian")[2][5] == 9
    with pytest.raises(ValueError, match="bad mode"):
        artic.parse_key("E blues")


def test_key_makes_melodic_cells_scale_degrees():
    bars = ["o...m...n...4...", "f...6...k...h..."]
    plain = riffs.make_spec(bars, "argent_e")
    assert [h["interval"] for h in plain["hits"]] == [0, 1, 3, 5, 7, 8, 10, 12]
    assert "key" not in plain and "low_string_override" not in plain
    major = riffs.make_spec(bars, "plain-guitar", key="C major")
    assert [h["interval"] for h in major["hits"]] == [0, 2, 4, 5, 7, 9, 11, 12]
    assert major["low_string_override"] == 48                 # C3 on a guitar
    lydian = riffs.make_spec(["4...b..........."], "plain-guitar", key="G lydian")
    assert [h["interval"] for h in lydian["hits"]] == [6, 6]  # #4 and the tritone


def test_key_root_applies_the_pitch_offset():
    # Argent sounds 3 semitones low: A minor sends 36 so it SOUNDS A (33).
    spec = riffs.make_spec(["x..............."], "argent_e", key="A minor")
    assert spec["low_string_override"] == 36
    assert artic.sounding_midi(36, "argent") % 12 == 9
    bass = riffs.bass_from_guitar(spec, bass_map="umansky_b")
    assert artic.sounding_midi(bass["low_string_override"], "umansky") % 12 == 9


# ---- chords -----------------------------------------------------------------------

def test_parse_chord_symbols():
    for sym, ivs in [("C", (0, 4, 7)), ("Am", (0, 3, 7)), ("E5", (0, 7)),
                     ("G7", (0, 4, 7, 10)), ("Fmaj7", (0, 4, 7, 11)),
                     ("Dm7", (0, 3, 7, 10)), ("Bdim", (0, 3, 6)), ("Caug", (0, 4, 8)),
                     ("Dsus2", (0, 2, 7)), ("Asus4", (0, 5, 7)), ("Cadd9", (0, 4, 7, 14)),
                     ("F6", (0, 4, 7, 9)), ("Am6", (0, 3, 7, 9)), ("E9", (0, 4, 7, 10, 14))]:
        assert harmony.parse_chord(sym)["intervals"] == ivs, sym
    c = harmony.parse_chord("F#m7/C#")
    assert (c["root_pc"], c["bass_pc"], c["quality"]) == (6, 1, "m7")
    for bad in ("H", "Cmaj13", "C/X", "c"):
        with pytest.raises(ValueError):
            harmony.parse_chord(bad)


def test_chart_loops_splits_bars_and_repeats():
    chart = harmony.parse_chart("Am | F G | % | C . G .", bars=8)
    steps = [(c["step"], c["symbol"]) for c in chart]
    assert steps[:6] == [(0, "Am"), (16, "F"), (24, "G"), (32, "F"), (40, "G"), (48, "C")]
    assert (56, "G") in steps and (64, "Am") in steps        # bar 5 loops to bar 1
    assert harmony.chord_at(chart, 52)["symbol"] == "C"
    with pytest.raises(ValueError, match="riff has 1"):
        harmony.parse_chart("C | G", bars=1)
    with pytest.raises(ValueError, match="no chart"):
        riffs.make_spec(["*..............."], "plain-guitar")


@pytest.mark.parametrize("map_name", ["plain-guitar", "argent_e"])
def test_voicings_are_playable_in_range_and_spell_the_chord(map_name):
    gm = maps.get_map(map_name)
    off = gm["pitch_offset"]
    prev = None
    for sym in ["C", "Am", "F", "G7", "Dm7", "E", "Bdim", "Caug", "Dsus2", "Asus4",
                "Cadd9", "F6", "Am6", "E9", "Cmaj7", "G/B", "D/F#", "E5"]:
        chord = harmony.parse_chord(sym)
        v = harmony.voice(chord, gm, prev)
        assert v == sorted(v) and len(set(v)) == len(v), sym
        assert all(gm["floor"] <= p <= gm["top"] for p in v), sym
        sounding = {(p + off) % 12 for p in v}
        tones = {(chord["root_pc"] + i) % 12 for i in chord["intervals"]}
        assert sounding <= tones | {chord["bass_pc"]}, sym
        assert (v[0] + off) % 12 == chord["bass_pc"], sym
        if chord["quality"] in ("m", "", "dim", "aug", "sus2", "sus4"):
            assert sounding >= tones, sym
        prev = v


def test_voice_leading_stays_near_the_previous_chord():
    gm = maps.get_map("plain-guitar")
    c = harmony.voice(harmony.parse_chord("C"), gm)
    g = harmony.voice(harmony.parse_chord("G"), gm, c)
    assert abs(sum(g) / len(g) - sum(c) / len(c)) <= 6
    assert harmony.voice(harmony.parse_chord("C"), gm, c) == c


def test_star_cells_strum_the_chart_and_bass_follows_roots():
    spec = riffs.make_spec(["*_______x.x.*___", "*_______*_______"], "plain-guitar",
                           chords="C | G/B Am", timing_sigma=0.0)
    ev, _ = perform(spec, "plain-guitar", seed=3)
    first = [e for e in ev if e["tick"] < 100]
    assert len(first) >= 3 and first[0]["pitch"] % 12 == 0      # C, strummed up
    assert [e["tick"] for e in first] == sorted(e["tick"] for e in first)
    bass = riffs.bass_from_guitar(spec)
    assert bass["map"] == "plain-bass"
    # intervals over the riff root E: C C C C | B (the slash bass) A.
    # The chug cells follow the chart too.
    assert [h["interval"] for h in bass["hits"]] == [8, 8, 8, 8, 7, 5]
    bev, _ = perform(bass, "plain-bass", seed=3, is_bass=True)
    assert [e["pitch"] % 12 for e in _played(bev)] == [0, 0, 0, 0, 11, 9]


def test_five_chord_uses_argent_power_chord_key():
    spec = riffs.make_spec(["*_______*_______"], "argent_e", chords="E5 Am",
                           timing_sigma=0.0)
    ev, _ = perform(spec, "argent_e", seed=1)
    ks = {e["pitch"] for e in ev if e["pitch"] < 25}
    played = _played(ev, ks=set(range(25)))
    pc_ks = maps.KS_NOTES["pwr_sustain"][0]
    assert pc_ks in ks and maps.KS_NOTES["sustain"][0] in ks
    e5 = [e for e in played if e["tick"] < 400]
    assert len(e5) == 1 and (e5[0]["pitch"] - 3) % 12 == 4     # one note, sounds E
    am = [e for e in played if e["tick"] >= 400]
    assert len(am) >= 3


def test_shredgen_key_chords_and_directives(tmp_path):
    import shredgen
    riff = tmp_path / "song.txt"
    riff.write_text("@key A minor\n@chords Am | F\nx.x.x.x.*_______\n"
                    "x.x.x.x.*_______\n", encoding="utf-8")
    out = tmp_path / "b.mid"
    assert shredgen.main(["--bars-file", str(riff), "--part", "bass",
                          "--instrument-map", "plain-bass", "--map", "plain-guitar",
                          "--out", str(out)]) == 0
    pcs = [n["pitch"] % 12 for n in sorted(parse_smf(out.read_bytes())["notes"],
                                           key=lambda n: n["tick"])]
    assert pcs == [9] * 5 + [5] * 5                           # A ... then F
    # flags win over the file's directives
    assert shredgen.main(["--bars-file", str(riff), "--part", "bass", "--key", "C major",
                          "--chords", "C | G", "--map", "plain-guitar",
                          "--out", str(out)]) == 0
    pcs = {n["pitch"] % 12 for n in parse_smf(out.read_bytes())["notes"]}
    assert pcs == {0, 7}
    bad = tmp_path / "bad.txt"
    bad.write_text("@tempo 120\nx...............\n", encoding="utf-8")
    assert shredgen.main(["--bars-file", str(bad), "--out", str(out)]) == 2
