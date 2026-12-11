"""Riffs in meters other than 4/4: bar length, cell count, the MIDI time signature."""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, SKILL)

from guitargen import smf  # noqa: E402
import shredgen  # noqa: E402


@pytest.mark.parametrize("meter,steps", [("7/8", 14), ("6/8", 12), ("3/4", 12),
                                         ("5/4", 20), ("12/8", 24), ("4/4", 16)])
def test_steps_per_bar(meter, steps):
    assert shredgen.parse_meter(meter)[1] == steps


@pytest.mark.parametrize("bad", ["7/3", "x", "0/4", "7"])
def test_bad_meter(bad):
    with pytest.raises(ValueError):
        shredgen.parse_meter(bad)


@pytest.mark.parametrize("part", ["guitar", "bass"])
def test_seven_eight_riff_lands_on_its_own_grid(tmp_path, part):
    riff = tmp_path / "r.txt"
    riff.write_text("x.x.x.x.x.x.x.\nx..x..x.x.x.x.\n", encoding="utf-8")
    out = tmp_path / "o.mid"
    subprocess.run([sys.executable, os.path.join(SKILL, "shredgen.py"), "--bars-file",
                    str(riff), "--meter", "7/8", "--part", part, "--map", "argent_e",
                    "--tempo", "120", "--seed", "1", "--out", str(out)],
                   check=True, capture_output=True)
    data = out.read_bytes()
    i = data.find(b"\xff\x58")
    assert (data[i + 3], 2 ** data[i + 4]) == (7, 8)
    played = {n["pitch"] for n in smf.parse_smf(data)["notes"] if n["pitch"] > 20}
    starts = sorted({round(n["tick"] / 120) for n in smf.parse_smf(data)["notes"]
                     if n["pitch"] in played})
    assert starts == [0, 2, 4, 6, 8, 10, 12, 14, 17, 20, 22, 24, 26]


def test_meter_without_a_riff_file_is_refused(tmp_path):
    r = subprocess.run([sys.executable, os.path.join(SKILL, "shredgen.py"), "--riff",
                        "demo", "--meter", "7/8", "--out", str(tmp_path / "o.mid")],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "--bars-file" in (r.stderr + r.stdout)
