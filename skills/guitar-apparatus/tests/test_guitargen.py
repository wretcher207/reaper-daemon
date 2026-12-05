"""Tests for the guitar apparatus: SMF writer, performance engine, riff notation."""
import pytest

from guitargen.smf import write_smf, parse_smf
from guitargen.perform import perform, ART_VEL, NO_REPEAT_GAP
from guitargen.maps import get_map, MODWHEEL, SHREDDAGE3_KS, KS_NOTES
from guitargen import riffs

KS_PITCHES = {p for p, _v in KS_NOTES.values()}


def _played(events):
    """Notes that are actual guitar/bass notes, not keyswitch triggers."""
    return [e for e in events
            if e["type"] == "note" and e["pitch"] not in KS_PITCHES]


# ---- SMF writer -----------------------------------------------------------

def test_smf_note_and_cc_roundtrip():
    events = [
        {"type": "cc", "tick": 0, "cc": MODWHEEL, "val": 120},
        {"type": "note", "tick": 0, "pitch": 33, "vel": 100, "dur": 120},
        {"type": "note", "tick": 240, "pitch": 40, "vel": 90, "dur": 60, "chan": 0},
    ]
    d = parse_smf(write_smf(events, ppq=480, tempo=120))
    assert d["ppq"] == 480
    assert len(d["notes"]) == 2
    assert d["notes"][0]["pitch"] == 33 and d["notes"][0]["vel"] == 100
    assert len(d["ccs"]) == 1 and d["ccs"][0]["val"] == 120


def test_smf_cc_lands_before_note_at_same_tick():
    # a mod-wheel move written for a chug must precede the note it shapes.
    events = [
        {"type": "note", "tick": 100, "pitch": 33, "vel": 100, "dur": 50},
        {"type": "cc", "tick": 100, "cc": MODWHEEL, "val": 115},
    ]
    data = write_smf(events)
    # decode message order by walking the track: the CC status (0xB0) must appear
    # before the note-on status (0x90) in the byte stream at that tick.
    i = data.index(b"MTrk") + 8
    cc_pos = data.index(bytes([0xB0, MODWHEEL, 115]), i)
    on_pos = data.index(bytes([0x90, 33, 100]), i)
    assert cc_pos < on_pos


def test_smf_rejects_bad_values():
    for bad in (
        {"type": "note", "tick": 0, "pitch": 200, "vel": 100, "dur": 10},
        {"type": "note", "tick": 0, "pitch": 33, "vel": 0, "dur": 10},
        {"type": "note", "tick": 0, "pitch": 33, "vel": 100, "dur": 0},
        {"type": "cc", "tick": 0, "cc": 1, "val": 200},
    ):
        with pytest.raises(ValueError):
            write_smf([bad])


# ---- riff notation --------------------------------------------------------

def test_parse_bars_rejects_wrong_length():
    with pytest.raises(ValueError):
        riffs.parse_bars(["xxx"])  # not 16 steps


def test_parse_bars_ignores_spaces():
    # spaces inside a bar are visual grouping only, like the drum DSL
    assert (riffs.parse_bars(["Xxx.mx.xXx.vXxk."])
            == riffs.parse_bars(["Xxx. mx.x Xx.v Xxk."]))


def test_parse_bars_intervals_and_ring_length():
    hits = riffs.parse_bars(["o...x..........."])  # let-ring root, then a mute
    assert hits[0]["interval"] == 0 and hits[0]["art"] == "let_ring"
    # the let-ring holds until the next onset at step 4
    assert hits[0]["len_steps"] == 4
    # the chug carries under the palm too, but only as far as MUTE_CARRY — a ring
    # still holds strictly longer
    assert hits[1]["len_steps"] == riffs.MUTE_CARRY
    assert hits[0]["len_steps"] > hits[1]["len_steps"]


