"""reaperd.stamp_take and the stamp_phrase MCP tool, against a fake sender.
The real skill plans; nothing here needs REAPER."""

import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import reaper_mcp  # noqa: E402
import reaperd  # noqa: E402

PPQ, BAR, STEP = 960, 3840, 240
NAMES = {"36": "Kick", "38": "Snare", "52": "China"}


def take_data(bars=4, start_bar=2, grid_bars=2, num=4, denom=4):
    rows = []
    for bar in range(bars):
        for step, pitch, vel in ((0, 36, 104), (8, 36, 101), (10, 36, 107),
                                 (4, 38, 111), (12, 38, 114)):
            rows.append((bar * BAR + step * STEP, pitch, vel + bar))
    rows.sort()
    notes = [{"index": i, "ppq": t, "end_ppq": t + 120, "pitch": p, "velocity": v,
              "channel": 9} for i, (t, p, v) in enumerate(rows)]
    grid = [{"bar": start_bar + i, "ppq": (start_bar - 1 + i) * BAR,
             "end_ppq": (start_bar + i) * BAR, "num": num, "denom": denom}
            for i in range(grid_bars)]
    return {"notes": notes, "note_count": len(notes), "truncated": False,
            "ppq_per_quarter": PPQ, "note_names": NAMES, "bar_grid": grid,
            "item": {"start_ppq": 0, "end_ppq": bars * BAR}}


class Bridge:
    def __init__(self, data=None, write_ok=True):
        self.data = data or take_data()
        self.calls = []
        self.write_ok = write_ok

    def __call__(self, cmd_type, payload, timeout_ms):
        self.calls.append((cmd_type, payload))
        if cmd_type == "get_midi_notes":
            return {"ok": True, "data": self.data}
        if cmd_type == "stamp_notes" and self.write_ok:
            return {"ok": True, "data": {"deleted": len(payload["delete"]),
                                         "inserted": len(payload["insert"])}}
        return {"ok": False, "error": {"code": "STAMP_UNCONFIRMED"}}

    @property
    def writes(self):
        return [c for c in self.calls if c[0] != "get_midi_notes"]


def run(bridge, **kw):
    args = dict(track="Drums", mode="replace", start_bar=2, bars=2, phrase="3+3+5+5")
    args.update(kw)
    return reaperd.stamp_take(REPO, sender=bridge, **args)


# ---- AD: preview writes nothing ---------------------------------------------

def test_preview_reads_once_and_never_writes():
    bridge = Bridge()
    rc, lines, summary = run(bridge)
    assert rc == 0 and bridge.writes == [] and summary["applied"] is False
    assert bridge.calls[0][1]["bar_grid"] == {"start_bar": 2, "bars": 2}
    text = "\n".join(lines)
    assert "kick: 6 removed, 8 added, 0 kept" in text
    assert "bar   2  before  x... .... x.x. ...." in text
    assert "preview only: nothing was written" in text


def test_apply_sends_one_guarded_write():
    bridge = Bridge()
    rc, lines, summary = run(bridge, apply=True)
    assert rc == 0 and summary["applied"] is True
    (cmd, payload), = bridge.writes
    assert cmd == "stamp_notes" and payload["note_count"] == 20
    assert len(payload["delete"]) == 6 and len(payload["insert"]) == 8
    assert {n["pitch"] for n in payload["insert"]} == {36}
    assert "The project was not saved" in lines[-1]


def test_a_failed_write_is_reported():
    rc, lines, _ = run(Bridge(write_ok=False), apply=True)
    assert rc == 1 and "write FAILED" in lines[-1]


def test_lanes_and_parts_stamp_other_drums():
    data = take_data()
    data["notes"].append({"index": 20, "ppq": 4 * BAR - 120, "end_ppq": 4 * BAR,
                          "pitch": 52, "velocity": 115, "channel": 9})
    data["note_count"] = 21
    bridge = Bridge(data)
    rc, lines, summary = run(bridge, mode="merge", lanes=["china"],
                             parts={"B": {"china": "X"}}, apply=True)
    assert rc == 0, lines
    assert list(summary["counts"]) == ["china"]
    assert {n["pitch"] for n in bridge.writes[0][1]["insert"]} == {52}
    assert bridge.writes[0][1]["delete"] == []


def test_a_phrase_file_is_stamped(tmp_path):
    path = tmp_path / "p.phrase.json"
    path.write_text(json.dumps({
        "format": "drum-apparatus-phrase", "version": 1, "name": "p",
        "shortForm": "7+7+2", "stepsInBar": 16, "bars": 1, "reset": 1,
        "hits": [{"step": s, "piece": "KICK_R", "velocity": 127, "articulation": "hard"}
                 for s in (0, 7, 14)]}), encoding="utf-8")
    bridge = Bridge()
    rc, lines, summary = run(bridge, phrase=None, file=str(path), mode="gate")
    assert rc == 0, lines
    assert summary["after"]["kick"] == "x..............." * 2 and summary["insert"] == 0


@pytest.mark.parametrize("kw, needle", [
    ({"mode": None}, "pick a mode"),
    ({"phrase": None}, "one of the two"),
    ({"phrase": "3++5"}, "character 2"),
    ({"map_name": "No Such Kit"}, "unknown map"),
    ({"lanes": ["china"]}, "no 'china' lane"),
    ({"start_bar": 0}, "at least 1"),
])
def test_bad_requests_never_write(kw, needle):
    bridge = Bridge()
    rc, lines, _ = run(bridge, apply=True, **kw)
    assert rc == 1 and needle in lines[-1] and bridge.writes == []


