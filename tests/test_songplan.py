import copy
import os
import subprocess
import sys

import pytest

import songplan as sp

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def catalog_only(monkeypatch):
    """Tests see the shipped catalog, never this machine's saved sounds."""
    real = sp.inst.load_library
    monkeypatch.setattr(sp.inst, "load_library",
                        lambda root, include_user=True: real(root, include_user=False))

SHEET = {
    "title": "Test Pattern", "tempo": 140, "key": "E",
    "parts": {"drums": "monarch-drums", "guitar_l": "argent-l", "guitar_r": "argent-r",
              "bass": "nolly-bass", "layers": {"pad": "nolly-bass"}},
    "sections": [
        {"name": "intro", "bars": 2, "energy": 2, "feel": "mf",
         "drums": {"lanes": {"kick": "X.......X.......", "snare": "........X......."}},
         "layers": {"pad": [{"time": 0, "duration": 8, "pitch": 40, "velocity": 90}]}},
        {"name": "verse", "bars": 3, "energy": 4, "feel": "f",
         "drums": {"lanes": {"kick": "XxXxXxXxXxXxXxXx", "snare": "....X.......X..."}},
         "riff": ["Xxx.Xx.xXx.xXxx.", "Xx_.mx.xXx.v_k_."],
         "layers": {"pad": [{"time": 2, "duration": 4, "pitch": 43, "velocity": 80}]}},
        {"name": "outro", "bars": 1},
    ],
}


def sheet(**changes):
    s = copy.deepcopy(SHEET)
    s.update(changes)
    return s


def test_good_sheet_has_no_problems():
    assert sp.check(sheet(), REPO) == []


@pytest.mark.parametrize("mutate,expect", [
    (lambda s: s.update(tempo=12), "tempo"),
    (lambda s: s.update(meter="7/3"), "meter"),
    (lambda s: s.update(meter="4-4"), "meter"),
    (lambda s: s.update(title=""), "title"),
    (lambda s: s.update(sections=[]), "at least one section"),
    (lambda s: s["parts"].update(drums="no-such-kit"), "no instrument named"),
    (lambda s: s["sections"][0].update(bars=0), "bars must be"),
    (lambda s: s["sections"][0].update(feel="loud"), "feel must be"),
    (lambda s: s["sections"][0].update(energy=9), "energy"),
    (lambda s: s["sections"][0]["drums"]["lanes"].update(cowbell="X..."), "drums"),
    (lambda s: s["sections"][1].update(riff=["XXX"]), "riff"),
    (lambda s: s["sections"][1].update(name="intro"), "unique"),
    (lambda s: s["sections"][0]["layers"]["pad"][0].update(duration=9), "past the end"),
    (lambda s: s["sections"][0].update(layers={"lead": []}), "not named in parts.layers"),
    (lambda s: s["sections"][0]["layers"]["pad"][0].update(pitch=10), "outside"),
    (lambda s: s.update(guitar_map="banjo"), "guitar map"),
])
def test_problems_are_named(mutate, expect):
    s = sheet()
    mutate(s)
    problems = sp.check(s, REPO)
    assert any(expect in p for p in problems), problems


def test_check_reports_every_problem_at_once():
    s = sheet(tempo=12, meter="5/3")
    s["sections"][0]["feel"] = "loud"
    assert len(sp.check(s, REPO)) >= 3


def test_structure_tiles_and_offsets():
    s = sheet()
    assert sp.section_starts(s) == [1, 3, 6]
    assert sp.total_bars(s) == 6
    bars = sp.riff_bars(s)
    assert bars == [sp.REST_BAR, sp.REST_BAR, "Xxx.Xx.xXx.xXxx.", "Xx_.mx.xXx.v_k_.",
                    "Xxx.Xx.xXx.xXxx.", sp.REST_BAR]
    dsl = sp.drum_dsl(s)
    assert dsl.startswith("@meter 4/4\n@tempo 140\n[intro-1] bars=2 feel=mf")
    assert "[outro-3] bars=1 feel=mf\ngrid 16\nkick | ................ |" in dsl
    ev = sp.layer_events(s, "pad")
    assert [(e["time"], e["duration"], e["pitch"]) for e in ev] == [(0, 8, 40), (10, 4, 43)]