def test_bass_collapses_intervals_to_root():
    g = riffs.make_spec(["5...b...7...h..."], "argent_e")
    b = riffs.bass_from_guitar(g)
    assert all(h["interval"] == 0 for h in b["hits"])
    assert b["map"] == "nolly_e"


# ---- performance engine ---------------------------------------------------

def test_perform_is_deterministic():
    spec = riffs.demo_guitar_spec()
    a, _ = perform(spec, "argent_e", seed=101)
    b, _ = perform(spec, "argent_e", seed=101)
    assert a == b


def test_double_track_seeds_differ():
    spec = riffs.demo_guitar_spec()
    left, _ = perform(spec, "argent_e", seed=101)
    right, _ = perform(spec, "argent_e", seed=202)
    lv = [e for e in left if e["type"] == "note"]
    rv = [e for e in right if e["type"] == "note"]
    # same notes, but the humanization (velocity/timing) must differ -> width
    assert [e["pitch"] for e in lv] != []
    assert lv != rv


def test_guitar_articulation_via_keyswitches():
    # the demo's chugs and dissonant palm-muted rings fire the Mute keyswitch,
    # root accents fire Power Chord Mute; Argent does not mute via the mod wheel.
    spec = riffs.demo_guitar_spec()
    events, _ = perform(spec, "argent_e", seed=1)
    pitches = {e["pitch"] for e in events
               if e["type"] == "note" and e["pitch"] in KS_PITCHES}
    assert SHREDDAGE3_KS["mute"] in pitches       # chugs + palm-muted rings
    assert SHREDDAGE3_KS["pwr_mute"] in pitches    # root accents -> power chords
    assert not any(e["type"] == "cc" for e in events)


def test_letring_and_powerchord_keyswitches():
    # a melodic let-ring selects Sustain; a ROOT let-ring selects Power Chord
    # Sustain (Argent voices the power chord).
    ev1, _ = perform(riffs.make_spec(["5..............."], "argent_e"),
                     "argent_e", seed=1)
    assert any(e["pitch"] == SHREDDAGE3_KS["sustain"]
               for e in ev1 if e["type"] == "note")
    ev2, _ = perform(riffs.make_spec(["o..............."], "argent_e"),
                     "argent_e", seed=1)
    assert any(e["pitch"] == SHREDDAGE3_KS["pwr_sustain"]
               for e in ev2 if e["type"] == "note")


def test_mute_ring_is_palm_muted_and_rings():
    # a mute_ring note fires the Mute keyswitch (palm mute) and holds far longer
    # than a fast chug next to it.
    ev, _ = perform(riffs.make_spec(["r...x..........."], "argent_e"),
                    "argent_e", seed=1)
    assert any(e["pitch"] == SHREDDAGE3_KS["mute"]
               for e in ev if e["type"] == "note")
    played = sorted((e for e in _played(ev)), key=lambda e: e["tick"])
    ring, chug = played[0], played[1]
    assert ring["dur"] > chug["dur"] * 2


def test_keyswitch_precedes_the_note_it_governs():
    spec = riffs.make_spec(["x..............."], "argent_e")
    events, _ = perform(spec, "argent_e", seed=1)
    ks = next(e for e in events if e["pitch"] == SHREDDAGE3_KS["mute"])
    note = next(e for e in events if e["pitch"] == get_map("argent_e")["low_string"])
    assert ks["tick"] <= note["tick"]


def test_bass_has_no_keyswitch_or_cc():
    g = riffs.demo_guitar_spec()
    b = riffs.bass_from_guitar(g)
    events, _ = perform(b, "nolly_e", seed=7, is_bass=True)
    assert all(e["type"] == "note" for e in events)
    assert all(e["pitch"] == get_map("nolly_e")["low_string"] for e in events)


