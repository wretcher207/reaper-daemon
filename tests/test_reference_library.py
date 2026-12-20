"""Local generated library. No live project or external review."""
import json
from pathlib import Path
import shutil
import threading
from unittest.mock import Mock

import pytest

np = pytest.importorskip('numpy')
sf = pytest.importorskip('soundfile')
pytest.importorskip('scipy')

import console_listening as listening
import reference_library as lib
from tools.reference_benchmark import benchmark, phrase

RATE = 32000


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(lib, 'DATABASE', tmp_path/'private'/'db.sqlite3')
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'staged')
    folder = tmp_path/'chosen'
    folder.mkdir()
    return folder, threading.Event()


def write(path, samples, rate=RATE):
    sf.write(path, samples, rate, subtype='PCM_24')
    return path


def test_benchmark(tmp_path):
    results = benchmark(tmp_path)
    assert len(results) == 6
    assert all(r['library'] == r['single'] == 1 for r in results)


def test_only_chosen_duplicate_moved_and_updated(scene):
    folder, cancel = scene
    x = phrase(0, RATE)
    a = write(folder/'one.wav', x)
    b = folder/'copy.wav'
    shutil.copyfile(a, b)
    write(folder.parent/'private.wav', x*.2)
    deep = folder/'nested'
    deep.mkdir()
    write(deep/'unselected.wav', x*.3)
    summary = lib.index([folder], cancel, role='verse')
    assert summary['scanned'] == summary['reused'] == 1
    assert len(lib.search(x, RATE, 'overall', cancel)['matches']) == 1
    a.unlink()
    c = b.rename(folder/'moved.wav')
    assert lib.index([c], cancel)['missing'] == 2
    result = lib.search(x, RATE, 'overall', cancel)
    assert result['matches'][0]['role'] == 'verse' and len(result['skipped']) == 2
    assert Path(result['matches'][0]['path']) == c
    write(c, np.tile(x, (2, 1)))
    assert not lib.search(x, RATE, 'overall', cancel)['matches']
    assert lib.index([c], cancel)['scanned'] == 1
    assert lib.search(x, RATE, 'overall', cancel)['matches']


def test_cancel_rolls_back(scene, monkeypatch):
    folder, cancel = scene
    a = write(folder/'one.wav', phrase(0, RATE))
    lib.index([a], cancel)
    b = write(folder/'two.wav', phrase(1, RATE))
    c = write(folder/'three.wav', phrase(2, RATE))
    original = lib.ref.scan

    def interrupted(source, event):
        data = original(source, event)
        if Path(source.name) == c:
            event.set()
        return data
    monkeypatch.setattr(lib.ref, 'scan', interrupted)
    with pytest.raises(ValueError, match='cancelled'):
        lib.index([b, c], cancel)
    cancel.clear()
    assert len(lib.search(phrase(0, RATE), RATE, 'overall', cancel)['matches']) == 1


def test_outdated_features(scene, monkeypatch):
    folder, cancel = scene
    x = phrase(2, RATE)
    path = write(folder/'one.wav', x)
    lib.index([path], cancel)
    monkeypatch.setattr(lib, 'VERSION', 2)
    assert lib.search(x, RATE, 'tone', cancel)['skipped'] == [(path.name, 'old feature version')]
    assert lib.index([path], cancel)['scanned'] == 1


@pytest.mark.parametrize('intent', lib.INTENTS)
def test_gain_rate_diversity_and_attributes(scene, intent):
    folder, cancel = scene
    x = phrase(4, RATE)
    for i in range(4):
        audio = x if i == 0 else phrase(i+10, RATE, bass=.01, brightness=.18, decay=21)
        write(folder/f'{i}.wav', np.tile(audio, (3 if not i else 1, 1)))
    lib.index([folder], cancel)
    result = lib.search(phrase(4, 44100)*.25, 44100, intent, cancel)
    assert len(result['matches']) == len({m['digest'] for m in result['matches']}) == 3
    best = result['matches'][0]
    assert Path(best['path']).name == '0.wav'
    assert best['score'] >= 97 and best['attributes'] and not best['contrast_only']
    assert best['original_rms_dbfs'] == pytest.approx(10*np.log10(np.mean(x*x)), abs=.01)


def test_melody_missing_and_weak_rhythm(scene):
    folder, cancel = scene
    t = np.arange(RATE*4)/RATE
    signal = .3*np.sin(2*np.pi*80*t)
    x = np.column_stack([signal, signal])
    lib.index([write(folder/'sub.wav', x)], cancel)
    match = lib.search(x, RATE, 'tone', cancel)['matches'][0]
    assert match['score'] == 100 and match['contrast_only']
    assert match['overall']['score'] <= 54 and match['missing'] == ['melody']
    assert not lib.search(x, RATE, 'melody', cancel)['matches']


