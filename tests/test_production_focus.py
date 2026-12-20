"""P03 regression checks. Generated audio, no bridge or external listener."""
import json
import shutil
import threading

import pytest

np = pytest.importorskip('numpy')
sf = pytest.importorskip('soundfile')
pytest.importorskip('scipy')
pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='Needs FFmpeg')

import production_focus as focus
from tools import focus_mix


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(focus.mix.listening, 'ROOT', tmp_path/'staged')
    return focus_mix.fixture(tmp_path/'scene')


def test_offsets_replay_and_cache(scene, tmp_path):
    send, session = scene
    path, digest = focus.investigate(send, session, tmp_path/'result')
    report = json.loads(path.read_bytes())
    assert report['schema_version'] == 1
    assert report['sources'][1]['role'] == 'drum bus'
    assert 'kick' in report['sources'][1]['warning']
    assert 'bus' in report['without_warning']
    assert len(report['spans']) == 3
    for i, (span, delay) in enumerate(zip(report['spans'], [0, 35, -20])):
        pair = span['pairs'][0]
        assert pair['second_minus_first_ms'] == pytest.approx(delay, abs=5)
        assert pair['shared_frames']['60-120'] > 0
        assert span['project_start_s'] == pytest.approx(12 + span['start_frame']/48000)
        clips = focus.replay(path, digest, i)
        assert len(clips) == 3
        for j, samples in enumerate(clips):
            x, rate = sf.read(path.parent/f'{j}.wav')
            assert np.array_equal(samples, x[span['start_frame']:span['end_frame']])
    assert report['captures'] == 0 and report['cache_hits'] == 3
    assert set(send.calls) == {'get_mix_snapshot', 'get_context'}
    with pytest.raises(ValueError):
        focus.replay(path, '0'*64, 0)
    (path.parent/'1.wav').write_bytes(b'bad')
    with pytest.raises(ValueError):
        focus.replay(path, digest, 0)


def test_master_only_and_cancel(scene, tmp_path):
    send, session = scene
    path, _ = focus.investigate(send, session, tmp_path/'master', names=[])
    report = json.loads(path.read_bytes())
    assert 'unresolved' in report['attribution']
    assert all(not span['pairs'] for span in report['spans'])
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ValueError, match='cancel'):
        focus.investigate(send, session, tmp_path/'cancel', cancel=cancel)


def test_stale_route_or_missing_cache_never_renders(scene, tmp_path):
    send, session = scene
    send.tracks[0]['route'] = 'changed'
    with pytest.raises(ValueError, match='changed'):
        focus.investigate(send, session, tmp_path/'stale')
    with pytest.raises(ValueError, match='cache'):
        focus.investigate(send, session, tmp_path/'missing')
    assert set(send.calls) <= {'get_mix_snapshot', 'get_context'}


def test_alternating_and_phase_cancellation():
    rate = 48000
    t = np.arange(19200)/rate
    tone = .2*np.sin(2*np.pi*90*t)
    anti = np.column_stack((tone, -tone))
    first = anti*(t < .1)[:, None]
    second = anti*(t > .25)[:, None]
    audio = [anti, first, second]
    edges = [focus._edges(x, 240) for x in audio]
    span = focus._span(audio, edges, rate, 240, 0, len(t), 0)
    pair = span['pairs'][0]
    assert not any(pair['shared_frames'].values())
    assert pair['second_minus_first_ms'] is None and pair['reason']
    assert max(frame[1] for frame in span['measurements'][0]['band_dbfs']) > -25
    assert np.all(anti.mean(axis=1) == 0)


def test_reject_bad_targets_before_analysis(scene, tmp_path):
    send, session = scene
    def check(message, names=None):
        with pytest.raises(ValueError, match=message):
            focus.investigate(send, session, tmp_path/'bad', names=names)
    track = send.tracks[0]
    track['soloed'] = True
    check('solo')
    track['soloed'] = False
    track['muted'] = True
    check('muted')
    track['muted'] = False
    track['name'] = 'Bass'
    check('unique', ['Bass'])
    check('distinct', [track['guid']]*2)
    assert not (tmp_path/'bad').exists()


def test_one_validated_listener_preserves_contradiction(scene, tmp_path, monkeypatch):
    import sys
    import console_codex as adapter
    calls = []

    def listener(folder, ranges, cancel):
        calls.append(folder)
        monkeypatch.setattr(adapter, 'STAGED', folder)
        a, b = ranges[1]
        rows = []
        for i in range(3):
            assert adapter.excerpt(dict(source_index=i))['content'][1]['type'] == 'audio'
            rows.append(dict(source_index=i, uncertainty='low', observations=[
                dict(position='single', start_s=a, end_s=b, detail='Both attacks line up.'),
                dict(position='single', start_s=0, end_s=.1, detail='Outside the measured span.')]))
        text = json.dumps(dict(schema_version=1, results=rows, summary='No offset heard.'))
        event = dict(type='item.completed', item=dict(type='agent_message', text=text))
        lines = [json.dumps(event), json.dumps(dict(type='turn.completed'))]
        script = f'import sys;sys.stdin.read();print(*{lines!r}, sep=chr(10))'
        return adapter.exchange([sys.executable, '-c', script], 'offline', cancel)

    path, _ = focus.investigate(*scene, tmp_path/'result', listener=listener)
    report = json.loads(path.read_bytes())
    assert len(calls) == 1 and report['external_turns'] == 0
    assert report['listener']['mode'] == 'simulated'
    span = report['spans'][1]
    assert span['pairs'][0]['second_minus_first_ms'] == 35
    assert {o['source_index'] for o in span['observations']} == {0, 1, 2}
    assert span['observations'][2]['detail'] == 'Both attacks line up.'
    assert span['observations'][2]['project_start_s'] == pytest.approx(12.85)
    assert len(report['outside_spans']) == 3
    assert not report['spans'][0]['observations']


def test_missing_retrieval_blocks_report(scene, tmp_path):
    with pytest.raises(ValueError, match='retrieved'):
        focus.investigate(*scene, tmp_path/'failed', listener=lambda *_: '{}')
    assert not (tmp_path/'failed').exists()


def test_generated_diagnosis_to_read_only_plan(tmp_path, monkeypatch):
    from tools.mix_plan import Controls, Planner, scripted

    monkeypatch.setattr(focus.mix.listening, 'ROOT', tmp_path/'staged')
    send, session = focus_mix.fixture(tmp_path/'scene', send=Controls())
    path, _ = focus.investigate(send, session, tmp_path/'result')
    report = json.loads(path.read_bytes())
    planner = Planner(session, report, [send.mapping()])
    proposal = planner.plan(send, report['run_id'], 'Clarify drum attacks', .75, scripted)
    assert proposal.setting.proposed == '-0.5 dB'
    assert proposal.evidence_ids == (report['sources'][2]['source_id'],)
    assert set(send.calls) == {'get_context', 'get_mix_snapshot', 'get_track_routing',
                               'get_fx_parameters', 'get_fx_param_automation'}
