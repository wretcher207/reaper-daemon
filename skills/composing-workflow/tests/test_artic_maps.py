"""artic on any instrument map: plain maps, absolute note names, momentary keys."""
import copy
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from composer import artic, measure  # noqa: E402

BPM = 120


def _played(ev):
    return [e for e in ev if not e.get("ks")]


def test_plain_maps_render_without_keyswitches():
    ev, _ = artic.render("4f 4fs 8lr", instrument="nolly", bpm=BPM)
    assert not [e for e in ev if e.get("ks")]
    assert [e["pitch"] for e in ev] == [37, 37, 37]          # matched to Argent 28
    assert artic.ks_pitch_set("nolly") == set()
    ev, _ = artic.render("8sus 8st:G", instrument="plain-guitar", bpm=BPM)
    assert [e["pitch"] for e in ev] == [40, 43]
    with pytest.raises(ValueError, match="unknown tag"):
        artic.render("16pm", instrument="plain-guitar", bpm=BPM)


def test_letters_stay_relative_to_e_without_a_key():
    ev, _ = artic.render("8sus:A 8sus", instrument="argent", bpm=BPM, jitter_ms=0)
    assert [e["pitch"] for e in _played(ev)] == [33, 28]


def test_key_makes_letters_absolute_sounding_names():
    # plain guitar at concert pitch: A minor roots on A2 (45)
    ev, _ = artic.render("4lr 4lr:C 4lr:E 4lr:G", instrument="plain-guitar", bpm=BPM,
                         key="A minor")
    assert [e["pitch"] for e in ev] == [45, 48, 52, 55]
    # Argent sounds 3 semitones low: an A it SOUNDS is MIDI 36, a C# is 28
    ev, _ = artic.render("8sus:A 8sus:C#", instrument="argent", bpm=BPM, key="E minor")
    assert [artic.sounding_midi(e["pitch"], "argent") % 12
            for e in _played(ev)] == [9, 1]
    ev, _ = artic.render("16sus", instrument="argent", bpm=BPM, key="C# minor")
    assert _played(ev)[0]["pitch"] == 28                    # the owner's root
    with pytest.raises(ValueError, match="bad mode"):
        artic.render("16sus", instrument="argent", bpm=BPM, key="C# blues")


def test_render_respects_the_map_range():
    with pytest.raises(ValueError, match="outside 25..88"):
        artic.render("16sus:E+72", instrument="argent", bpm=BPM)


def test_momentary_keyswitch_is_held_for_the_note():
    m = copy.deepcopy(artic.load_map("umansky"))
    m["keyswitch_mode"] = "momentary"
    ev, _ = artic.render("8f 8f", instrument=m, bpm=BPM, root=37, jitter_ms=0)
    ks = [e for e in ev if e.get("ks")]
    notes = _played(ev)
    assert len(ks) == 2                                      # re-sent for every note
    assert ks[0]["duration"] == notes[0]["duration"]


def test_length_rules_come_from_the_style(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    assert artic.length_rules() == (12.0, 3.0)


def test_key_root_and_fundamental():
    assert artic.key_root("plain-bass", artic.note_pc("A")) == 33
    assert artic.key_root("umansky", artic.note_pc("C#")) == 37
    assert measure.fundamental({"peaks": [(41.2, 28.0, "E1", 1.0)]}) == 28.0
    assert measure.fundamental({"peaks": []}) is None
