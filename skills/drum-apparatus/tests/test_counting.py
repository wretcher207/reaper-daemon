import json
from pathlib import Path

import pytest

from drumgen import counting
from drumgen.counting import (CountingError, describe, detect_counting, expand,
                              format_rows, from_phrase_file, layout,
                              parse_part_args, parse_short_form, readout)
from drumgen.groovekit import LANE_ROLE, parse_dsl

FIXTURES = Path(__file__).parent / "fixtures"

# Every KitPiece the web app knows (src/lib/types.ts).
WEB_KIT_PIECES = """KICK_R KICK_L SNARE SNARE_FLAM SNARE_RIM SNARE_GHOST
TOM_1 TOM_2 TOM_3 TOM_4 HH_CLOSED_TIP HH_CLOSED_EDGE HH_OPEN_1 HH_OPEN_2
HH_OPEN_3 HH_PEDAL RIDE_TIP RIDE_BELL RIDE_CRASH CRASH_L CRASH_R BIG_CRASH
CHINA_L CHINA_R STACK SPLASH_L SPLASH_R BELL""".split()


# ---- short form (acceptance O) ----------------------------------------------

@pytest.mark.parametrize("text, labels, steps", [
    ("3+3+5+5", "AABB", 16),
    ("3+3+3+3+4", "AAAAB", 16),
    ("(3+3+2)x2", "AABAAB", 16),
    ("7+7+2", "AAB", 16),
    ("3+3+3+3+3", "AAAAA", 15),
    ("5+5+5+5+3", "AAAAB", 23),
])
def test_short_form_table(text, labels, steps):
    blocks = parse_short_form(text)
    assert "".join(label for label, _ in blocks) == labels
    assert sum(n for _, n in blocks) == steps


@pytest.mark.parametrize("text, index", [
    ("3++5", 2),            # nothing between the pluses
    ("33+3", 0),            # block over 32
    ("(3+3)x1", 6),         # repeat under 2
    ("(3+3)x17", 6),        # repeat over 16
    ("(3+3", 4),            # bracket never closed
    ("3+3 5", 4),           # stray character
    ("(32+32)x5", 0),       # 320 steps, over the 256 cap
    ("", 0),
])
def test_short_form_errors_name_the_character(text, index):
    with pytest.raises(CountingError) as e:
        parse_short_form(text)
    assert e.value.index == index
    assert f"character {index}" in str(e.value)


def test_spaces_and_capital_x_are_accepted():
    assert parse_short_form(" ( 3 + 3 ) X2 + 4 ") == parse_short_form("3+3+3+3+4")


# ---- expand (acceptance M) ---------------------------------------------------

def test_expand_default_kick_marks_every_block():
    assert expand("3+3+5+5", bars=2) == {"kick": "x..x..x....x...." * 2}


def test_expand_runs_across_the_bar_line_on_loop():
    kick = expand("3+3+3+3+3", bars=2, reset="loop")["kick"]
    assert kick == ("x.." * 11)[:32]
    assert kick[15:18] == "x.."          # a block starts on the last step of bar 1


def test_expand_restarts_at_the_reset_and_cuts_the_last_block():
    kick = expand("3+3+3+3+3", bars=2, reset=1)["kick"]
    assert kick == ("x.." * 5 + "x") * 2
    slots = layout(parse_short_form("3+3+3+3+3"), 2, 16, 1)
    assert slots[5] == (15, 1, 0)        # sixth block: back to the first, cut to 1 step
    assert slots[6][0] == 16


def test_parts_give_a_block_its_own_cells_and_pad_with_rests():
    lanes = expand("3+3+5+5", bars=1,
                   parts={"A": {"kick": "x.x"}, "B": {"china": "X"}})
    assert lanes == {"kick": "x.xx.xx....x....", "china": "......X....X...."}


def test_no_lane_is_invented():
    assert list(expand("7+7+2", bars=4)) == ["kick"]


@pytest.mark.parametrize("parts, needle", [
    ({"A": {"kick": "x..x"}}, "4 cells"),           # longer than the block
    ({"A": {"didgeridoo": "x"}}, "unknown lane"),
    ({"C": {"kick": "x"}}, "names block C"),
    ({"A": {"kick": "K--"}}, "bad cell"),
])
def test_bad_parts_are_errors(parts, needle):
    with pytest.raises(CountingError, match=needle):
        expand("3+3+5+5", bars=1, parts=parts)


