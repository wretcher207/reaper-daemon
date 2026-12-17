"""Offline /focusmix analysis. No rendering, model dispatch or project writes."""
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import threading
import uuid

import mix_diagnosis as mix
import production_review as reviews


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _edges(x, hop):
    import numpy as np
    blocks = x[:len(x)//hop*hop].reshape(-1, hop, 2)
    rms = np.sqrt(np.mean(blocks**2, axis=(1, 2)))
    # A sustained tone already present at the left boundary is not an attack.
    return rms, np.maximum(0, np.diff(rms, prepend=rms[0]))


def _ranges(edges, rate, length, hop):
    """Prefer distinct strong attacks, falling back to a sustained active region."""
    import numpy as np
    master = edges[0][0]
    active = master >= max(1e-5, master.max()*.03)
    scores = np.zeros(len(master))
    for rms, rise in edges:
        scores += rise / max(rms.max(), 1e-8)
    candidates = np.flatnonzero(active & (scores >= .15))
    if not len(candidates):
        candidates = np.flatnonzero(active)
        scores = master
    width = round(.4*rate)
    starts = []
    for index in candidates[np.argsort(-scores[candidates], kind='stable')]:
        start = max(0, min(int(index)*hop - round(.1*rate), length-width))
        if all(abs(start-other) >= width for other in starts):
            starts.append(start)
            if len(starts) == 3:
                break
    if not starts:
        raise ValueError('No active master span above the analysis floor.')
    return [(start, start+width) for start in sorted(starts)]


def _measure(x, rate, hop, peak):
    import numpy as np
    _, rise = _edges(x, hop)
    index = int(rise.argmax())
    attack = index*hop if rise[index] >= .15*peak else None
    _, bands = mix.band_frames(x, rate)
    row = dict(attack_frame_in_span=attack, onset_strength=float(rise[index]/peak),
               band_dbfs=[[mix.db(v) for v in frame] for frame in bands])
    if attack is None:
        row['reason'] = 'No distinct rise above 15% of peak block RMS.'
    return row, bands


def _span(audio, edges, rate, hop, start, end, origin):
    import numpy as np
    rows, bands = zip(*(_measure(x[start:end], rate, hop, rms.max())
                        for x, (rms, _) in zip(audio, edges)))
    for i, row in enumerate(rows):
        attack = row['attack_frame_in_span']
        row.update(source_index=i, attack_project_s=None if attack is None else
                   origin+(start+attack)/rate)
    pairs = []
    for i, j in itertools.combinations(range(1, len(audio)), 2):
        a, b = (rows[k]['attack_frame_in_span'] for k in (i, j))
        active = [bands[k] >= max(1e-10, edges[k][0].max()**2*.001) for k in (i, j)]
        shared = (active[0] & active[1]).sum(axis=0)
        pair = dict(source_indices=[i, j], shared_frames=dict(zip(mix.LABELS, map(int, shared))),
                    second_minus_first_ms=None)
        if a is None or b is None:
            pair['reason'] = 'At least one attack is unresolved.'
        else:
            pair['second_minus_first_ms'] = round((b-a)*1000/rate, 3)
        pairs.append(pair)
    return dict(start_frame=start, end_frame=end, project_start_s=origin+start/rate,
                project_end_s=origin+end/rate, measurements=rows, pairs=pairs, observations=[])


def _compare(report, clips, listener, cancel):
    """One injected offline response, with P01 source and retrieval validation."""
    folder, _ = mix.stage_review({}, clips, '')
    sources = reviews.prepare(folder, count=len(clips))
    if cancel.is_set():
        raise ValueError('Focus cancelled.')
    rate = report['sample_rate']
    ranges = [(s['start_frame']/rate, s['end_frame']/rate) for s in report['spans']]
    text = listener(folder, ranges, cancel)
    verdict = reviews.validate(text, sources)
    report['listener'] = dict(mode='simulated', turn_id=uuid.uuid4().hex,
                              staged_hashes=[s.digest for s in sources], summary=verdict.text)
    report['outside_spans'] = []
    for row in verdict.results:
        for obs in row['observations']:
            a, b = obs['start_s'], obs['end_s']
            entry = dict(source_index=row['source_index'], uncertainty=row['uncertainty'],
                         detail=obs['detail'], project_start_s=report['start_seconds']+a,
                         project_end_s=report['start_seconds']+b)
            matched = False
            for span, (lo, hi) in zip(report['spans'], ranges):
                if max(a, lo) < min(b, hi):
                    span['observations'].append(entry)
                    matched = True
            if not matched:
                report['outside_spans'].append(entry)


def investigate(send, session, folder, *, names=None, cancel=None, listener=None):
    """Use only preloaded synthetic clips and an offline snapshot sender."""
    cancel = cancel or threading.Event()
    if session.state is None:
        raise ValueError('No frozen cache.')
    diagnosis, clips = mix.diagnose(send, names, session=session, cache_only=True, cancel=cancel)
    origin = diagnosis['start_seconds']
    duration = diagnosis['duration_seconds']
    audio = []
    rate = None
    for i, clip in enumerate(clips):
        spec = clip['spec']
        expected = 'isolated_track' if i else 'master_output'
        if (clip.get('kind') != 'synthetic' or clip['scope'] != expected or
                clip['guid'] != spec['guid'] or spec['start_seconds'] != origin or
                spec['duration_seconds'] != duration):
            raise ValueError('Expected aligned synthetic sources with verified scope.')
        x, sr = mix.listening.read(clip)
        if len(x) != round(duration*sr) or (rate is not None and sr != rate):
            raise ValueError('Mismatched source frames or rate.')
        rate = sr
        audio.append(x)
        source = diagnosis['sources'][i]
        source.update(source_id=uuid.uuid4().hex, source_index=i, role=clip['role'],
                      route=clip['route'], kind='synthetic', frames=len(x), channels=2,
                      warning=clip.get('warning', 'Downstream processing can change the balance.'))
    hop = round(rate*.005)
    edges = [_edges(x, hop) for x in audio]
    spans = [_span(audio, edges, rate, hop, a, b, origin)
             for a, b in _ranges(edges, rate, len(audio[0]), hop)]
    report = dict(diagnosis, schema_version=1, run_id=uuid.uuid4().hex,
                  created_at=datetime.now(timezone.utc).isoformat(), mode='offline',
                  sample_rate=rate, onset_hop_frames=hop, band_window_frames=rate//10,
                  band_hop_frames=rate//10//2, band_labels_hz=mix.LABELS, spans=spans,
                  captures=0, cache_hits=len(audio), external_turns=0, listener=None,
                  attribution=('Instrument attribution unresolved from master alone.'
                               if len(audio) == 1 else 'Shared energy cannot establish masking.'),
                  interpretation='Independent generated controls. No physical signal chain. '
                                 'Offsets compare strongest rises in each span at the stated resolution.',
                  without_warning='Removing a source can change bus compression and effects. '
                                  'Request /without separately to compare a suspect track.')
    if cancel.is_set():
        raise ValueError('Focus cancelled.')
    if listener is not None:
        _compare(report, clips, listener, cancel)
    session.sync(send, mix.listening.context(send), continuing=True)
    if cancel.is_set():
        raise ValueError('Focus cancelled.')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    for i, clip in enumerate(clips):
        data = clip['path'].read_bytes()
        if _sha(data) != clip['sha256']:
            raise ValueError('Source changed during analysis.')
        (folder/f'{i}.wav').write_bytes(data)
    path = folder/'focus.json'
    data = json.dumps(report, allow_nan=False, indent=2).encode()
    path.write_bytes(data)
    digest = _sha(data)
    (folder/'focus.sha256').write_text(digest, encoding='ascii')
    return path, digest


def replay(path, digest, index):
    """Resolve one half-open range from verified originals, master first."""
    data = path.read_bytes()
    if _sha(data) != digest:
        raise ValueError('Focus report changed.')
    report = json.loads(data)
    if (report['schema_version'] != 1 or type(index) is not int or
            not 0 <= index < len(report['spans']) <= 3):
        raise ValueError('Invalid focus version or span.')
    span = report['spans'][index]
    start, end = span['start_frame'], span['end_frame']
    result = []
    for i, source in enumerate(report['sources']):
        samples, rate = mix.listening.read(dict(path=path.parent/f'{i}.wav', sha256=source['sha256']))
        if rate != report['sample_rate'] or not 0 <= start < end <= len(samples):
            raise ValueError('Invalid replay range.')
        result.append(samples[start:end])
    return result
