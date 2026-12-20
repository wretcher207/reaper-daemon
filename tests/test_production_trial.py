"""Offline P05 controller, real WAV staging, no REAPER or network."""
import json
import shutil
import threading
from types import SimpleNamespace

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('soundfile')
pytest.importorskip('scipy')

import console_audition
import console_listening as listening
import production_trial as trial
from tools import listening_test, mix_try


class Cancel(threading.Event):
    def wait(self, timeout=None):
        return self.is_set()


@pytest.fixture
def scene(tmp_path, monkeypatch, request):
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'stage')
    if request.node.name != 'test_real_matching':
        # Fast controller tests. Only the integration test uses FFmpeg loudness.
        monkeypatch.setattr(listening_test, 'loudness',
                            lambda x, rate: float(10*np.log10(np.mean(x*x))))
    send = mix_try.Simulation()
    planner, key = mix_try.setup(tmp_path, send)
    slots, cancel, calls = {}, Cancel(), []

    def listen(folder, question, event):
        calls.append(folder)
        assert 'audition' not in slots
        assert send.knob['normalized_value'] == .5
        assert set(json.loads((folder/'clip.json').read_text())) == {'sha256'}
        assert 'Bass' not in question and 'dB' not in question
        return mix_try.reviewer(folder, question, event)

    def run(sender=send, reviewer=listen):
        return trial.mixtry(planner, key, slots, sender, cancel, reviewer)

    def decide(cmd, token=None):
        if token is None:
            token = slots['audition']['token']
        listening.handle(cmd+' '+token, slots, lambda _: None, cancel, send)

    yield SimpleNamespace(**locals())
    assert len(send.captures) <= 2 and len(calls) <= 1
    assert send.calls.count('keep_audition') <= 1
    assert 'mix_busy' not in slots


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='Needs FFmpeg')
def test_real_matching(scene, monkeypatch):
    s = scene
    result = s.run()
    assert s.send.captures == [('capture_track_audio', 12, 2), ('audition_change', 12, 2)]
    assert result['original'] == result['current'] == '0.0 dB'
    assert result['proposed'] == '-0.5 dB'
    assert result['choice'] == 'tie' and result['recommendation'] == 'leave unchanged'
    assert result['measurements']['original']['lufs_i'] > result['measurements']['proposed']['lufs_i']
    assert not s.send.history
    paths = []
    monkeypatch.setattr(listening, 'play', lambda path, _: paths.append(path))
    s.decide('/hear')
    assert paths[0].name == 'AB.wav'
    token = s.slots['audition']['token']
    s.decide('/keep')
    assert s.send.knob['formatted_value'] == '-0.5 dB'
    assert s.send.undo() == 'Keep audition: Bass / Band 1 Gain'
    assert s.send.knob['formatted_value'] == '0.0 dB'
    with pytest.raises(ValueError):
        s.decide('/keep', token)
    with pytest.raises(ValueError):
        s.run()


@pytest.mark.parametrize('order,choice,uncertainty,win', [
    (1, 'first', 'low', True), (0, 'second', 'low', True),
    (0, 'first', 'low', False), (1, 'first', 'high', False)])
def test_private_order(scene, monkeypatch, order, choice, uncertainty, win):
    monkeypatch.setattr(console_audition.secrets, 'randbelow', lambda n: order)

    def reviewer(*args):
        answer = json.loads(mix_try.reviewer(*args, choices=(choice,)))
        answer['results'][0].update(choice=choice, uncertainty=uncertainty)
        return json.dumps(answer)

    result = scene.run(reviewer=reviewer)
    assert (result['recommendation'] == 'consider proposed setting') == win
    assert 'edited' not in result
    with pytest.raises(ValueError):
        scene.run()
    for token in ('stale', ''):
        with pytest.raises(ValueError):
            scene.decide('/keep', token)
    scene.decide('/revert')
    assert not scene.send.history and not scene.slots