def test_bad_reset_is_an_error():
    with pytest.raises(CountingError):
        expand("3+3+5+5", bars=1, reset=0)


# ---- same layout as the web app (acceptance N) -------------------------------

def test_layout_matches_the_web_app_vectors():
    data = json.loads((FIXTURES / "counting_vectors.json").read_text(encoding="utf-8"))
    assert data["version"] == 1 and len(data["cases"]) == 288
    for case in data["cases"]:
        blocks = parse_short_form(case["shortForm"])
        got = [[start, played] for start, played, _ in
               layout(blocks, case["bars"], case["stepsInBar"], case["reset"])]
        assert got == case["blocks"], case


# ---- detect (acceptance L) ---------------------------------------------------

def test_detect_one_bar():
    assert detect_counting("x..x..x....x....") == {
        "short_form": "3+3+5+5", "reset": 1, "rest_blocks": []}


def test_detect_same_every_bar_is_a_one_bar_form():
    found = detect_counting("x..x..x....x...." * 4)
    assert found["short_form"] == "3+3+5+5" and found["reset"] == 1


def test_detect_across_the_bar_line_uses_the_whole_window():
    found = detect_counting(("x.." * 11)[:32])
    assert found == {"short_form": "+".join(["3"] * 10 + ["2"]),
                     "reset": "loop", "rest_blocks": []}


def test_detect_leading_rest_is_a_silent_block():
    found = detect_counting("....x...........")
    assert found == {"short_form": "4+12", "reset": 1, "rest_blocks": [0]}
    assert describe(found) == "4+12, every bar (block 1 is silent)"


def test_detect_long_gap_splits_into_16_step_rest_blocks():
    cells = "x" + "." * 47 + "x" + "." * 15       # 4 bars; first gap is 48 steps
    found = detect_counting(cells)
    assert found["short_form"] == "16+16+16+16"
    assert found["rest_blocks"] == [1, 2]
    assert found["reset"] == "loop"


def test_detect_round_trips_through_expand():
    for text in ("3+3+5+5", "7+7+2", "3+3+2+3+3+2"):
        assert detect_counting(expand(text, bars=2)["kick"])["short_form"] == text


def test_detect_needs_whole_bars():
    with pytest.raises(CountingError):
        detect_counting("x..x.")


def test_readout_matches_the_web_app_wording():
    assert readout(16, 16) == "16 / 16 steps"
    assert readout(15, 16) == "15 steps against 16, lines up again after 15 bars"


# ---- output goes straight into the DSL (acceptance O) ------------------------

def test_printed_rows_parse_as_dsl():
    lanes = expand("3+3+5+5", bars=2, parts={"B": {"china": "X", "snare": "..x"}})
    dsl = "@tempo 140\n[a] bars=2\ngrid 16\n" + format_rows(lanes)
    section = parse_dsl(dsl)["sections"][0]
    assert {l["lane"]: "".join(l["cells"]) for l in section["lanes"]} == lanes


def test_cli_prints_rows_and_fails_cleanly(capsys):
    assert counting.main(["3+3+5+5", "--bars", "2", "--part", "A.kick=x.x"]) == 0
    out = capsys.readouterr().out
    assert "16 / 16 steps" in out and "grid 16" in out
    assert "kick | x.xx .xx. ...x ....  x.xx .xx. ...x .... |" in out
    assert counting.main(["3++5"]) == 1
    assert "character 2" in capsys.readouterr().err
    assert counting.main([]) == 1


def test_part_args():
    assert parse_part_args(["a.Kick=x.x", "B.china=X"]) == {
        "A": {"kick": "x.x"}, "B": {"china": "X"}}
    with pytest.raises(CountingError):
        parse_part_args(["A=x"])


# ---- phrase files from the web app -------------------------------------------

def _file(hits, bars=1, steps=16, **extra):
    return {"format": "drum-apparatus-phrase", "version": 1, "name": "t",
            "shortForm": "3+3+5+5", "stepsInBar": steps, "bars": bars,
            "reset": 1, "blocks": [], "hits": hits, "phrase": {}, **extra}


def _hit(step, piece, articulation="hard", velocity=127):
    return {"step": step, "piece": piece, "velocity": velocity,
            "articulation": articulation}


def test_every_web_kit_piece_has_a_dsl_lane():
    assert sorted(counting.PIECE_LANE) == sorted(WEB_KIT_PIECES)
    assert set(counting.PIECE_LANE.values()) <= set(LANE_ROLE)