def test_no_repeat_golden_rule_on_root():
    # a bar of straight root mutes must not repeat a velocity back-to-back.
    spec = riffs.make_spec(["xxxxxxxxxxxxxxxx"], "argent_e")
    events, _ = perform(spec, "argent_e", seed=42)
    roots = [e for e in events
             if e["type"] == "note" and e["pitch"] == get_map("argent_e")["low_string"]]
    roots.sort(key=lambda e: e["tick"])
    for a, b in zip(roots, roots[1:]):
        assert abs(a["vel"] - b["vel"]) >= NO_REPEAT_GAP


def test_velocities_stay_in_band():
    spec = riffs.demo_guitar_spec()
    events, _ = perform(spec, "argent_e", seed=5)
    lo = min(b[1] for b in ART_VEL.values())
    hi = max(b[2] for b in ART_VEL.values())
    for e in _played(events):
        assert lo <= e["vel"] <= hi


def test_low_string_override_transposes_whole_riff():
    spec = riffs.make_spec(["x...5..........."], "argent_e")
    spec["low_string_override"] = 45
    events, _ = perform(spec, "argent_e", seed=1)
    pitches = sorted(e["pitch"] for e in _played(events))
    # root at 45, fifth at 45+7=52
    assert pitches == [45, 52]


# ---- connection: legato, ties, slides --------------------------------------
# The riff-sounds-stabby class of bug. A ring note whose note-off lands exactly
# on the next note-on makes Shreddage re-pick every note, so no phrase ever leads
# into the next one. These lock the fix in.

def test_ring_to_ring_overlaps_so_the_engine_slurs():
    spec = riffs.make_spec(["o...5...b...7..."], "argent_e", timing_sigma=0.0)
    played = sorted(_played(perform(spec, "argent_e", seed=7)[0]),
                    key=lambda e: e["tick"])
    assert len(played) == 4
    for a, b in zip(played, played[1:]):
        assert a["tick"] + a["dur"] > b["tick"], "ring note must hold past the next attack"


def test_bass_is_never_slurred():
    spec = riffs.bass_from_guitar(riffs.make_spec(["o...5...b...7..."], "argent_e"))
    played = sorted(_played(perform(spec, "nolly_e", seed=7, is_bass=True)[0]),
                    key=lambda e: e["tick"])
    for a, b in zip(played, played[1:]):
        assert a["tick"] + a["dur"] <= b["tick"], "the Nolly has no legato/slides"


def test_tie_holds_a_muted_chug_for_its_written_value():
    short = riffs.parse_bars(["x..............."])[0]
    tied = riffs.parse_bars(["x___............"])[0]
    assert short["len_steps"] == riffs.MUTE_CARRY and not short.get("hold")
    assert tied["len_steps"] == 4 and tied["hold"]
    a = _played(perform(riffs.make_spec(["x..............."], "argent_e",
                                        timing_sigma=0.0), "argent_e", seed=1)[0])[0]
    b = _played(perform(riffs.make_spec(["x___............"], "argent_e",
                                        timing_sigma=0.0), "argent_e", seed=1)[0])[0]
    assert b["dur"] > a["dur"] * 1.9


def test_chugs_carry_into_each_other_instead_of_stabbing():
    """David, 2026-08-27: "really stabby again, really pick-scrapey ... a palm
    mute to carry each chug into the next." Every chug in a gallop must still be
    sounding when the next one is picked — but stop just short of it, so a
    same-pitch chug re-picks cleanly instead of flamming or stealing its voice.
    """
    spec = riffs.make_spec(["x.xxx.xxx.xxx.xx"], "argent_e", timing_sigma=0.0)
    played = sorted(_played(perform(spec, "argent_e", seed=7)[0]),
                    key=lambda e: e["tick"])
    step_ticks = 120                       # 480 ppq / 16ths
    assert len(played) == 12               # four gallops, three notes each
    for a, b in zip(played, played[1:]):
        gap = b["tick"] - (a["tick"] + a["dur"])
        assert gap > 0, "a chug must clear the next attack, not flam into it"
        assert gap <= 0.15 * step_ticks, (
            f"silent gap of {gap} ticks between chugs — that is the stab")


