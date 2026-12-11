"""Meters, swing / timing feels, the hand-percussion lanes and the style split
(neutral vs metal) in the drum engine. All offline."""
import json
from pathlib import Path

import pytest

from drumgen import goldenrule, meter, taste
from drumgen.catalog import load_maps
from drumgen.groovekit import (CYMBAL_SHELL_BOOST, DSLError, HAT_CURVE,
                               KICK_RUN_BAND, KICK_VEL_MAX, KICK_VEL_MIN,
                               VOICE_PROFILE, build, build_midi, parse_dsl)
from drumgen.humanize import FAMILY_BAND, pitch_families, plan_humanize
from drumgen.riff import onsets_to_kick_grid, parse_project
from drumgen.stamp import plan_stamp

PPQ = 480
REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def neutral(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")


@pytest.fixture
def metal(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")


def _dsl(body, head="", tempo=120, map_name="GM Standard"):
    return f"@tempo {tempo}\n@map {map_name}\n{head}{body}"


def _by_pitch(events, pitch):
    return sorted((e for e in events if e["pitch"] == pitch), key=lambda e: e["tick"])


# ---- styles --------------------------------------------------------------------

def test_metal_style_holds_the_original_constants():
    d = taste.drums("metal")
    assert d["kick_vel_min"] == KICK_VEL_MIN and d["kick_vel_max"] == KICK_VEL_MAX
    assert d["kick_run_band"] == KICK_RUN_BAND
    assert d["cymbal_shell_boost"] == CYMBAL_SHELL_BOOST
    assert all(d["role_curve"][r] == v for r, v in HAT_CURVE.items())
    assert all(d["family_band"][f] == b for f, b in FAMILY_BAND.items())
    assert d["voice_profiles"]["RS Monarch"] == VOICE_PROFILE["RS Monarch"]
    assert d["voice_profiles"]["RS_Monarch_live"] == VOICE_PROFILE["RS Monarch"]
    assert d["no_repeat"] is True and d["soft_ceiling"] is None


def test_neutral_style_is_genre_neutral():
    d = taste.drums("neutral")
    assert d["voice_profiles"] == {} and d["no_repeat"] is False
    assert d["kick_run_band"] is None
    assert d["kick_vel_min"] < 60 and d["kick_vel_max"] == 127
    assert d["family_band"]["crash"][0] < FAMILY_BAND["crash"][0]   # not pinned loud
    for fam, (c, lo, hi) in d["family_band"].items():
        assert 1 <= lo <= c <= hi <= 127, fam


def test_style_files_only_carry_drum_keys_the_engine_reads():
    known = set(taste._fallback())
    for name in ("neutral", "metal"):
        data = json.loads((REPO / "styles" / f"{name}.json").read_text(encoding="utf-8"))
        assert set(data["drums"]) <= known, name


SOFT = _dsl("[v] bars=2 feel=pp\ngrid 16\nkick | x...x...x...x... |\n"
            "snare | ....x.......x... |\n", map_name="RS Monarch")


def test_kick_follows_the_dynamic_in_neutral_not_in_metal(monkeypatch):
    kick = load_maps()["RS Monarch"]["KICK_R"]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    metal_kicks = [e["vel"] for e in _by_pitch(build(SOFT, seed=3)[0], kick)]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    neutral_kicks = [e["vel"] for e in _by_pitch(build(SOFT, seed=3)[0], kick)]
    assert min(metal_kicks) >= 96
    assert max(neutral_kicks) < 80          # pp kicks are soft kicks


def test_per_render_param_still_overrides_the_style(neutral):
    from drumgen.groovekit import render
    import random
    d = parse_dsl(SOFT)
    params = {"tempo": 120, "ppq": d["ppq"], "map": d["map"], "humanize": 0,
              "kick_vel_min": 100, "kick_vel_max": 104}
    kick = load_maps()["RS Monarch"]["KICK_R"]
    vels = [e["vel"] for e in render(d["sections"], params, random.Random(1))
            if e["pitch"] == kick]
    assert vels and all(100 <= v <= 104 for v in vels)


def test_monarch_profile_is_metal_only(monkeypatch):
    m = load_maps()["RS Monarch"]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    pitches = {e["pitch"] for e in build(SOFT, seed=1)[0]}
    assert m["SNARE_RIM"] in pitches and m["SNARE"] not in pitches
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    pitches = {e["pitch"] for e in build(SOFT, seed=1)[0]}
    assert m["SNARE"] in pitches and m["SNARE_RIM"] not in pitches


def test_build_takes_a_style_argument(neutral):
    _, info = build(SOFT, seed=1, style="metal")
    assert info["style"] == "metal"
    _, info = build(SOFT, seed=1)
    assert info["style"] == "neutral"


def test_run_kicks_take_the_band_only_in_metal(monkeypatch):
    dsl = _dsl("[r] bars=1 feel=mp\ngrid 16\nkick | xxxxxxxxxxxxxxxx |\n")
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    metal_v = [e["vel"] for e in build(dsl, seed=2)[0]]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    neutral_v = [e["vel"] for e in build(dsl, seed=2)[0]]
    assert min(metal_v) >= 96
    assert sum(neutral_v) / len(neutral_v) < 90


def test_soft_ceiling_keeps_forte_accents_off_a_127_plateau(neutral):
    dsl = _dsl("[f] bars=4 feel=f\ngrid 4\nsnare | XXXX |\n")
    vels = [e["vel"] for e in build(dsl, seed=1)[0]]
    assert max(vels) <= 127 and len(set(vels)) > 3


def test_humanize_bands_follow_the_style(monkeypatch):
    kit = load_maps()["RS Monarch"]
    notes = [{"index": i, "ppq": i * 240, "end_ppq": i * 240 + 60, "pitch": 28,
              "velocity": 127} for i in range(32)]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    m = [e["velocity"] for e in plan_humanize(notes, 960, kit_map=kit,
                                              map_name="RS Monarch", amount=80)["edits"]]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    out = plan_humanize(notes, 960, kit_map=kit, map_name="RS Monarch", amount=80)
    n = [e["velocity"] for e in out["edits"]]
    assert all(92 <= v <= 98 for v in m)
    assert any(not 92 <= v <= 98 for v in n)
    assert out["summary"]["style"] == "neutral"


def test_no_repeat_rule_is_enforced_only_where_the_style_says(monkeypatch):
    # A flat take humanized at amount 0: without the rule, two hits in the same
    # metric slot land on the same value.
    notes = [{"index": i, "ppq": i * 960 * 4, "end_ppq": i * 3840 + 60, "pitch": 36,
              "velocity": 127} for i in range(8)]
    kit = load_maps()["GM Standard"]
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    m = plan_humanize(notes, 960, kit_map=kit, amount=0)
    vel = {e["index"]: e["velocity"] for e in m["edits"]}
    assert not goldenrule.violations(notes, vel)
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    n = plan_humanize(notes, 960, kit_map=kit, amount=0)
    vel = {e["index"]: e["velocity"] for e in n["edits"]}
    assert len(set(vel.values())) == 1          # untouched: every downbeat alike


# ---- meters --------------------------------------------------------------------

def test_meter_parsing():
    assert meter.parse_meter("7/8") == (7, 8, None)
    assert meter.parse_meter("7/8 3+2+2") == (7, 8, (3, 2, 2))
    assert meter.bar_qn((6, 8)) == 3 and meter.bar_qn((5, 4)) == 5
    for bad in ("7", "7/6", "0/4", "7/8 3+3", "x/8"):
        with pytest.raises(meter.MeterError):
            meter.parse_meter(bad)


def test_accent_pulses_per_meter():
    pulses = lambda m: sorted(float(p) for p in meter.accents(meter.parse_meter(m))[0])
    assert pulses("4/4") == [0, 1, 2, 3]
    assert pulses("3/4") == [0, 1, 2]
    assert pulses("6/8") == [0, 1.5]
    assert pulses("12/8") == [0, 1.5, 3, 4.5]
    assert pulses("7/8") == [0, 1, 2]               # 2+2+3
    assert pulses("7/8 3+2+2") == [0, 1.5, 2.5]
    assert sorted(meter.accents((5, 4))[1]) == [0, 3]  # 3+2 group starts
    assert sorted(float(b) for b in meter.backbeats((4, 4))) == [1, 3]


def test_meter_sets_bar_length_and_step(neutral):
    dsl = _dsl("[a] bars=2\ngrid 14\nkick | x............. |\n"
               "[b] bars=1\ngrid 14\nkick | x............x |\n",
               head="@meter 7/8\n@timing quantized\n")
    events, info = build(dsl, seed=1)
    ticks = [e["tick"] for e in events]
    bar = int(3.5 * PPQ)
    assert ticks == [0, bar, 2 * bar, 2 * bar + 13 * PPQ // 4]
    assert info["meters"] == ["7/8", "7/8"] and info["length_qn"] == 10.5


def test_section_meter_overrides_the_header(neutral):
    d = parse_dsl(_dsl("[a] bars=1 meter=3/4\ngrid 3\nkick | x.. |\n"
                       "[b] bars=1 meter=7/8 group=3+2+2\ngrid 7\nkick | x...... |\n"
                       "[c] bars=1\ngrid 2\nkick | x. |\n", head="@meter 6/8\n"))
    assert [s["meter"] for s in d["sections"]] == [(3, 4, None), (7, 8, (3, 2, 2)),
                                                   (6, 8, None)]


@pytest.mark.parametrize("head", ["@meter 7\n", "@meter 4/4 3+3\n", "@swing 90\n",
                                  "@swing 60 4\n", "@timing loose\n"])
def test_bad_feel_headers_are_dsl_errors(head):
    with pytest.raises(DSLError):
        parse_dsl(_dsl("[a] bars=1\ngrid 2\nkick | x. |\n", head=head))


def test_six_eight_accents_dotted_quarter_pulses(neutral):
    dsl = _dsl("[a] bars=1 feel=mf\ngrid 6\nhat_c | xxxxxx |\n",
               head="@meter 6/8\n@timing quantized\n")
    v = [e["vel"] for e in sorted(build(dsl, seed=1)[0], key=lambda e: e["tick"])]
    assert v[0] > v[3] > v[1] and v[1] == v[2] == v[4] == v[5]


def test_three_four_lifts_beat_one(neutral):
    dsl = _dsl("[a] bars=1 feel=mf\ngrid 6\nride | xxxxxx |\n",
               head="@meter 3/4\n@timing quantized\n")
    v = [e["vel"] for e in sorted(build(dsl, seed=1)[0], key=lambda e: e["tick"])]
    assert v[0] > v[2] == v[4] > v[1]


def test_five_four_lifts_the_second_group(neutral):
    dsl = _dsl("[a] bars=1 feel=mf\ngrid 5\nride | xxxxx |\n",
               head="@meter 5/4\n@timing quantized\n")
    v = [e["vel"] for e in sorted(build(dsl, seed=1)[0], key=lambda e: e["tick"])]
    assert v[0] > v[3] > v[1] == v[2] == v[4]


def test_midi_file_carries_the_time_signature(neutral):
    data, _ = build_midi(_dsl("[a] bars=1\ngrid 2\nkick | x. |\n", head="@meter 6/8\n"))
    assert bytes([0xFF, 0x58, 0x04, 6, 3]) in data
    data, _ = build_midi(_dsl("[a] bars=1\ngrid 2\nkick | x. |\n"))
    assert bytes([0xFF, 0x58, 0x04, 4, 2]) in data


def test_humanize_reads_the_meter(neutral):
    # Kick at 3 quarter notes: beat 4 in 4/4, the next downbeat in 6/8.
    notes = [{"index": 0, "ppq": 0, "end_ppq": 60, "pitch": 36, "velocity": 127},
             {"index": 1, "ppq": 3 * 960, "end_ppq": 3 * 960 + 60, "pitch": 36,
              "velocity": 127}]
    kit = load_maps()["GM Standard"]
    four = plan_humanize(notes, 960, kit_map=kit, amount=0)["edits"]
    six = plan_humanize(notes, 960, kit_map=kit, amount=0, meter="6/8")
    assert four[1]["velocity"] < four[0]["velocity"]
    assert six["edits"][1]["velocity"] == six["edits"][0]["velocity"]
    assert six["summary"]["meter"] == "6/8"


def test_stamp_follows_a_six_eight_range(neutral):
    grid = [{"bar": b + 1, "num": 6, "denom": 8, "ppq": b * 2880,
             "end_ppq": (b + 1) * 2880} for b in range(2)]
    notes = [{"index": 0, "ppq": 0, "end_ppq": 100, "pitch": 38, "velocity": 90,
              "channel": 0}]
    plan = plan_stamp(notes, 960, grid, {"kick": "x.....x....." * 2}, "replace",
                      kit_map=load_maps()["GM Standard"])
    assert plan["steps_per_bar"] == 12
    got = sorted(n["ppq"] for n in plan["insert"])
    assert all(abs(a - b) <= 60 for a, b in zip(got, [0, 1440, 2880, 4320]))
    assert len(got) == 4


def test_riff_and_profile_read_the_project_meter(tmp_path):
    rpp = tmp_path / "p.rpp"
    rpp.write_text("<REAPER_PROJECT 0.1\n  TEMPO 120 7 8 0\n>\n")
    assert parse_project(str(rpp), "x")["meter"] == (7, 8)
    # 120 BPM: a 7/8 bar is 1.75 s; an onset there is bar 2, step 0 of 14.
    cells = onsets_to_kick_grid([0.0, 1.75], 120, 2, grid=14, meter=(7, 8))
    assert cells == "x" + "." * 13 + "x" + "." * 13


# ---- feels --------------------------------------------------------------------

def _ticks(dsl, lane_pitch=42):
    return [e["tick"] for e in _by_pitch(build(dsl, seed=1)[0], lane_pitch)]


def test_swing_moves_the_off_eighth(neutral):
    hats = "[a] bars=1\ngrid 8\nhat_c | xxxxxxxx |\n"
    assert _ticks(_dsl(hats, head="@timing quantized\n"))[:2] == [0, 240]
    assert _ticks(_dsl(hats, head="@swing 75\n@timing quantized\n"))[:3] == [0, 360, 480]
    assert _ticks(_dsl(hats, head="@swing shuffle\n@timing quantized\n"))[1] == 320


def test_sixteenth_swing_leaves_eighths_alone(neutral):
    hats = "[a] bars=1\ngrid 16\nhat_c | xxxxxxxxxxxxxxxx |\n"
    t = _ticks(_dsl(hats, head="@swing 75 16\n@timing quantized\n"))
    assert t[:5] == [0, 180, 240, 420, 480]


def test_section_swing_overrides_the_header(neutral):
    dsl = _dsl("[a] bars=1 swing=50\ngrid 8\nhat_c | xxxxxxxx |\n"
               "[b] bars=1\ngrid 8\nhat_c | xxxxxxxx |\n"
               "[c] bars=1 swing=60 swing_unit=16 timing=quantized\ngrid 16\n"
               "hat_c | .x.............. |\n",
               head="@swing 70\n@timing quantized\n")
    t = _ticks(dsl)
    assert t[1] == 240 and t[9] == 4 * PPQ + int(0.7 * PPQ) and t[16] == 8 * PPQ + 144


def test_swing_keeps_finer_notes_in_order():
    for amount in (55, 66.67, 75):
        pos = [meter.swing_qn(i / 4, amount, 8) for i in range(8)]
        assert pos == sorted(pos) and len(set(pos)) == 8


def test_triplet_grids(neutral):
    t = _ticks(_dsl("[a] bars=1\ngrid 12\nhat_c | xxxxxxxxxxxx |\n",
                    head="@timing quantized\n"))
    assert t == [i * 160 for i in range(12)]
    t = _ticks(_dsl("[a] bars=1\ngrid 24\nhat_c | " + "x.x" * 8 + " |\n",
                    head="@timing quantized\n"))
    assert t[:2] == [0, 160]


def test_quantized_has_no_micro_timing_human_does(neutral):
    body = "[a] bars=2\ngrid 16\nhat_c | xxxxxxxxxxxxxxxx |\n"
    assert all(t % 120 == 0 for t in _ticks(_dsl(body, head="@timing quantized\n")))
    assert any(t % 120 for t in _ticks(_dsl(body)))


def test_laidback_puts_the_backbeat_behind(neutral):
    dsl = _dsl("[a] bars=2\ngrid 4\nkick | xxxx |\nsnare | xxxx |\n",
               head="@timing laidback\n")
    events = build(dsl, seed=4)[0]
    kicks = sorted((e for e in events if e["pitch"] in (35, 36)), key=lambda e: e["tick"])
    snares = _by_pitch(events, 38)
    for k, s in zip(kicks, snares):
        assert 15 <= s["tick"] - k["tick"] <= 18


# ---- new roles ------------------------------------------------------------------

PERC = ("[p] bars=1\ngrid 8\nclap | ..x...x. |\nside_stick | x....... |\n"
        "tambourine | x.x.x.x. |\nshaker | xxxxxxxx |\ncowbell | x...x... |\n")


def test_gm_percussion_notes(neutral):
    gm = load_maps()["GM Standard"]
    assert (gm["SIDE_STICK"], gm["CLAP"], gm["TAMBOURINE"], gm["COWBELL"],
            gm["SHAKER"]) == (37, 39, 54, 56, 70)
    events, info = build(_dsl(PERC), seed=1)
    assert {e["pitch"] for e in events} == {37, 39, 54, 56, 70}
    assert not [w for w in info["warnings"] if "no note" in w]


def test_unmapped_percussion_is_dropped_with_a_warning(neutral):
    events, info = build(_dsl(PERC, map_name="RS Monarch"), seed=1)
    assert not events
    assert any("'clap' has no note" in w for w in info["warnings"])


def test_humanize_knows_the_percussion_families():
    fam = pitch_families(load_maps()["GM Standard"],
                         {"60": "Cowbell", "61": "Side Stick", "62": "Shaker"})
    assert fam[39] == "clap" and fam[56] == "cowbell" and fam[70] == "shaker"
    assert fam[60] == "cowbell" and fam[61] == "side_stick" and fam[62] == "shaker"


def test_single_foot_grooves_keep_one_kick_and_closed_hats(monkeypatch):
    dsl = _dsl("[a] bars=1\ngrid 16\nkick | x...x...x...x... |\n"
               "hat_c | x.x.x.x.x.x.x.x. |\n")
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    pitches = {e["pitch"] for e in build(dsl, seed=1)[0]}
    assert pitches == {36, 42}
    # metal keeps the original alternation: every other kick is the left foot,
    # which lifts the pedal and opens the hats for the bar
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    pitches = {e["pitch"] for e in build(dsl, seed=1)[0]}
    assert pitches == {35, 36, 46}


def test_a_fast_run_still_brings_the_left_foot_in(neutral):
    dsl = _dsl("[a] bars=1\ngrid 16\nkick | x...xxxx........ |\n")
    feet = [e["pitch"] for e in sorted(build(dsl, seed=1)[0], key=lambda e: e["tick"])]
    assert feet == [36, 36, 35, 36, 35]
