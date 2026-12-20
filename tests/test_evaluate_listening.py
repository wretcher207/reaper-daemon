"""Deterministic tests for offline listening evaluation."""
import pytest
from tools import evaluate_listening as bench


def test_balanced_and_repeatable():
    conditions = list(bench.CONDITIONS)
    plan = bench.schedule(conditions, 41)
    assert plan == bench.schedule(conditions, 41)
    assert plan != bench.schedule(conditions, 42)
    for name in conditions:
        assert sorted(position for kind, position in plan if kind == name) == [0, 1]


def test_nulls_and_incomplete_results_never_qualify():
    rows = []
    for i in range(20):
        for kind in ('identical', 'bass', 'preference'):
            for position in (0, 1):
                rows.append(dict(song=str(i), source=str(i), condition=kind, split='holdout',
                                 synthetic=False, position=position, family='bass',
                                 status='ok', choice=position if kind != 'identical' else 'tie',
                                 human=position if kind == 'preference' else None,
                                 uncertainty='low', timing_error=None))
    report = bench.score(rows, live=True)
    assert report['gates']['bass']['thresholds_met']
    assert not bench.score(rows, live=False)['gates']['bass']['thresholds_met']
    for row in rows:
        if row['condition'] == 'bass':
            row.update(choice=0)
    report = bench.score(rows, live=True)
    assert report['overall']['detection'] == [20, 40]
    assert not report['gates']['bass']['thresholds_met']
    for row in rows:
        row.update(choice=None, status='missing')
    report = bench.score(rows, live=True)
    assert not report['gates']['bass']['thresholds_met']
    assert report['overall']['missing'] == len(rows)


def test_holds_out_whole_songs_and_counts_ties():
    row = dict(song='s1', source='a', split='holdout', synthetic=False,
               condition='identical', position=1, status='ok', choice='tie',
               uncertainty='medium', timing_error=None)
    with pytest.raises(ValueError, match='overlap'):
        bench.score([row, dict(row, source='b', split='development')])
    with pytest.raises(ValueError, match='overlap'):
        bench.score([row, dict(row, song='s2', split='development')])
    with pytest.raises(ValueError, match='Overlapping'):
        bench.score([dict(row, start=0), dict(row, source='b', start=3.9)])
    stats = bench.score([row, dict(row, position=0, choice=0)])['overall']
    assert stats['false_preferences'] == [1, 2] and stats['ties'] == 1
    assert stats['first_position'] == [1, 1] and stats['reversed_agreement'] == [0, 1]


def test_diagnostic_controls():
    np = pytest.importorskip('numpy')
    pytest.importorskip('scipy')
    rate = 32000
    x = bench.signal(rate)
    variants, onset = bench._variants(x, rate)
    assert set(variants) == set(bench.CONDITIONS)
    assert np.array_equal(variants['gain']*2, x)
    assert np.array_equal(variants['reorder'][:2*rate], x[2*rate:])
    assert not variants['transient'][round(onset*rate):round(onset*rate)+3000].any()
    assert variants['clip'].max() < x.max()
    assert np.diff(variants['narrow'], axis=1).std() < np.diff(x, axis=1).std()/4
    def ratio(signal, hz):
        spectrum = abs(np.fft.rfft(signal[:,0]))
        return spectrum[4*hz]/spectrum[4*550]
    assert ratio(variants['bass'], 90) < ratio(x, 90)/4
    assert .7 < ratio(variants['subtle'], 4900)/ratio(x, 4900) < 1


def test_offline_roundtrip_and_turn_limits(tmp_path, monkeypatch):
    import json
    import shutil
    import sys
    from types import SimpleNamespace
    for module in ('numpy', 'scipy', 'soundfile'):
        pytest.importorskip(module)
    if not shutil.which('ffmpeg'):
        pytest.skip('Requires FFmpeg')
    monkeypatch.setattr(bench.listening, 'ROOT', tmp_path/'clips')
    folder = tmp_path/'private'
    plan = bench.prepare(folder, conditions=['bass'], seed=11)
    a, b = plan['trials']
    assert plan['silence'] == 'rejected' and a['audio_hash'] != b['audio_hash']
    calls = []
    def fake(receipt, cancel, **kwargs):
        calls.append(kwargs['question'])
        if len(calls) == 1:
            return SimpleNamespace(results=[dict(choice='tie', uncertainty='medium', observations=[])])
        script = "import sys;sys.stdin.read();print('private');sys.exit(3)"
        return bench.adapter.exchange([sys.executable, '-c', script], 'goal', cancel)
    monkeypatch.setattr(bench.adapter, 'review_archived', fake)
    monkeypatch.setattr(bench.shutil, 'which', lambda _: 'fake')
    ids = ['001', '002']
    bench.review(folder, ids)
    assert not calls
    assert bench.report([folder])['overall']['detection'] == [1, 2]
    assert bench.report([folder], live=True)['overall']['missing'] == 2
    with pytest.raises(ValueError, match='budget'):
        bench.review(folder, ids, live=True, turns=1)
    assert not calls
    with pytest.raises(RuntimeError, match='invalid_json=1'):
        bench.review(folder, ids, live=True, turns=2)
    record = (folder/'live'/'002.json').read_text(encoding='utf8')
    assert 'private' not in record
    assert 'exit=3' in json.loads(record)['reason']
    assert len(calls) == 2 and calls[0] == calls[1]
    with pytest.raises(ValueError, match='already'):
        bench.review(folder, ids, live=True, turns=2)
    report = bench.report([folder], live=True)
    assert report['overall']['invalid'] == 1 and report['overall']['ties'] == 1
    assert not report['automatic_keep']
    bench.export_human(folder)
    ratings = bench._read(folder/'human'/'ratings.json')
    assert ratings['001']['choice'] is None
    assert set(ratings['001']) == {'audio_hash','choice','question'}
    _, replay = bench._verified(folder, a)
    replay.staged.write_bytes(b'changed')
    with pytest.raises(ValueError, match='changed'):
        bench.report([folder])