def test_slide_token_fires_the_slide_keyswitch_and_forces_an_overlap():
    spec = riffs.make_spec(["x......~f......."], "argent_e", timing_sigma=0.0)
    events, _ = perform(spec, "argent_e", seed=1)
    slide_pitch = KS_NOTES["slide"][0]
    assert any(e["pitch"] == slide_pitch for e in events if e["type"] == "note")
    a, b = sorted(_played(events), key=lambda e: e["tick"])
    assert a["tick"] + a["dur"] > b["tick"], "a slide must be slurred, not re-picked"


def test_slide_with_no_preceding_note_is_rejected():
    with pytest.raises(ValueError, match="slide"):
        riffs.parse_bars(["~x.............."])


def test_tie_with_no_preceding_note_is_rejected():
    with pytest.raises(ValueError, match="PREVIOUS"):
        riffs.parse_bars(["_x.............."])


def test_demo_riff_actually_connects_across_barlines():
    spec = riffs.demo_guitar_spec()
    played = sorted(_played(perform(spec, "argent_e", seed=101)[0]),
                    key=lambda e: e["tick"])
    slurs = sum(1 for a, b in zip(played, played[1:])
                if a["tick"] + a["dur"] - b["tick"] >= 20)
    assert slurs >= 15, f"demo riff only slurs {slurs} times — it will sound stabby"


def test_chord_tokens_voice_a_power_chord_at_any_degree():
    """A chorus has to MOVE harmonically. Argent voices root+5th+octave off any
    single note, so restricting power chords to the open root was our limit, not
    the instrument's — a C token must fire Power Chord Sustain on C, not on E."""
    spec = riffs.make_spec(["C_______G_______"], "argent_e", timing_sigma=0.0)
    events, _ = perform(spec, "argent_e", seed=5)
    played = sorted(_played(events), key=lambda e: e["tick"])
    assert [e["pitch"] for e in played] == [28 + 8, 28 + 3]      # C2, G1
    ks = [e for e in events if e["type"] == "note" and e["pitch"] < 25]
    assert SHREDDAGE3_KS["pwr_sustain"] in {e["pitch"] for e in ks}
    # a chord is not a slur, so it ends NONLEGATO_CLAMP_MS before the next attack
    from composer import artic
    clamp = artic.ms_to_ticks(artic.NONLEGATO_CLAMP_MS, 120, spec["ppq"])
    span = played[1]["tick"] - played[0]["tick"]
    assert played[0]["dur"] == max(1, int(round(span - clamp)))


def test_bass_follows_the_chords_but_still_pedals_under_a_riff():
    """David's ask: "the bass supports the chord movement underneath." A chord
    token names a harmony, so the bass takes ITS root; melody over the key's root
    still collapses to the root, so every riff written before this is unchanged.
    """
    chords = riffs.make_spec(["C_______G_______"], "argent_e")
    assert [h["interval"] for h in riffs.bass_from_guitar(chords)["hits"]] == [8, 3]
    riff = riffs.make_spec(["x.xxn.xxf.xx7___"], "argent_e")
    assert set(h["interval"] for h in riffs.bass_from_guitar(riff)["hits"]) == {0}


def test_lead_register_is_reachable_with_a_low_string_override():
    """A lead line is written with the same scale tokens and lifted into register
    by --low-string, so one alphabet serves both the chord bed and the melody."""
    spec = riffs.make_spec(["s___a___6_______"], "argent_e", timing_sigma=0.0)
    ev, _ = perform({**spec, "low_string_override": 52}, "argent_e", seed=1)
    assert [e["pitch"] for e in sorted(_played(ev), key=lambda e: e["tick"])] == [
        54, 57, 60]                                   # F#3, A3, C4


# ---- unified articulation map (composer.artic) ----------------------------

