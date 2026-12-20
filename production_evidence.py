"""Offline, private evidence for one ordered blind A/B presentation.

Keep the Receipt with the local controller. Only the staged WAV and its
hash belong in the blind adapter. No bridge or model calls are made here.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
from uuid import uuid4

import console_listening as listening


@dataclass(frozen=True)
class Receipt:
    path: Path
    sha256: str


@dataclass(frozen=True)
class Replay:
    manifest: dict
    full: Path
    staged: Path

    @property
    def sources(self):
        return self.manifest["sources"]

    def blind(self):
        return {"sha256": self.manifest["presentation"]["sha256"]}


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _file(root, name):
    if not isinstance(name, (str, Path)) or not name or ".." in Path(name).parts:
        raise ValueError("Invalid artifact name")
    path = (root / name).resolve()
    if (not path.is_relative_to(root) or path != root / name
            or Path(name).is_absolute() or not path.is_file()):
        raise ValueError("Missing or invalid listening artifact")
    return path


def _audio(root, path, expected=None):
    import numpy as np
    import soundfile as sf
    name = Path(path).absolute().relative_to(root).as_posix()
    raw = _file(root, name).read_bytes()
    digest = _digest(raw)
    if expected is not None and expected != digest:
        raise ValueError("Source changed")
    with sf.SoundFile(BytesIO(raw)) as f:
        if f.channels != 2 or f.format != "WAV" or not 0 < f.frames <= 16.5*f.samplerate:
            raise ValueError("Expected short stereo WAV")
        x = f.read(always_2d=True)
        if len(x) != f.frames or not np.isfinite(x).all() or np.max(abs(x)) < 1e-6:
            raise ValueError("Unusable signal")
        return dict(file=name, sha256=digest, frames=len(x), rate=f.samplerate,
                    channels=2, subtype=f.subtype), x


def _halves(meta, x):
    from tools.listening_test import loudness
    rate = meta["rate"]
    gap = rate // 2
    n, odd = divmod(len(x)-gap, 2)
    if rate % 2 or odd or not rate <= n <= 8*rate or x[n:n+gap].any():
        raise ValueError("Expected equal halves and a silent half-second gap")
    parts = (x[:n], x[-n:])
    if any(abs(part).max() < 1e-6 for part in parts):
        raise ValueError("Silent half")
    levels = [loudness(part, rate) for part in parts]
    if not all(map(math.isfinite, levels)) or abs(levels[0]-levels[1]) > .1:
        raise ValueError("Loudness mismatch")
    meta.update(separator_frames=gap, matched_lufs=levels)
    return parts


def _source(root, clip, part, rate):
    import numpy as np
    meta, signal = _audio(root, clip["path"], clip["sha256"])
    spec = clip["spec"]
    start = spec["start_seconds"]
    duration = spec["duration_seconds"]
    if (type(duration) not in (int, float) or not math.isfinite(duration)
            or type(start) not in (int, float) or not math.isfinite(start) or start < 0
            or rate != meta["rate"] or part.shape != signal.shape
            or abs(duration*rate-len(part)) > 1):
        raise ValueError("Source timing mismatch")
    # match_samples applies a single attenuation then writes PCM24.
    peak = np.unravel_index(np.argmax(abs(signal)), signal.shape)
    gain = part[peak]/signal[peak]
    if not 0 < gain <= 1.000001 or np.max(abs(part-gain*signal)) > 2.1/2**23:
        raise ValueError("Wrong source or changed audio in pair")
    kind = clip.get("kind", "live" if clip.get("identity") else "archived")
    scope = clip["scope"]
    if kind not in ("synthetic", "archived", "external", "live"):
        raise ValueError("Invalid source kind")
    if scope not in ("master_output", "isolated_track") or (
            scope == "isolated_track" and not clip.get("guid")):
        raise ValueError("Unknown capture scope")
    if kind == "live":
        if not clip.get("identity") or any(clip.get(k) is None for k in (
                "revision", "routing_stamp", "media_stamp")):
            raise ValueError("Missing live capture stamps")
        if scope == "isolated_track" and clip.get("isolation_verified") is not True:
            raise ValueError("Unverified isolation")
    identity = [kind, clip.get("identity"), clip.get("guid"), start, meta["sha256"]]
    meta.update(source_id=uuid4().hex, kind=kind, scope=scope, start_seconds=start,
                identity_digest=_digest(json.dumps(identity, allow_nan=False).encode()),
                guid=clip.get("guid"), identity=clip.get("identity"),
                revision=clip.get("revision"), routing_stamp=clip.get("routing_stamp"),
                media_stamp=clip.get("media_stamp"), warnings=[clip["note"]] if clip.get("note") else [],
                isolation_verified=clip.get("isolation_verified"))
    return meta


def _check_blind(root, staged, preview):
    if staged.parent.parent != root or staged.name != "clip.wav":
        raise ValueError("Expected direct listening folder")
    meta = _file(root, (staged.parent / "clip.json").relative_to(root))
    raw = meta.read_bytes()
    if json.loads(raw.decode("utf-8-sig")) != {"sha256": preview["sha256"]}:
        raise ValueError("Expected blind metadata matching the preview")
    return _digest(raw)


def record_pair(runs, sources, pair, staged, *, root=None):
    """Verify two ordered clip dictionaries, match_samples result and blind stage."""
    import numpy as np
    import soundfile as sf
    root = Path(root or listening.ROOT).resolve()
    runs = Path(runs).resolve()
    if runs.is_relative_to(root) or len(sources) != 2:
        raise ValueError("Use a separate private directory and two sources")
    full, x = _audio(root, pair[0] / "AB.wav")
    preview, y = _audio(root, staged / "clip.wav")
    if full["subtype"] != "PCM_24" or preview["subtype"] != "PCM_16":
        raise ValueError("Unexpected pair encoding")
    preview["metadata_sha256"] = _check_blind(root, root / preview["file"], preview)
    parts = _halves(full, x)
    records = [_source(root, clip, part, full["rate"]) for clip, part in zip(sources, parts)]
    expected, rate = listening.preview_samples(x.copy(), full["rate"], True)
    # Use the stage writer's quantization, including very quiet fades.
    encoded = BytesIO()
    sf.write(encoded, expected, rate, format="WAV", subtype="PCM_16")
    encoded.seek(0)
    samples, _ = sf.read(encoded)
    if rate != preview["rate"] or not np.array_equal(samples, y):
        raise ValueError("Preview does not match the full pair")
    _halves(preview, y)
    preview.update(turn_id=uuid4().hex, source_index=0, expected_indices=[0], receipts=[])
    run_id = uuid4().hex
    manifest = dict(schema_version=1, run_id=run_id, mode="offline_pair", state="verified",
                    goal="Verify blind pair", scope="offline", parent_run_id=None,
                    limits=dict(renders=0, turns=0, edits=0), counters=dict(renders=0, turns=0, edits=0),
                    versions=dict(code="production_evidence.v1", model=None, prompt=None, feature=None),
                    terminal_reason="verified",
                    created_at=datetime.now(timezone.utc).isoformat(), sources=records,
                    full=full, presentation=preview)
    data = json.dumps(manifest, allow_nan=False, sort_keys=True, indent=2).encode()
    folder = runs / run_id
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / "pair.json"
    temp = folder / "pair.tmp"
    with temp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)
    return Receipt(path, _digest(data))


def load_verified(receipt, *, root=None):
    """Recheck the trusted receipt and all artifacts without DSP or subprocesses."""
    root = Path(root or listening.ROOT).resolve()
    if not receipt.path.is_file():
        raise ValueError("Missing receipt manifest")
    raw = receipt.path.read_bytes()
    if _digest(raw) != receipt.sha256:
        raise ValueError("Manifest changed")
    data = json.loads(raw)
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data["schema_version"] != 1 or data.get("run_id") != receipt.path.parent.name
            or not isinstance(data.get("sources"), list) or len(data["sources"]) != 2
            or not all(isinstance(data.get(k), dict) for k in ("full", "presentation"))):
        raise ValueError("Invalid or incompatible pair manifest")
    full, preview = data["full"], data["presentation"]
    for source in data["sources"]:
        if (not isinstance(source, dict) or not isinstance(source.get("source_id"), str)
                or type(source.get("start_seconds")) not in (int, float)
                or not math.isfinite(source["start_seconds"]) or source["start_seconds"] < 0):
            raise ValueError("Invalid source record")
    if data["sources"][0]["source_id"] == data["sources"][1]["source_id"]:
        raise ValueError("Duplicate source ID")
    for item in (full, preview):
        if (any(type(item.get(k)) is not int or item[k] <= 0
                for k in ("rate", "frames", "separator_frames"))
                or item["separator_frames"]*2 != item["rate"]
                or item["frames"] <= item["separator_frames"]
                or (item["frames"]-item["separator_frames"]) % 2):
            raise ValueError("Invalid pair timing")
    for item in [*data["sources"], full, preview]:
        if _digest(_file(root, item.get("file")).read_bytes()) != item.get("sha256"):
            raise ValueError("Listening artifact changed")
    staged = root / preview["file"]
    if _check_blind(root, staged, preview) != preview.get("metadata_sha256"):
        raise ValueError("Invalid blind metadata digest")
    return Replay(data, root / full["file"], staged)


def map_time(replay, seconds):
    """Return (private source ID, original seconds), or None inside the gap."""
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Invalid presentation time")
    meta = replay.manifest["presentation"]
    rate, gap, total = meta["rate"], meta["separator_frames"], meta["frames"]
    frame = int(Decimal(str(seconds))*rate)
    if frame >= total:
        raise ValueError("Outside presentation")
    half = (total-gap)//2
    if half <= frame < half+gap:
        return None
    second = frame >= half+gap
    source = replay.sources[int(second)]
    local = frame - (half+gap if second else 0)
    return source["source_id"], source["start_seconds"] + local/rate