@pytest.mark.parametrize('case', ['failed', 'restore', 'readback', 'round', 'label', 'history',
                                  'automated', 'cancel_a', 'cancel_b', 'cancel_start'])
def test_capture_failure(scene, case):
    s = scene
    if case == 'cancel_start':
        s.cancel.set()
    if case == 'automated':
        s.send.automated = True

    def send(cmd, payload, **kwargs):
        reply = s.send(cmd, payload, **kwargs)
        if cmd == 'capture_track_audio' and case == 'cancel_a':
            s.cancel.set()
        if cmd == 'audition_change':
            data = reply['data']
            if case == 'failed':
                return dict(ok=False, error=dict(details='preview failed'))
            if case == 'restore':
                data['restored'] = False
            if case == 'readback':
                s.send.knob.update(normalized_value=.4875, formatted_value='-0.5 dB')
            if case == 'round':
                data['audition']['value'] = .49
            if case == 'label':
                data['audition']['formatted'] = '-0.4 dB'
            if case == 'history':
                s.send.revision += 1
            if case == 'cancel_b':
                s.cancel.set()
        return reply

    with pytest.raises(ValueError):
        s.run(sender=send)
    assert not s.calls and not s.slots
    if case in ('automated', 'cancel_start'):
        assert not s.send.captures
    if case == 'cancel_a':
        assert len(s.send.captures) == 1


@pytest.mark.parametrize('case', ['cancel', 'missing', 'invalid', 'stale', 'no_audio', 'selection'])
def test_review_failure(scene, case):
    changed = False

    def send(cmd, payload, **kwargs):
        reply = scene.send(cmd, payload, **kwargs)
        if changed and cmd == 'get_context':
            reply['data']['time_selection']['start'] += .2
        return reply

    def review(*args):
        nonlocal changed
        changed = case == 'selection'
        if case == 'missing':
            return '{}'
        answer = scene.listen(*args)
        if case == 'cancel':
            scene.cancel.set()
        if case == 'invalid':
            return '{}'
        if case == 'stale':
            scene.send.revision += 1
        if case == 'no_audio':
            return answer.replace('"tie"', '"unavailable"')
        return answer

    with pytest.raises(ValueError):
        scene.run(sender=send, reviewer=review)
    assert not scene.slots and not scene.send.history


@pytest.mark.parametrize('case', ['peak', 'level'])
def test_guardrails(scene, case):
    if case == 'peak':
        scene.send.variant[0, :] = 1
    else:
        scene.send.variant *= .5
    result = scene.run()
    assert result['recommendation'] == 'leave unchanged'
    assert not scene.calls and not scene.slots


@pytest.mark.parametrize('case', ['revision', 'automation', 'expiry', 'tamper', 'audio', 'receipt',
                                  'timeout', 'wrong_after', 'cancel'])
def test_keep_failure(scene, case, monkeypatch):
    s = scene
    s.run()
    pending = s.slots['audition']
    if case == 'revision':
        s.send.revision += 1
    if case == 'automation':
        s.send.automated = True
    if case == 'expiry':
        monkeypatch.setattr(trial.time, 'time', lambda: pending['change']['expires'])
    if case == 'tamper':
        pending['change']['proposed_value'] = .8
    if case == 'audio':
        (pending['pair'][0]/'AB.wav').write_bytes(b'changed')
    if case == 'receipt':
        (pending['folder']/'served').write_text('wrong')

    def send(cmd, payload):
        reply = s.send(cmd, payload)
        if cmd == 'keep_audition':
            if case == 'timeout':
                raise TimeoutError()
            if case == 'wrong_after':
                s.send.knob['formatted_value'] = '-0.4 dB'
        return reply

    if case == 'cancel':
        s.cancel.set()
        s.decide('/keep')
    else:
        with pytest.raises(ValueError):
            listening.handle('/keep '+pending['token'], s.slots, print, s.cancel, send)
    assert 'audition' not in s.slots
    assert len(s.send.history) == int(case in ('timeout', 'wrong_after'))