def test_maps_use_measured_offsets_and_derived_bass_roots():
    from composer import artic
    argent = get_map("argent_e")
    nolly = get_map("nolly_e")
    umansky = get_map("umansky_b")
    assert argent["pitch_offset"] == -3 and argent["low_string"] == 28
    assert argent["label_offset"] == -3
    assert umansky["label_offset"] == 0
    assert umansky["pitch_offset"] == -12
    assert umansky["low_string"] == 37
    assert nolly["low_string"] == artic.matched_bass_root(28, "nolly")
    assert nolly["pitch_offset_unverified"] is True
    # sustain split is 1-116 / 117-126 / 127, not the old Hydra 1-115 / 116-126
    assert KS_NOTES["sustain"] == (0, 64)
    assert KS_NOTES["rake"] == (0, 120)
    assert KS_NOTES["pinch_harmonic"] == (0, 127)
    assert KS_NOTES["legato_on"][0] == 114 and KS_NOTES["legato_off"][0] == 115


def test_bass_root_follows_the_guitar_sounding_pitch():
    from composer import artic
    g = riffs.make_spec(["x..............."], "argent_e")
    g["low_string_override"] = 40
    nolly = riffs.bass_from_guitar(g)
    assert nolly["map"] == "nolly_e"
    assert nolly["low_string_override"] == artic.matched_bass_root(40, "nolly")
    umansky = riffs.bass_from_guitar(g, bass_map="umansky_b")
    assert umansky["map"] == "umansky_b"
    assert umansky["low_string_override"] == artic.matched_bass_root(40, "umansky")
    assert artic.sounding_midi(40, "argent") == artic.sounding_midi(
        umansky["low_string_override"], "umansky")


def test_fuller_articulations_emit_their_keyswitches():
    ev, _ = perform(riffs.make_spec(["p...q...z...w..."], "argent_e", timing_sigma=0.0),
                    "argent_e", seed=1)
    sigs = {(e["pitch"], e["vel"]) for e in ev
            if e["type"] == "note" and e["pitch"] < 25}
    assert (0, 127) in sigs          # pinch
    assert (0, 120) in sigs          # rake
    assert (KS_NOTES["staccato"]) in sigs
    assert (KS_NOTES["tremolo"]) in sigs
    # each KS lands at or before the note it governs
    played = sorted(_played(ev), key=lambda e: e["tick"])
    for note in played:
        earlier = [e for e in ev if e["type"] == "note" and e["pitch"] < 25
                   and e["tick"] <= note["tick"]]
        assert earlier


def test_pm_depth_is_the_played_note_velocity():
    from composer import artic
    spec = riffs.make_spec(["x..............."], "argent_e", timing_sigma=0.0)
    spec["hits"][0]["art"] = "pm1"
    ev, _ = perform(spec, "argent_e", seed=3)
    lo, hi = artic.PM_DEPTH[1]
    played = _played(ev)
    assert played and all(lo <= e["vel"] <= hi for e in played)
    # the default chug stays in pm5, above the scrape zone
    spec["hits"][0]["art"] = "mute"
    ev, _ = perform(spec, "argent_e", seed=3)
    lo, hi = artic.PM_DEPTH[5]
    assert all(lo <= e["vel"] <= hi for e in _played(ev))


def test_contiguous_mutes_end_12ms_before_the_next_pick():
    from composer import artic
    spec = riffs.make_spec(["xxxxxxxxxxxxxxxx"], "argent_e",
                           timing_sigma=0.0, tempo=120)
    played = sorted(_played(perform(spec, "argent_e", seed=7)[0]),
                    key=lambda e: e["tick"])
    hold = artic.ms_to_ticks(artic.MUTE_HOLD_MS, 120, 480)
    for a, b in zip(played, played[1:]):
        gap = b["tick"] - (a["tick"] + a["dur"])
        assert gap > 0
        assert abs(gap - int(round(hold))) <= 1