def test_approval_breaks_on_any_edit():
    s = sp.approve(sheet())
    assert sp.is_approved(s)
    assert "Approved" in sp.render_text(s)
    s["sections"][1]["bars"] = 4
    assert not sp.is_approved(s)
    assert "needs approval again" in sp.render_text(s)


def test_generators_render_the_combined_song(tmp_path):
    """The real engines, offline: the whole-song DSL and riff file both render."""
    s = sheet()
    dsl = tmp_path / "song.dsl"
    dsl.write_text(sp.drum_dsl(s), encoding="utf-8")
    riff = tmp_path / "riff.txt"
    riff.write_text("\n".join(sp.riff_bars(s)) + "\n", encoding="utf-8")
    drum = [sys.executable, os.path.join(REPO, "skills", "drum-apparatus", "groovegen.py"),
            "--dsl", str(dsl), "--map", "RS Monarch", "--out", str(tmp_path / "d.mid")]
    r = subprocess.run(drum, capture_output=True, text=True)
    if r.returncode and "@meter" in r.stderr:
        # A drum engine from before @meter: the 4/4 body must still render.
        dsl.write_text(sp.drum_dsl(s).split("\n", 1)[1], encoding="utf-8")
        r = subprocess.run(drum, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for part in ("guitar", "bass"):
        r = subprocess.run([sys.executable, os.path.join(REPO, "skills", "guitar-apparatus",
                            "shredgen.py"), "--bars-file", str(riff), "--part", part,
                            "--map", "argent_e", "--tempo", "140",
                            "--out", str(tmp_path / f"{part}.mid")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert (tmp_path / f"{part}.mid").stat().st_size > 100


class FakeRender:
    def __init__(self):
        self.calls = []

    def render_groove(self, br, **kw):
        self.calls.append(("drums", kw))
        return 0, "ok"

    def render_shred(self, br, **kw):
        sel = kw["track"]
        self.calls.append((sel.get("target_track_name", sel) if isinstance(sel, dict) else sel, kw))
        return 0, "ok"


def fake_sender(log, fail=()):
    def send(kind, payload, timeout_ms=30000):
        log.append((kind, payload))
        if kind in fail:
            return {"ok": False, "error": {"code": "BOOM"}}
        return {"ok": True, "data": {}}
    return send


def test_draft_refuses_unapproved_and_writes_nothing():
    log = []
    with pytest.raises(sp.SheetError, match="not approved"):
        sp.draft(sheet(), REPO, fake_sender(log), render=FakeRender())
    assert log == []


def test_draft_order_new_tab_first(tmp_path):
    log, render = [], FakeRender()
    rep = sp.draft(sp.approve(sheet()), REPO, fake_sender(log), render=render,
                   out_dir=str(tmp_path))
    kinds = [k for k, _ in log]
    assert kinds[:2] == ["new_project_tab", "set_tempo"]
    assert [p["name"] for k, p in log if k == "add_track"] == \
        ["drums", "guitar-l", "guitar-r", "bass", "pad"]
    assert [p["name"] for k, p in log if k == "add_region"] == ["intro", "verse", "outro"]
    assert [c[0] for c in render.calls] == ["drums", "guitar-l", "guitar-r", "bass"]
    assert render.calls[0][1]["kit_map"] == "RS Monarch"
    assert render.calls[1][1]["map_name"] == "argent_e"
    ev = [p for k, p in log if k == "insert_midi_events"][0]
    assert ev["time_unit"] == "beats" and ev["length_beats"] == 24
    # No chains are saved in the shipped catalog, so each track says what to do.
    assert len(rep["problems"]) == 5 and not rep["ok"]
    assert "instrument save" in rep["problems"][0]


def test_draft_stops_if_new_tab_fails():
    log, render = [], FakeRender()
    with pytest.raises(sp.SheetError, match="stopped before writing"):
        sp.draft(sp.approve(sheet()), REPO, fake_sender(log, fail={"new_project_tab"}),
                 render=render)
    assert [k for k, _ in log] == ["new_project_tab"] and render.calls == []


def test_mcp_song_plan_refuses_unapproved_draft_before_touching_reaper(tmp_path, monkeypatch):
    import json as _json
    import reaper_mcp as mcp
    path = tmp_path / "sheet.json"
    path.write_text(_json.dumps(sheet()), encoding="utf-8")
    monkeypatch.setattr(mcp.reaperd, "status_ok", lambda **kw: (_ for _ in ()).throw(
        AssertionError("asked REAPER before checking approval")))
    out = mcp._TOOL_BY_NAME["song_plan"]["handler"]({"action": "draft", "sheet": str(path)})
    assert out["isError"] and "not approved" in out["content"][0]["text"]
    out = mcp._TOOL_BY_NAME["song_plan"]["handler"]({"action": "approve", "sheet": str(path)})
    assert not out.get("isError")
    assert sp.is_approved(sp.load(str(path)))


def test_draft_warns_about_a_kit_that_needs_its_routing(tmp_path, monkeypatch):
    lib = sp.inst.load_library(REPO)
    lib["monarch-drums"] = dict(lib["monarch-drums"], chain="instrument-monarch-drums",
                                tags=["needs-rig"])
    monkeypatch.setattr(sp.inst, "load_library", lambda root: lib)
    rep = sp.draft(sp.approve(sheet()), REPO, fake_sender([]), render=FakeRender(),
                   out_dir=str(tmp_path))
    assert any("multi-output routing" in p for p in rep["problems"])


def test_draft_with_a_rig_sends_drum_midi_to_its_play_track(tmp_path, monkeypatch):
    lib = sp.inst.load_library(REPO)
    lib["monarch-drums"] = dict(lib["monarch-drums"], rig=str(tmp_path / "r.RTrackTemplate"),
                                play_track="Monarch", rig_tracks=["Monarch", "Kick"])
    monkeypatch.setattr(sp.inst, "load_library", lambda root, include_user=True: lib)
    monkeypatch.setattr(sp.inst, "load_rig",
                        lambda root, send, name: (lib[name], [{}, {}], "{rig-monarch}"))
    log, render = [], FakeRender()
    rep = sp.draft(sp.approve(sheet()), REPO, fake_sender(log), render=render,
                   out_dir=str(tmp_path))
    assert "drums" not in [p["name"] for k, p in log if k == "add_track"]
    assert render.calls[0][1]["track"] == {"target_track_guid": "{rig-monarch}"}
    assert not any("drums:" in p for p in rep["problems"])


# --- meters ---------------------------------------------------------------------

@pytest.mark.parametrize("meter,steps,beats", [
    ("4/4", 16, 4), ("3/4", 12, 3), ("6/8", 12, 3), ("12/8", 24, 6),
    ("5/4", 20, 5), ("7/8", 14, 3.5), ("2/4", 8, 2)])
def test_meters_set_steps_per_bar_and_the_drum_header(meter, steps, beats):
    s = sheet(meter=meter)
    for sec in s["sections"]:
        sec.pop("layers", None)
        if "drums" in sec:
            sec["drums"] = {"lanes": {"kick": "X" + "." * (steps - 1),
                                      "snare": "." * (steps // 2) + "X" + "." * (steps - steps // 2 - 1)}}
        if "riff" in sec:
            sec["riff"] = ["X" + "x" * (steps - 1)]
    s["parts"]["layers"] = {}
    assert sp.check(s, REPO) == []
    assert sp.steps_per_bar(s) == steps and sp.bar_beats(s) == beats
    dsl = sp.drum_dsl(s).splitlines()
    assert dsl[0] == f"@meter {meter}" and dsl[1] == "@tempo 140"
    assert f"grid {steps}" in dsl
    assert f"kick | {'.' * steps} |" in dsl  # the resting outro
    assert sp.riff_bars(s)[-1] == "." * steps


def test_riff_bar_length_follows_the_meter():
    s = sheet(meter="7/8")  # the 16-cell riff no longer fits a 14-step bar
    assert any("riff" in p for p in sp.check(s, REPO))


def test_layer_offsets_follow_the_meter():
    s = sheet(meter="6/8")
    s["sections"][0]["layers"]["pad"][0]["duration"] = 6
    ev = sp.layer_events(s, "pad")
    assert [e["time"] for e in ev] == [0, 2 * 3 + 2]


def test_draft_writes_the_meter_and_hands_it_to_the_riff_engine(tmp_path):
    s = sheet(meter="6/8")
    for sec in s["sections"]:
        sec.pop("layers", None)
        if "drums" in sec:
            sec["drums"] = {"lanes": {"kick": "X..........."}}
        if "riff" in sec:
            sec["riff"] = ["Xxx.Xx.xXx.x"]
    s["parts"].pop("layers")
    log, render = [], FakeRender()
    sp.draft(sp.approve(s), REPO, fake_sender(log), render=render, out_dir=str(tmp_path))
    marker = [p for k, p in log if k == "set_tempo_marker"]
    assert marker == [{"position": {"type": "bar", "bar": 1}, "bpm": 140,
                       "numerator": 6, "denominator": 8}]
    assert render.calls[0][1]["dsl_text"].startswith("@meter 6/8\n")
    assert all(kw["meter"] == "6/8" for name, kw in render.calls[1:])


# --- chord parts (keys engine) -----------------------------------------------------

def keys_sheet(**changes):
    s = sheet(**changes)
    s["parts"]["keys"] = "nolly-bass"  # any catalog instrument stands in
    s["sections"][0]["chords"] = "Em | C"
    s["sections"][0]["parts"] = {"keys": {"pattern": "pad", "voicing": "spread"}}
    s["sections"][1]["parts"] = {"keys": {"pattern": "arp", "chords": "Em | D", "range": "48-72",
                                         "dynamic": "mp"}}
    return s


@pytest.fixture
def keys_installed(tmp_path, monkeypatch):
    engine = tmp_path / "keysgen.py"
    engine.write_text("# fake keys engine\n")
    monkeypatch.setattr(sp, "keys_engine", lambda root: str(engine))
    return engine


def test_chord_parts_check_clean(keys_installed):
    assert sp.check(keys_sheet(), REPO) == []
    assert "+keys (pad, spread)" in sp.render_text(keys_sheet())


def test_chord_parts_need_the_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "keys_engine", lambda root: str(tmp_path / "none.py"))
    assert any("keys engine" in p for p in sp.check(keys_sheet(), REPO))


@pytest.mark.parametrize("mutate,expect", [
    (lambda s: s["sections"][0]["parts"]["keys"].update(pattern="waltz"), "pattern must be"),
    (lambda s: s["sections"][0].pop("chords"), "chord chart"),
    (lambda s: s["sections"][0]["parts"].update(organ={}), "not a chord part"),
    (lambda s: s["sections"][1]["parts"]["keys"].update(range="90-40"), "range"),
    (lambda s: s["sections"][1]["parts"]["keys"].update(dynamic="loud"), "dynamic"),
    (lambda s: s["sections"][1]["parts"]["keys"].update(octave=2), "unknown setting"),
    (lambda s: s["parts"].update(organ="no-such-organ"), "no instrument named"),
    (lambda s: s["parts"]["layers"].update(keys="nolly-bass"), "both a chord part"),
])
def test_chord_part_problems_are_named(keys_installed, mutate, expect):
    s = keys_sheet()
    mutate(s)
    assert any(expect in p for p in sp.check(s, REPO)), sp.check(s, REPO)


def test_existing_sheets_have_no_chord_parts():
    assert sp.chord_parts(sheet()) == {}


def test_draft_renders_each_chord_section_through_the_keys_engine(tmp_path, keys_installed):
    calls = []

    class Render(FakeRender):
        def render_keys(self, br, **kw):
            calls.append(kw)
            return 0, "ok"

    s = keys_sheet(key="E phrygian")
    log = []
    sp.draft(sp.approve(s), REPO, fake_sender(log), render=Render(), out_dir=str(tmp_path))
    assert "keys" in [p["name"] for k, p in log if k == "add_track"]
    assert [(c["chords"], c["bars"], c["pattern"], c["position"]["bar"]) for c in calls] == [
        ("Em | C", 2, "pad", 1), ("Em | D", 3, "arp", 3)]
    assert calls[0]["key"] == "E" and calls[0]["mode"] == "phrygian"
    assert calls[0]["meter"] == "4/4" and calls[0]["voicing"] == "spread"
    assert calls[1]["note_range"] == "48-72" and calls[1]["dynamic"] == "mp"
    assert calls[0]["dynamic"] == "mf"  # the section's feel when the part says none


def test_render_keys_builds_the_engine_command_line(tmp_path, monkeypatch):
    import reaperd
    root = tmp_path
    (root / "skills" / "keys-apparatus").mkdir(parents=True)
    (root / "skills" / "keys-apparatus" / "keysgen.py").write_text("# fake\n")
    seen = []

    class Proc:
        returncode, stdout, stderr = 0, "keysgen: 12 notes", ""

    monkeypatch.setattr(reaperd.subprocess, "run", lambda argv, **kw: seen.append(argv) or Proc())
    sent = []
    rc, msg = reaperd.render_keys(
        str(root), track={"target_track_name": "pad"}, chords="Am | F | C | G", bars=8,
        pattern="pad", meter="6/8", key="A", mode="aeolian", voicing="spread",
        note_range="48-72", tempo=90, seed=7, dynamic="mp",
        position={"type": "bar", "bar": 9},
        sender=lambda kind, payload, ms: sent.append((kind, payload)) or {"ok": True})
    assert rc == 0, msg
    argv = seen[0]
    assert argv[1].endswith("keysgen.py")
    opts = dict(zip(argv[2::2], argv[3::2]))
    assert opts == {"--chords": "Am | F | C | G", "--meter": "6/8", "--bars": "8",
                    "--pattern": "pad", "--out": opts["--out"], "--key": "A",
                    "--mode": "aeolian", "--voicing": "spread", "--range": "48-72",
                    "--tempo": "90", "--seed": "7", "--dynamic": "mp"}
    assert sent[0][0] == "insert_midi_file"
    assert sent[0][1]["position"] == {"type": "bar", "bar": 9}


def test_render_keys_fails_clearly_without_the_engine(tmp_path):
    import reaperd
    rc, msg = reaperd.render_keys(str(tmp_path), track="pad", chords="Am", bars=1,
                                  pattern="pad", sender=lambda *a: {"ok": True})
    assert rc == 1 and "keys engine not found" in msg


# --- style defaults ---------------------------------------------------------------

def test_neutral_style_has_no_guitar_map_fallback(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    s = sheet()
    s["parts"]["guitar_l"] = s["parts"]["guitar_r"] = "nolly-bass"  # no guitar map
    assert sp.guitar_map_for(s, sp.inst.load_library(REPO), REPO) is None
    assert any("riffs need a guitar map" in p for p in sp.check(s, REPO))


def test_metal_style_keeps_argent_e_as_the_fallback(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    s = sheet()
    s["parts"]["guitar_l"] = s["parts"]["guitar_r"] = "nolly-bass"
    assert sp.guitar_map_for(s, sp.inst.load_library(REPO), REPO) == "argent_e"
