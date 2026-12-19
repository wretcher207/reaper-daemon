"""Generated quality checks. Never read private audio."""
from pathlib import Path
import json
import shutil
import threading

import pytest

np = pytest.importorskip('numpy')
sf = pytest.importorskip('soundfile')

import console_codex as adapter
import console_listening as listening
import production_qc as qc
from tools.qc_benchmark import benchmark, tone, RATE, HALF


def test_benchmark(tmp_path):
    totals, cases = benchmark(tmp_path)
    assert not cases['clean'] and not any(row['misses'] for row in totals.values())
    assert cases['planned_rest'] == {'silence': 1}
    assert cases['hard_hit'] == {'jump': 2}
    assert cases['breakdown'] == {'level_change': 2}
    assert totals['clipping']['false_alarms'] == 1
    assert totals['jump']['false_alarms'] == 4
    assert totals['mono_loss']['hits'] == 1


@pytest.mark.parametrize('format', ['PCM_16', 'PCM_24', 'FLOAT', 'DOUBLE'])
def test_overlap(tmp_path, format):
    x = tone()
    x[HALF-2:HALF+4, 1] = 1
    path = tmp_path/'boundary.wav'
    sf.write(path, x, RATE, subtype=format)
    r = qc.scan(path, measure_loudness=False)
    assert r['frames_read'] == len(x)
    clips = [f for f in r['findings'] if f['detector'] == 'clipping']
    assert len(clips) == 1 and clips[0]['channel'] == 'right'
    assert clips[0]['sample'] == HALF-2 and clips[0]['samples'] == 6
    assert r['peak_sample'] == HALF-2 and 'true_peak' not in r
    json.dumps(r, allow_nan=False)


@pytest.mark.parametrize('kind', ['invalid', 'silent', 'broken'])
def test_no_verdict(tmp_path, kind):
    path = tmp_path/'bad.wav'
    if kind == 'broken':
        path.write_bytes(b'not sound')
    else:
        x = tone() if kind == 'invalid' else tone()*0
        if kind == 'invalid':
            x[HALF:HALF+4] = np.inf
        sf.write(path, x, RATE, subtype='FLOAT')
    r = qc.scan(path)
    assert not r['complete'] and not qc.excerpts(path, r)
    assert r['lufs_i'] is None
    json.dumps(r, allow_nan=False)


def test_cancel_and_bad_targets(tmp_path):
    event = threading.Event()
    event.set()
    with pytest.raises(ValueError, match='cancelled'):
        qc.scan(tmp_path/'none', cancel=event)
    for config in [dict(clip_samples=1.5), dict(jump=0), dict(lufs=float('nan')), dict(end_dbfs=True)]:
        with pytest.raises(ValueError):
            qc.Targets(**config)


def test_no_meter_no_claim(tmp_path, monkeypatch):
    path = tmp_path/'signal.wav'
    sf.write(path, tone(), RATE)
    monkeypatch.setattr(qc.shutil, 'which', lambda _: None)
    report = qc.scan(path, qc.Targets(lufs=-10))
    assert not report['complete'] and report['loudness_unavailable']


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='Needs FFmpeg')
def test_integrated(tmp_path):
    from tools.listening_test import loudness
    path = tmp_path/'full.wav'
    x = tone(6)
    x[:RATE*2] *= .2
    sf.write(path, x, RATE, subtype='FLOAT')
    r = qc.scan(path, qc.Targets(lufs=-10))
    assert r['lufs_i'] == pytest.approx(loudness(x, RATE), abs=.05)
    assert r['counts']['loudness'] == 1


def test_play_review_and_stale(tmp_path, monkeypatch):
    pytest.importorskip('scipy')
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'stage')
    path = tmp_path/'private name.wav'
    x = tone(20)
    x[[RATE, RATE*7, RATE*13, RATE*19], 0] = .95
    sf.write(path, x, RATE)
    before = path.read_bytes()
    slots, calls, played = {}, [], []

    def listen(folder, question, cancel):
        assert 'private name' not in question
        calls.append(folder)
        monkeypatch.setattr(adapter, 'STAGED', folder)
        monkeypatch.setattr(adapter, 'BLIND', True)
        results = []
        for i in range(3):
            assert adapter.excerpt(dict(source_index=i))['content'][1]['type'] == 'audio'
            obs = dict(position='single', start_s=.2, end_s=.4, detail='Simulated observation.')
            results.append(dict(source_index=i, observations=[obs], uncertainty='high'))
        return json.dumps(dict(schema_version=1, results=results, summary='Check the excerpts.'))

    def run(arg):
        listening.handle('/qc '+arg, slots, print, threading.Event(), None, arrangement_listener=listen)

    monkeypatch.setattr(listening, 'play', lambda file, cancel: played.append(sf.info(file).duration))
    run(f'file "{path}" | {{"jump": 0.7}}')
    run('play 1')
    assert not calls and played == [4]
    run('review')
    assert len(calls) == 1
    report = slots['qc'][1]
    assert report['seconds_heard'] == 12 and report['duration'] == 20 and report['unheard_ranges']
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        run('review')
    sf.write(path, tone(), RATE)
    with pytest.raises(ValueError, match='changed'):
        run('play 1')