def test_too_long_silent_mono(scene, monkeypatch):
    folder, cancel = scene
    write(folder/'silent.wav', np.zeros((RATE, 2)))
    write(folder/'mono.wav', np.zeros(RATE))
    write(folder/'long.wav', phrase(0, RATE))
    original = sf.SoundFile

    class LongFile(original):
        @property
        def frames(self):
            return RATE*1801 if Path(self.name).name == 'long.wav' else super().frames

    monkeypatch.setattr(sf, 'SoundFile', LongFile)
    summary = lib.index([folder], cancel)
    assert len(summary['unsupported']) == 3
    assert '30 minutes' in str(summary['unsupported'])


def test_no_request_on_help():
    send = Mock()
    for cmd in ('/refindex', '/refmatch', '/refsearch'):
        assert listening.handle(cmd, {}, print, threading.Event(), send) is None
    send.assert_not_called()


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='Needs FFmpeg')
def test_panel_query_compare_and_replay(scene, monkeypatch):
    folder, cancel = scene
    x = phrase(2, RATE)
    target = write(folder.parent/'my song.wav', x*.25)
    ref = write(folder/'ref.wav', np.vstack((phrase(1, RATE), x)))
    slots, lines = {}, []
    send = Mock(side_effect=AssertionError('no live reads for a file search'))

    def run(cmd):
        assert listening.handle(cmd, slots, lines.append, cancel, send) is None

    run(f'/refindex "{ref}" | chorus')
    run(f'/refsearch overall | "{target}" | 0 | 4')
    chosen = slots['library_search']['matches'][0]
    assert chosen['start'] == 4 and chosen['start_frame'] == RATE*4
    assert lines[-1].count('overall') == 1 and 'style cues' in lines[-1]
    run('/refmatch 1')
    report = json.loads(next(listening.ROOT.rglob('reference.json')).read_text())
    row = report['pairs'][0]
    a, b = row['original_measurements']
    assert b['rms_dbfs']-a['rms_dbfs'] == pytest.approx(12.04, abs=.03)
    assert row['reference_start'] == 4 and abs(row['mix']['lufs_i']-row['reference']['lufs_i']) <= .1
    played = Mock(return_value=None)
    monkeypatch.setattr(listening, 'play', played)
    run('/refplay 1')
    played.assert_called_once()
    write(ref, x)
    with pytest.raises(ValueError, match='changed'):
        run('/refmatch 1')
    assert 'reference_pairs' not in slots
    send.assert_not_called()


def test_cached_query_no_render(scene):
    folder, cancel = scene
    x = phrase(4, RATE)
    path = write(folder/'cached.wav', x)
    lib.index([write(folder/'other.wav', phrase(4, RATE)*.5)], cancel)
    session = Mock()
    session.get.return_value = dict(path=path, sha256=lib._digest(path, cancel), scope='master_output')
    slots = dict(session=session)

    def send(cmd, payload):
        assert cmd == 'get_context'
        return dict(ok=True, data=dict(project_name='Synthetic', transport={},
                    time_selection=dict(active=True, start=1, end=5)))
    listening.handle('/refsearch overall | cached', slots, print, cancel, send)
    assert slots['library_search']['matches'][0]['score'] == 100
    session.get.return_value = None
    with pytest.raises(ValueError, match='verified'):
        listening.handle('/refsearch overall | cached', slots, print, cancel, send)
    assert 'library_search' not in slots


def test_intent_changes_winner(scene):
    folder, cancel = scene
    query = phrase(1, RATE)
    # Different phrase in the same register vs. the same phrase with a large bass boost.
    write(folder/'similar-tone.wav', phrase(2, RATE))
    write(folder/'same-notes.wav', phrase(1, RATE, bass=.57))
    lib.index([folder], cancel)
    def winner(intent):
        return Path(lib.search(query, RATE, intent, cancel)['matches'][0]['path']).name
    assert winner('low-end') == 'similar-tone.wav'
    assert winner('melody') == 'same-notes.wav'


def test_stale_same_size_and_time(scene):
    import os
    folder, cancel = scene
    path = write(folder/'example.wav', phrase(1, RATE))
    stamp = path.stat()
    lib.index([path], cancel)
    write(path, phrase(2, RATE))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    result = lib.search(phrase(1, RATE), RATE, 'overall', cancel)
    assert not result['matches'] and result['skipped'] == [('example.wav', 'changed')]
    assert lib.index([path], cancel)['scanned'] == 1


def test_unrelated_sustained_texture(scene):
    folder, cancel = scene
    rng = np.random.default_rng(52)
    texture = rng.normal(0, .06, (4*RATE, 2))
    lib.index([write(folder/'wash.wav', texture)], cancel)
    r = lib.search(phrase(3, RATE), RATE, 'overall', cancel)['matches'][0]
    assert r['contrast_only'] and r['overall']['tier'] == 'weak'
