"""Generated multi-section regressions. No project, model or external audio."""
from itertools import product
import json
import threading
from types import SimpleNamespace

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('soundfile')
pytest.importorskip('scipy')

import console_audition
import console_listening as listening
from production_trial import mixcheck
from tools import listening_test
from tools.mix_check import ROWS, Sections, reviewer, setup


class Cancel(threading.Event):
    def wait(self, timeout=None):
        return self.is_set()


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'audio')
    monkeypatch.setattr(listening_test, 'loudness',
                        lambda x, rate: float(10*np.log10(np.mean(x*x))))
    send = Sections()
    planner, key = setup(tmp_path, send)
    slots, cancel, calls = {}, Cancel(), []
    monkeypatch.setattr(console_audition.secrets, 'randbelow', lambda n: 1)

    def listen(folder, question, event, choices):
        assert folder not in calls and 'audition' not in slots
        calls.append(folder)
        assert 'Bass' not in question and 'dB' not in question
        assert send.knob['formatted_value'] == '0.0 dB'
        assert len(json.loads((folder/'sources.json').read_text())) == len(choices)
        for i in range(len(choices)):
            child = folder/str(i) if i else folder
            assert set(json.loads((child/'clip.json').read_text())) == {'sha256'}
        return reviewer(folder, question, event, choices=choices)

    def run(choices=('first',)*3, rows=ROWS, offer=True, sender=send, callback=None):
        return mixcheck(planner, key, rows, slots, sender, cancel,
                        callback or (lambda *args: listen(*args, choices)), offer_keep=offer)

    def decide(cmd, token):
        listening.handle(cmd+' '+token, slots, lambda _: None, cancel, send)

    yield SimpleNamespace(**locals())
    assert len(send.captures) <= 6 and len(calls) <= 3
    assert send.calls.count('keep_audition') <= 1
    assert 'mix_busy' not in slots


@pytest.mark.parametrize('order', list(product((0, 1), repeat=3)))
def test_all_orders(scene, monkeypatch, order):
    s = scene
    sequence = iter(order)
    monkeypatch.setattr(console_audition.secrets, 'randbelow', lambda n: next(sequence))
    report = s.run(tuple('first' if i else 'second' for i in order))
    assert report['wins'] == 3 and report['losses'] == 0 and report['keep_available']
    assert report['recommendation'] == 'consider global change'
    assert report['reviews'] == len(s.calls) == 3
    assert 'edited' not in json.dumps(report)
    assert s.send.captures == [(cmd, start, 2) for start in (12, 24, 36)
                               for cmd in ('capture_track_audio', 'audition_change')]
    assert not s.send.history
    token = s.slots['audition']['token']
    played = []
    monkeypatch.setattr(listening, 'play', lambda path, cancel: played.append(path))
    s.decide('/hear', token)
    assert len(set(played)) == 3
    with pytest.raises(ValueError):
        s.decide('/keep', 'stale')
    s.decide('/keep', token)
    assert len(s.send.history) == 1 and s.send.knob['formatted_value'] == '-0.5 dB'
    with pytest.raises(ValueError):
        s.decide('/keep', token)
    with pytest.raises(ValueError):
        s.run()
    assert s.send.undo().startswith('Keep audition')
    assert s.send.knob['formatted_value'] == '0.0 dB'


@pytest.mark.parametrize('choices,wins,losses,allow', [
    (('first',), 1, 0, False), (('first', 'tie'), 1, 0, False),
    (('first', 'first'), 2, 0, True), (('first', 'tie', 'first'), 2, 0, True),
    (('first', 'first', 'second'), 2, 1, False), (('tie',)*3, 0, 0, False)])
def test_decision(scene, choices, wins, losses, allow):
    report = scene.run(choices, ROWS[:len(choices)])
    assert report['wins'] == wins and report['losses'] == losses
    assert report['keep_available'] == allow == ('audition' in scene.slots)
    if allow:
        scene.decide('/revert', scene.slots['audition']['token'])
    else:
        assert report['recommendation'] == ('consider only the winning passages' if wins else 'leave unchanged')
    assert not scene.send.history


@pytest.mark.parametrize('rows', [[], ROWS*2, ROWS[:1]*2, [dict(start=12, seconds=9)],
                                  [dict(start=-1, seconds=2)], [dict(start=float('nan'), seconds=2)],
                                  [dict(start=True, seconds=2)], [ROWS[0], dict(start=11, seconds=2)]])
def test_invalid_bounds(scene, rows):
    with pytest.raises(ValueError):
        scene.run(rows=rows)
    assert not scene.send.captures and not scene.slots


@pytest.mark.parametrize('case', ['drift', 'cancel', 'stale', 'missing', 'incomplete', 'late',
                                  'selection', 'longer', 'changed_audio', 'rounding'])
def test_invalid_set(scene, case):
    s = scene

    def sender(cmd, payload, **kwargs):
        reply = s.send(cmd, payload, **kwargs)
        n = len(s.send.captures)
        if case == 'drift' and n == 1 and cmd == 'capture_track_audio':
            s.send.knob.update(normalized_value=.525, formatted_value='1.0 dB')
        if case == 'cancel' and n == 6:
            s.cancel.set()
        if case == 'rounding' and n == 4 and cmd == 'audition_change':
            reply['data']['audition']['value'] = .491
        if case == 'longer' and s.calls and cmd == 'get_context':
            reply['data']['time_selection']['end'] = 15
        if case == 'selection' and n >= 2 and cmd == 'get_context':
            reply['data']['time_selection']['start'] = 12.1
        return reply

    def answer(folder, question, event):
        if case == 'missing':
            return reviewer(folder, question, event, choices=('first',)*2)
        response = s.listen(folder, question, event, ('first',)*3)
        if case == 'incomplete':
            body = json.loads(response)
            body['results'].pop()
            return json.dumps(body)
        if case == 'changed_audio':
            (folder/'1'/'clip.wav').write_bytes(b'wrong')
        if case == 'stale':
            s.send.revision += 1
        if case == 'late':
            event.set()
        return response

    with pytest.raises(ValueError):
        s.run(sender=sender, callback=answer)
    assert not s.slots and not s.send.history
    if case == 'drift':
        assert len(s.send.captures) == 1
    if case == 'cancel':
        assert len(s.send.captures) == 6 and not s.calls


@pytest.mark.parametrize('case', ['receipt', 'replay', 'revision'])
def test_final_guard(scene, case):
    s = scene
    s.run()
    current = s.slots['audition']
    if case == 'receipt':
        (current['folder']/'served').write_text('wrong')
    if case == 'replay':
        current['guard'].replays[1][0].write_bytes(b'wrong')
    if case == 'revision':
        s.send.revision += 1
    with pytest.raises(ValueError):
        s.decide('/keep', current['token'])
    assert not s.send.history and not s.slots


def test_peak_stops_remaining_work(scene):
    scene.send.bass *= 10
    result = scene.run()
    assert result['captures'] == 2 and result['reviews'] == 0
    assert not scene.slots and not result['keep_available']


def test_advisory(scene):
    result = scene.run(offer=False)
    assert result['wins'] == 3 and not result['keep_available'] and not scene.slots


def test_uncertain_and_reordered(scene):
    def answer(*args):
        body = json.loads(scene.listen(*args, ('first', 'first', 'tie')))
        body['results'][0]['uncertainty'] = 'high'
        body['results'].reverse()
        return json.dumps(body)

    report = scene.run(callback=answer)
    assert report['wins'] == 1 and not report['keep_available']
    assert report['windows'][0]['uncertainty'] == 'high'