def test_phrase_file_becomes_lanes():
    got = from_phrase_file(_file([
        _hit(0, "KICK_R"), _hit(3, "KICK_L"), _hit(6, "KICK_R"), _hit(11, "KICK_L"),
        _hit(4, "SNARE"), _hit(12, "SNARE"), _hit(7, "SNARE_GHOST", "ghost", 50),
        _hit(15, "SNARE_FLAM", "flam", 115),
        _hit(0, "CHINA_R", "normal", 100), _hit(8, "CHINA_R", "soft", 70),
    ]))
    assert got["lanes"] == {
        "kick": "x..x..x....x....",       # both feet on one lane, no accents
        "snare": "....x..o....x..f",
        "china": "X.......x.......",       # strong against soft keeps the accent
    }
    assert got["steps_per_bar"] == 16 and got["bars"] == 1


def test_phrase_file_bars_repeats_and_trims_the_loop():
    hits = [_hit(0, "KICK_R"), _hit(17, "KICK_L")]
    two = from_phrase_file(_file(hits, bars=2))["lanes"]["kick"]
    assert two == "x" + "." * 16 + "x" + "." * 14
    assert from_phrase_file(_file(hits, bars=2), bars=4)["lanes"]["kick"] == two * 2
    assert from_phrase_file(_file(hits, bars=2), bars=1)["lanes"]["kick"] == two[:16]


def test_phrase_file_rows_parse_as_dsl():
    got = from_phrase_file(_file([_hit(0, "KICK_R"), _hit(4, "TOM_2"),
                                  _hit(6, "HH_OPEN_2", "normal", 100)], steps=14))
    dsl = "@tempo 120\n[a] bars=1\ngrid 14\n" + format_rows(got["lanes"], 14)
    assert len(parse_dsl(dsl)["sections"][0]["lanes"]) == 3


@pytest.mark.parametrize("data, needle", [
    ({"format": "something-else"}, "not a Drum Apparatus phrase file"),
    (_file([], version=2), "version 2"),
    (_file([_hit(0, "COWBELL")]), "unknown kit piece"),
    ({"format": "drum-apparatus-phrase", "version": 1}, "missing or has a bad field"),
])
def test_bad_phrase_files_are_refused(data, needle):
    with pytest.raises(CountingError, match=needle):
        from_phrase_file(data)


def test_phrase_file_from_disk_and_cli(tmp_path, capsys):
    path = tmp_path / "riff.phrase.json"
    path.write_text(json.dumps(_file([_hit(0, "KICK_R"), _hit(3, "KICK_L")])),
                    encoding="utf-8")
    assert from_phrase_file(str(path))["lanes"]["kick"].startswith("x..x")
    assert counting.main(["--file", str(path), "--bars", "2"]) == 0
    assert "(2 bars)" in capsys.readouterr().out
    assert counting.main(["--file", str(tmp_path / "nope.json")]) == 1
    assert "could not read" in capsys.readouterr().err


# ---- the riff reader names the counting it finds ------------------------------

def test_riff_report_carries_the_counting(tmp_path):
    import struct
    import subprocess
    import sys as _sys

    sr, tempo = 8000, 120
    step = 60.0 / tempo / 4                      # one 16th
    n = int(sr * step * 32)                      # two bars
    samples = [0.0] * n
    for bar in (0, 1):
        for s in (0, 3, 6, 11):                  # 3+3+5+5
            i = int((bar * 16 + s) * step * sr)
            for j in range(40):
                samples[i + j] = 0.9
    data = struct.pack("<%dh" % n, *(int(v * 32767) for v in samples))
    wav = tmp_path / "gtr.wav"
    wav.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt "
                    + struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16)
                    + b"data" + struct.pack("<I", len(data)) + data)
    rpp = tmp_path / "song.rpp"
    rpp.write_text(
        '<REAPER_PROJECT 0.1\n  TEMPO 120 4 4 0\n  <TRACK {A}\n    NAME GTR\n'
        '    <ITEM\n      POSITION 0\n      LENGTH 4\n      <SOURCE WAVE\n'
        '        FILE "gtr.wav"\n      >\n    >\n  >\n>\n', encoding="utf-8")
    skill = Path(__file__).resolve().parent.parent
    r = subprocess.run([_sys.executable, "-m", "drumgen.riff", str(rpp), "GTR", "2", "0"],
                       cwd=skill, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("counting: ") == 3
    assert "counting: 3+3+5+5, every bar" in r.stdout
