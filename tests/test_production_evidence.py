"""Offline evidence tests. No project, listener, or personal recordings."""
import hashlib
import json
import shutil
import subprocess

import pytest

import console_listening as listening
import production_evidence as evidence


@pytest.fixture
def make_pair(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    if not shutil.which("ffmpeg"):
        pytest.skip("Audio integration needs FFmpeg")
    monkeypatch.setattr(listening, "ROOT", tmp_path / "listening")

    def make(rate=48000, identical=False, fade=False):
        t = np.arange(rate * 4) / rate
        sources = []
        for i in range(2):
            hz = 440 if identical or not i else 660
            x = np.sin(2*np.pi*t*hz) * (t >= (0 if identical else i*.25))
            if fade:
                x = .3*np.sin(2*np.pi*220*(i+1)*t)*np.sin(np.pi*t/2)**2
            path = listening.new_folder() / "original.wav"
            sf.write(path, np.column_stack([x, -x]) * (.2 if identical else .2/(1+i)),
                     rate, subtype="PCM_24")
            sources.append(dict(path=path, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                spec=dict(start_seconds=10+i*20, duration_seconds=4),
                                scope="master_output", kind="synthetic", guid=None, note=None))
        pair = listening.match_samples(*(listening.read(s)[0] for s in sources), rate)
        staged = listening.stage(sources[0], pair, blind=True)
        return sources, pair, staged
    return make


@pytest.mark.parametrize("rate,identical", [(48000, False), (44100, True)])
def test_round_trip(tmp_path, make_pair, monkeypatch, rate, identical):
    sources, pair, staged = make_pair(rate, identical)
    receipt = evidence.record_pair(tmp_path / "runs", sources, pair, staged)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected process"))
    replay = evidence.load_verified(receipt)
    assert replay.full == pair[0] / "AB.wav"
    assert replay.staged == staged / "clip.wav"
    assert replay.manifest["full"]["frames"] == rate*8 + rate//2
    assert replay.manifest["presentation"]["frames"] == 272000
    assert str(tmp_path) not in receipt.path.read_text()
    assert replay.sources[0]["source_id"] != replay.sources[1]["source_id"]
    assert evidence.map_time(replay, 5.25) == (replay.sources[1]["source_id"], 30.75)
    assert evidence.map_time(replay, 4) is None
    assert set(json.loads((staged / "clip.json").read_text())) == {"sha256"}
    assert replay.blind() == {"sha256": hashlib.sha256(replay.staged.read_bytes()).hexdigest()}
    for f in (replay.full, replay.staged, sources[0]["path"], receipt.path):
        original = f.read_bytes()
        f.write_bytes(original + b"x")
        with pytest.raises(ValueError):
            evidence.load_verified(receipt)
        f.write_bytes(original)
    replay.full.unlink()
    with pytest.raises(ValueError):
        evidence.load_verified(receipt)


def test_time_boundaries_without_dsp():
    replay = evidence.Replay(dict(
        presentation=dict(rate=32000, frames=272000, separator_frames=16000),
        sources=[dict(source_id="B", start_seconds=48), dict(source_id="A", start_seconds=1)]),
        None, None)
    assert evidence.map_time(replay, 0) == ("B", 48)
    assert evidence.map_time(replay, 3.99996875) == ("B", 51.99996875)
    assert evidence.map_time(replay, 4.49999) is None
    assert evidence.map_time(replay, 4.5) == ("A", 1)
    for t in (True, -1, 8.5, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            evidence.map_time(replay, t)


def test_parser_without_dsp(tmp_path):
    path = tmp_path / "pair.json"
    for version in (True, 2, 1.0, "1"):
        raw = json.dumps(dict(schema_version=version, run_id=tmp_path.name,
                              sources=[{}, {}], presentation={}, full={})).encode()
        path.write_bytes(raw)
        with pytest.raises(ValueError, match="incompatible"):
            evidence.load_verified(evidence.Receipt(path, hashlib.sha256(raw).hexdigest()))
    root = tmp_path / "listening"
    root.mkdir()
    for relative in ("../pair.json", str(path), "nested/../../pair.json"):
        with pytest.raises(ValueError):
            evidence._file(root, relative)


def test_reject_bad_pair(tmp_path, make_pair):
    import soundfile as sf
    sources, pair, staged = make_pair()
    runs = tmp_path / "runs"

    def record():
        return evidence.record_pair(runs, sources, pair, staged)

    with pytest.raises(ValueError, match="Wrong source"):
        evidence.record_pair(runs, sources[::-1], pair, staged)
    path = pair[0] / "AB.wav"
    raw = path.read_bytes()
    x, rate = sf.read(path)
    x[rate*4] = .1
    sf.write(path, x, rate, subtype="PCM_24")
    with pytest.raises(ValueError, match="silent half-second"):
        record()
    x[rate*4:] = 0
    sf.write(path, x, rate, subtype="PCM_24")
    with pytest.raises(ValueError, match="Silent half"):
        record()
    sf.write(path, x[:, 0], rate, subtype="PCM_24")
    with pytest.raises(ValueError, match="stereo"):
        record()
    sf.write(path, x[:-1], rate, subtype="PCM_24")
    with pytest.raises(ValueError, match="equal halves"):
        record()
    sf.write(path, x * float("nan"), rate, subtype="FLOAT")
    with pytest.raises(ValueError, match="Unusable"):
        record()
    path.write_bytes(raw)
    clip = staged / "clip.wav"
    audio, sr = sf.read(clip)
    sf.write(clip, audio[::-1], sr, subtype="PCM_16")
    with pytest.raises(ValueError, match="blind metadata"):
        record()
    (staged / "clip.json").write_text(json.dumps({"sha256": hashlib.sha256(clip.read_bytes()).hexdigest()}))
    with pytest.raises(ValueError, match="Preview"):
        record()
    assert not runs.exists()


def test_fades_and_reordered_sources(tmp_path, make_pair):
    sources, _, _ = make_pair(fade=True)
    sources.reverse()
    pair = listening.match_samples(*(listening.read(s)[0] for s in sources), 48000)
    staged = listening.stage(sources[0], pair, blind=True)
    receipt = evidence.record_pair(tmp_path / "runs", sources, pair, staged)
    replay = evidence.load_verified(receipt)
    assert replay.sources[0]["sha256"] == sources[0]["sha256"]
    assert evidence.map_time(replay, 0)[1] == 30
    assert evidence.map_time(replay, 4.5)[1] == 10
    blind = evidence.Replay({"presentation": replay.manifest["presentation"]}, None, replay.staged)
    assert blind.blind() == json.loads((staged / "clip.json").read_text())
    (staged / "clip.json").write_text(json.dumps(dict(blind.blind(), order="changed first")))
    with pytest.raises(ValueError, match="blind metadata"):
        evidence.load_verified(receipt)


def test_archived_pair_mcp_round_trip(make_pair, tmp_path, monkeypatch):
    """Real blind MCP subprocess, no network or Codex CLI."""
    import sys
    import threading
    import console_codex as adapter
    sources, pair, staged = make_pair()
    receipt = evidence.record_pair(tmp_path / "runs", sources, pair, staged)
    attempts = []
    def exchange(argv, request, cancel):
        server = next(v for v in argv if v.startswith("mcp_servers.reaper.args="))
        _, mode, path = json.loads(server.partition("=")[2])
        assert mode == "--blind" and path not in attempts
        from pathlib import Path
        schema = json.loads(Path(argv[argv.index("--output-schema")+1]).read_text())
        assert set(schema["required"]) == {"results", "schema_version"}
        assert not schema["additionalProperties"]
        attempts.append(path)
        assert str(staged) != path and str(tmp_path) not in request
        script = ("import sys,console_codex as c; c.BLIND=True; "
                  "c.STAGED=c.Path(sys.argv[1]); sys.exit(c.serve())")
        calls = [dict(id=1, jsonrpc="2.0", method="tools/list", params={}),
                 dict(id=2, jsonrpc="2.0", method="tools/call",
                      params=dict(name="listen_excerpt", arguments={"source_index": 0}))]
        result = subprocess.run([sys.executable, "-c", script, path], timeout=15, check=True,
                                input="".join(json.dumps(c)+"\n" for c in calls),
                                text=True, capture_output=True)
        catalog, served = map(json.loads, result.stdout.splitlines())
        assert [t["name"] for t in catalog["result"]["tools"]] == ["listen_excerpt"]
        blocks = served["result"]["content"]
        assert blocks[1]["type"] == "audio"
        assert "sha256" not in blocks[0]["text"]
        import base64
        assert base64.b64decode(blocks[1]["data"]) == (staged / "clip.wav").read_bytes()
        obs = [dict(position=p, start_s=.2, end_s=.4, detail="Test tone.")
               for p in ("first", "second")]
        return json.dumps(dict(schema_version=1, results=[
            dict(source_index=0, choice="tie", uncertainty="high", observations=obs)]))
    monkeypatch.setattr(adapter, "exchange", exchange)
    for _ in range(2):
        result = adapter.review_archived(receipt, threading.Event(), exe="unused", python=sys.executable)
        assert result.results[0]["choice"] == "tie"
    assert len(attempts) == 2
    assert not (staged / "served").exists()
