"""count_grid (MCP) and `reaperd.py count`, run against the real drum skill.
Both are pure: no bridge, no REAPER."""

import json
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import reaper_mcp  # noqa: E402


@pytest.fixture
def real_skill(monkeypatch):
    monkeypatch.setattr(reaper_mcp, "BRIDGE_ROOT", REPO)


def call(arguments):
    resp = reaper_mcp.handle_message({
        "jsonrpc": "2.0", "method": "tools/call", "id": 1,
        "params": {"name": "count_grid", "arguments": arguments}})
    return resp["result"], json.loads(resp["result"]["content"][0]["text"])


def test_count_grid_is_listed():
    resp = reaper_mcp.handle_message({"jsonrpc": "2.0", "method": "tools/list", "id": 1})
    tools = {t["name"]: t for t in resp["result"]["tools"]}
    assert tools["count_grid"]["inputSchema"]["type"] == "object"
    assert "inserts nothing" in tools["count_grid"]["description"]
    assert "COUNTING" in tools["riff_grid"]["description"]


def test_count_grid_returns_rows_and_inserts_nothing(real_skill):
    result, body = call({"phrase": "3+3+5+5", "bars": 2,
                         "parts": {"B": {"china": "X"}}})
    assert not result.get("isError")
    assert body["ok"] is True and body["inserted"] is False
    assert body["reads_live_reaper_state"] is False
    assert "kick  | x..x ..x. ...x ....  x..x ..x. ...x .... |" in body["rows"]
    assert "china | .... ..X. ...X ....  .... ..X. ...X .... |" in body["rows"]


def test_count_grid_reads_a_phrase_file(real_skill, tmp_path):
    path = tmp_path / "p.phrase.json"
    path.write_text(json.dumps({
        "format": "drum-apparatus-phrase", "version": 1, "name": "p",
        "shortForm": "7+7+2", "stepsInBar": 16, "bars": 1, "reset": 1,
        "hits": [{"step": 0, "piece": "KICK_R", "velocity": 127, "articulation": "hard"},
                 {"step": 7, "piece": "KICK_L", "velocity": 127, "articulation": "hard"}],
    }), encoding="utf-8")
    _, body = call({"file": str(path), "bars": 2})
    assert "kick | x... ...x .... ....  x... ...x .... .... |" in body["rows"]


@pytest.mark.parametrize("arguments, needle", [
    ({}, "ONE source"),
    ({"phrase": "3+3", "file": "x.json"}, "ONE source"),
    ({"phrase": "3+3", "parts": "A.kick=x"}, "parts must be an object"),
    ({"phrase": "3++5"}, "character 2"),
    ({"phrase": "3+3", "parts": {"A": {"didgeridoo": "x"}}}, "unknown lane"),
])
def test_count_grid_errors_are_structured(real_skill, arguments, needle):
    result, body = call(arguments)
    assert result["isError"] is True and body["ok"] is False
    assert needle in body["error"]["details"]


def test_cli_count_prints_rows():
    r = subprocess.run(
        [sys.executable, os.path.join(REPO, "reaperd.py"), "--bridge-root", REPO,
         "count", "3+3+3+3+3", "--bars", "2", "--reset", "1"],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "lines up again after 15 bars" in r.stdout
    assert "kick | x..x ..x. .x.. x..x  x..x ..x. .x.. x..x |" in r.stdout
    bad = subprocess.run(
        [sys.executable, os.path.join(REPO, "reaperd.py"), "--bridge-root", REPO,
         "count", "3++5"], capture_output=True, text=True, timeout=60)
    assert bad.returncode == 1 and "character 2" in bad.stderr
