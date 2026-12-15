import hashlib
import json
import shutil
import threading

import pytest

import console_listening as listening


def ctx():
    return dict(project_name='demo', time_selection=dict(active=True, start=2, end=14),
                transport={'playing': False, 'recording': False},
                tracks=[dict(selected=True, guid='g', name='Guitar')])


def test_revert_never_writes():
    slots = {'audition': {'token':'abc'}}
    listening.handle('/revert abc', slots, print, threading.Event(), None)
    assert 'audition' not in slots


def test_master_and_track():
    state = ctx()
    assert listening.window(state, {}, False)['name'] == 'master'
    assert listening.window(state, {}, True)['guid'] == 'g'
    assert listening.window(state, {}, False)['duration_seconds'] == 8
    state['time_selection']['end'] = 3.25
    assert listening.window(state, {}, False)['duration_seconds'] == 1.25


@pytest.mark.parametrize('invalid', ['project', 'range', 'inactive', 'short', 'playing', 'ambiguous'])
def test_refusals(invalid):
    state = ctx()
    focus = dict(project_name='demo', time_selection=dict(start_seconds=2, end_seconds=14),
                 selected_tracks=[dict(guid='g')])
    if invalid == 'project':
        focus['project_name'] = 'other'
    elif invalid == 'range':
        focus['time_selection']['start_seconds'] = 1
    elif invalid == 'inactive':
        state['time_selection']['active'] = False
    elif invalid == 'short':
        state['time_selection']['end'] = 2.2
    elif invalid == 'playing':
        state['transport']['playing'] = True
    else:
        state['tracks'].append(dict(selected=True, guid='h'))
    with pytest.raises(ValueError):
        listening.window(state, focus, True)


def test_b_cannot_render_wrong_range(monkeypatch):
    pytest.importorskip('soundfile')
    def send(cmd, payload):
        assert cmd == 'get_context'
        return dict(ok=True, data=ctx())
    with pytest.raises(ValueError, match='same project'):
        listening.capture(send, {}, False, {'spec':{}}, print, threading.Event())


@pytest.mark.parametrize('silent, reason', [(True, 'Silent'), (False, 'isolation')])
def test_reject_silence_and_mix_fallback(monkeypatch, tmp_path, silent, reason):
    pytest.importorskip('soundfile')
    monkeypatch.setattr(listening, 'ROOT', tmp_path)
    monkeypatch.setattr(listening.Session, 'sync', lambda *a, **kw: (('session','id',1), []))
    monkeypatch.setattr(listening.verifyloop, 'measure', lambda *args, **kw:
                        dict(ok=True, silent=silent, lufs_i=-16, capture_scope='full_mix',
                             track={'guid':'g'}, isolation_verified=False))
    with pytest.raises(ValueError, match=reason):
        listening.capture(lambda *_:dict(ok=True, data=ctx()), {}, True, None, print, threading.Event())


def test_gain_matching_and_delivery(tmp_path, monkeypatch):
    np = pytest.importorskip('numpy')
    sf = pytest.importorskip('soundfile')
    pytest.importorskip('scipy')
    if not shutil.which('ffmpeg'):
        pytest.skip('optional FFmpeg')
    from tools.listening_test import loudness
    monkeypatch.setattr(listening, 'ROOT', tmp_path)
    def make(key, gain):
        path = tmp_path / f'{key}.wav'
        tone = np.sin(2*np.pi*440*np.arange(48000)/48000)
        sf.write(path, np.column_stack([tone, tone])*gain, 48000, subtype='PCM_24')
        return dict(path=path, guid='m', scope='master_output', note='master',
                    spec={'duration_seconds':1}, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    a, b = make('a', .5), make('b', .125)
    pair = listening.match(a,b)
    assert pair[1][0]-pair[1][1] == pytest.approx(12.04, abs=.05)
    assert abs(pair[2][0]-pair[2][1]) <= .1
    blind = listening.stage(a, pair, blind=True)
    assert set(json.loads((blind/'clip.json').read_text())) == {'sha256'}
    directory = listening.stage(a, pair)
    x, rate = sf.read(directory/'clip.wav')
    assert len(x) == 2.5*rate
    assert not x[rate:-rate].any()
    assert abs(loudness(x[:rate], rate)-loudness(x[-rate:], rate)) <= .1
    assert json.loads((directory/'clip.json').read_text())['pair']
    assert hashlib.sha256(a['path'].read_bytes()).hexdigest() == a['sha256']
    with pytest.raises(ValueError, match='Mismatched'):
        listening.match(a, dict(b, guid='other'))
    with pytest.raises(ValueError, match='changed'):
        listening.read(dict(a, sha256='wrong'))