def test_refusals_from_the_take_never_write():
    cases = [
        (take_data(bars=2), "reach outside the drum item"),
        ({**take_data(), "truncated": True}, "more than the read cap"),
        ({k: v for k, v in take_data().items() if k != "bar_grid"}, "Reload the bridge"),
    ]
    mixed = take_data()
    mixed["bar_grid"][1].update(num=7, denom=8, end_ppq=2 * BAR + BAR * 7 // 8)
    cases.append((mixed, "bar 3 is 7/8"))
    for data, needle in cases:
        bridge = Bridge(data)
        rc, lines, _ = run(bridge, apply=True)
        assert rc == 1 and needle in lines[-1], lines
        assert bridge.writes == []


def test_nothing_to_change_does_not_write():
    bridge = Bridge()
    rc, lines, _ = run(bridge, mode="gate", phrase="8+2+6", apply=True)
    assert rc == 0 and "nothing to change" in lines[-1] and bridge.writes == []


# ---- MCP --------------------------------------------------------------------

def call(arguments):
    resp = reaper_mcp.handle_message({
        "jsonrpc": "2.0", "method": "tools/call", "id": 1,
        "params": {"name": "stamp_phrase", "arguments": arguments}})
    return resp["result"]


def test_tool_is_listed_and_previews_by_default(monkeypatch):
    resp = reaper_mcp.handle_message({"jsonrpc": "2.0", "method": "tools/list", "id": 1})
    tool = {t["name"]: t for t in resp["result"]["tools"]}["stamp_phrase"]
    assert tool["inputSchema"]["required"] == ["track", "mode", "start_bar", "bars"]
    assert "ONLY" in tool["description"] and "PREVIEWS" in tool["description"]

    bridge = Bridge()
    monkeypatch.setattr(reaper_mcp, "BRIDGE_ROOT", REPO)
    monkeypatch.setattr(reaper_mcp.reaperd, "status_ok", lambda **kw: True)
    monkeypatch.setattr(reaper_mcp, "_render_sender", lambda dry=False: bridge)
    args = {"track": "Drums", "mode": "replace", "start_bar": 2, "bars": 2,
            "phrase": "3+3+5+5"}
    body = json.loads(call(args)["content"][0]["text"])
    assert body["ok"] and body["applied"] is False and bridge.writes == []
    json.loads(call({**args, "apply": "yes"})["content"][0]["text"])
    assert bridge.writes == []                      # only a real true applies
    body = json.loads(call({**args, "apply": True})["content"][0]["text"])
    assert body["applied"] is True and len(bridge.writes) == 1


def test_tool_needs_reaper_and_a_track(monkeypatch):
    assert call({})["isError"] is True
    monkeypatch.setattr(reaper_mcp.reaperd, "status_ok", lambda **kw: False)
    out = call({"track": "Drums", "mode": "gate", "start_bar": 1, "bars": 1,
                "phrase": "4+4"})
    assert out["isError"] is True and "REAPER_DOWN" in out["content"][0]["text"]


# ---- a known kit is recognised from the take's own note names ----------------

MONARCH_NAMES = {"24": "Kick", "28": "Snare Rimshot", "38": "Rack 1", "37": "Rack 2",
                 "36": "Floor L", "35": "Floor R1", "49": "Left Crash",
                 "54": "Right Crash", "56": "China", "51": "Splash",
                 "62": "Ride Bow Tip", "63": "Ride Bell Tip"}


def test_a_known_kit_is_recognised_and_uses_its_velocity_rules(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")  # the Monarch bands live in metal
    from drumgen.groovekit import VOICE_PROFILE
    data = take_data()
    for n in data["notes"]:
        n["pitch"] = 24 if n["pitch"] == 36 else 28
    data["note_names"] = MONARCH_NAMES
    b = Bridge(data)
    rc, lines, summary = run(b, apply=True)
    assert rc == 0 and any("RS Monarch" in l for l in lines)
    lo, hi = VOICE_PROFILE["RS Monarch"]["kick_vel"]
    new = b.writes[0][1]["insert"]
    assert new and all(lo <= n["velocity"] <= hi for n in new)


def test_an_unknown_kit_is_not_guessed():
    b = Bridge()                       # three GM-ish names: too few to call
    rc, lines, _ = run(b)
    assert rc == 0 and not any("recognised" in l for l in lines)


def test_humanize_recognises_a_known_kit_too(monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")  # the Monarch bands live in metal
    from drumgen.groovekit import VOICE_PROFILE
    data = take_data()
    for n in data["notes"]:
        n["pitch"] = 24 if n["pitch"] == 36 else 28
    data["note_names"] = MONARCH_NAMES
    b = Bridge(data)
    rc, lines, _ = reaperd.humanize_take(REPO, track="Drums", dry_run=True, sender=b)
    assert rc == 0 and any("RS Monarch" in l for l in lines) and not b.writes
    b2 = Bridge(data)
    b2.write_ok = False
    reaperd.humanize_take(REPO, track="Drums", sender=b2)
    lo, hi = VOICE_PROFILE["RS Monarch"]["kick_vel"]
    kicks = {n["index"] for n in data["notes"] if n["pitch"] == 24}
    vels = [e["velocity"] for e in b2.writes[0][1]["edits"] if e["index"] in kicks]
    # weak-foot hits may dip a few under the floor by design; none far below
    assert vels and min(vels) >= lo - 9 and max(vels) <= hi + 5