def test_plain_chug_does_not_flip_legato_off():
    ev, _ = perform(riffs.make_spec(["x..............."], "argent_e", timing_sigma=0.0),
                    "argent_e", seed=1)
    assert all(e["pitch"] != 115 for e in ev if e["type"] == "note")


def test_a_slur_sends_legato_on_before_the_note():
    ev, _ = perform(riffs.make_spec(["o...5..........."], "argent_e", timing_sigma=0.0),
                    "argent_e", seed=1)
    on = next(e for e in ev if e["type"] == "note" and e["pitch"] == 114)
    note = min(_played(ev), key=lambda e: e["tick"])
    assert on["tick"] <= note["tick"]


def test_umansky_resends_finger_after_ghost():
    g = riffs.make_spec(["x...g...x......."], "argent_e", timing_sigma=0.0)
    b = riffs.bass_from_guitar(g, bass_map="umansky_b")
    ev, _ = perform(b, b["map"], seed=1, is_bass=True)
    ks = [e["pitch"] for e in ev if e["type"] == "note" and e["pitch"] in (0, 3)]
    assert ks[0] == 0 and 3 in ks
    assert 0 in ks[ks.index(3) + 1:]


def test_velocity_drops_stay_inside_the_articulation_band():
    from guitargen.perform import _clamp_art
    from composer import artic
    lo, hi = artic.PM_DEPTH[5]
    assert _clamp_art("mute", 106 - 8) == lo
    assert _clamp_art("mute", 114 - 8) == 106
    assert lo <= _clamp_art("mute_ring", 110 - 6) <= hi


def test_nolly_does_not_inherit_guitar_slides():
    g = riffs.make_spec(["E......~G......."], "argent_e", timing_sigma=0.0)
    b = riffs.bass_from_guitar(g)
    assert all(not h.get("slide") for h in b["hits"])
    played = sorted(_played(perform(b, b["map"], seed=1, is_bass=True)[0]),
                    key=lambda e: e["tick"])
    assert [e["pitch"] for e in played] == [
        b["low_string_override"], b["low_string_override"] + 3]
    for a, c in zip(played, played[1:]):
        assert a["tick"] + a["dur"] <= c["tick"]


def test_bass_low_string_flag_replaces_the_derived_root(tmp_path):
    import shredgen
    from guitargen.smf import parse_smf
    out = tmp_path / "bass.mid"
    rc = shredgen.main(["--part", "bass", "--riff", "demo", "--low-string", "45",
                        "--seed", "1", "--out", str(out)])
    assert rc == 0
    notes = parse_smf(out.read_bytes())["notes"]
    # demo bass is all roots (no chord tokens); the flag is the bass MIDI note
    assert notes and {n["pitch"] for n in notes} == {45}


def test_guitar_root_derives_the_bass_when_low_string_is_absent(tmp_path):
    import shredgen
    from composer import artic
    from guitargen.smf import parse_smf
    out = tmp_path / "bass.mid"
    rc = shredgen.main(["--part", "bass", "--riff", "demo", "--guitar-root", "33",
                        "--seed", "1", "--out", str(out)])
    assert rc == 0
    notes = parse_smf(out.read_bytes())["notes"]
    assert {n["pitch"] for n in notes} == {artic.matched_bass_root(33, "nolly")}


def test_umansky_slide_sends_force_string_before_the_note():
    from composer import artic
    g = riffs.make_spec(["x......~f......."], "argent_e", timing_sigma=0.0)
    b = riffs.bass_from_guitar(g, bass_map="umansky_b")
    ev, _ = perform(b, b["map"], seed=1, is_bass=True)
    played = sorted((e for e in ev if e["type"] == "note" and e["pitch"] < 100),
                    key=lambda e: e["tick"])
    target = played[-1]
    force = artic.force_string_for(target["pitch"])
    forces = [e for e in ev if e["pitch"] == force]
    assert forces and forces[0]["tick"] <= target["tick"]
    assert any(e["pitch"] == 11 for e in ev)
