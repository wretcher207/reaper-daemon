"""Offline checks of blind turn isolation, failure boundaries and measurement direction."""
import hashlib
import json
import threading
import wave

import pytest

import console_listening as listening
import production_comparison as comparison
import production_review as review
from tools.mix_try import reviewer

np = pytest.importorskip('numpy')


def staged(tmp_path, monkeypatch, *, reverse=False, identical=False):
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'audio')
    folder = listening.new_folder()
    rate = 32000
    t = np.arange(rate)/rate
    mid = .2*np.sin(2*np.pi*700*t)
    bass = .2*np.sin(2*np.pi*80*t)
    a, b = mid + .5*bass, mid + bass
    if reverse:
        a, b = b, a
    if identical:
        b = a
    signal = np.r_[a, np.zeros(rate//2), b]
    path = folder/'clip.wav'
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, rate, 0, 'NONE', ''))
        f.writeframes(np.repeat(np.round(signal*32767).astype('<i2'), 2).tobytes())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder/'clip.json').write_text(json.dumps(dict(sha256=digest)))
    return review.prepare(folder, blind=True)


@pytest.mark.parametrize('reverse', [False, True])
def test_exact_order_and_fresh_evidence(tmp_path, monkeypatch, reverse):
    sources = staged(tmp_path, monkeypatch, reverse=reverse)
    original = comparison.measure(sources[0])
    assert original['first']['side_to_total_db'] is None
    calls = []
    def listen(folder, request, cancel):
        assert folder not in calls
        calls.append(folder)
        assert 'Private track' not in request and str(tmp_path) not in request
        assert ('Simulated mix impact' in request) == (len(calls) == 3)
        assert ('bass_to_mids_db' in request) == (len(calls) > 1)
        if len(calls) == 1:
            assert 'less bass relative to the midrange' in request and 'prefer' not in request
        return reviewer(folder, request, cancel, choices=('first' if len(calls) == 1 else 'second',))
    verdict, receipts = comparison.run(sources, 'balance', threading.Event(), listen)
    assert len({s.ticket for s in receipts}) == len(calls) == 3
    assert {s.digest for s in receipts} == {sources[0].digest}
    row, = verdict.results
    assert row['choice'] == 'second' and row['detection']['bass'] == 'first'
    assert row['metric_delta_db'] == pytest.approx(6.0206 if reverse else -6.0206, abs=.001)
    assert row['metric_agrees'] == (not reverse)
    assert row['measured'] == original
    assert ('results differ' in verdict.text) == reverse
    assert list(row['stages']) == list(comparison.STAGES)


@pytest.mark.parametrize('fault,stop', [('identical',1), ('cancel',1), ('missing',2),
                                        ('wrong_stage',2), ('tamper',2), ('unsupported',3)])
def test_stop_before_another_turn(tmp_path, monkeypatch, fault, stop):
    sources = staged(tmp_path, monkeypatch, identical=fault=='identical')
    calls = []
    def listen(folder, request, cancel):
        calls.append(folder)
        if fault == 'missing' and len(calls) == 2:
            return '{}'
        choice = 'tie' if fault == 'unsupported' and len(calls) == 1 else 'first'
        result = reviewer(folder, request, cancel, choices=(choice,))
        if fault == 'cancel':
            cancel.set()
        if len(calls) == 2 and fault == 'tamper':
            (calls[0]/'clip.wav').write_bytes(b'changed')
        if len(calls) == 2 and fault == 'wrong_stage':
            return result.replace('"evaluation"', '"reason"')
        return result
    with pytest.raises(review.ReviewError):
        comparison.run(sources, 'balance', threading.Event(), listen)
    assert len(calls) == stop


@pytest.mark.parametrize('focus', list(review.FOCUS))
def test_tie_and_priority(tmp_path, monkeypatch, focus):
    sources = staged(tmp_path, monkeypatch, identical=True)
    prompts = []
    def listen(folder, request, cancel):
        prompts.append(request)
        return reviewer(folder, request, cancel)
    result, _ = comparison.run(sources, focus, threading.Event(), listen)
    assert len(prompts) == 3
    assert comparison.CUES[comparison.TARGET[focus]] in prompts[0]
    assert review.FOCUS[focus] in prompts[2]
    assert result.results[0]['outcome'] == 'no_difference'
    assert result.results[0]['measured']['identical']


def test_no_preference_can_follow_a_difference(tmp_path, monkeypatch):
    sources = staged(tmp_path, monkeypatch)
    def listen(folder, request, cancel):
        body = json.loads(reviewer(folder, request, cancel, choices=('first',)))
        row = body['results'][0]
        if 'reason' in row:
            row.update(choice='tie', outcome='no_preference')
        return json.dumps(body)
    result, _ = comparison.run(sources, 'balance', threading.Event(), listen)
    assert 'No preference' in result.text
    assert result.results[0]['metric_agrees'] is True


def test_target_tie_can_have_equal_merit(tmp_path, monkeypatch):
    sources = staged(tmp_path, monkeypatch)

    def listen(folder, request, cancel):
        body = json.loads(reviewer(folder, request, cancel))
        row = body['results'][0]
        if 'reason' in row:
            row.update(outcome='no_preference', reason='Different brightness but equal definition.')
        return json.dumps(body)

    verdict, receipts = comparison.run(sources, 'guitar', threading.Event(), listen)
    row, = verdict.results
    assert len(receipts) == 3 and row['choice'] == 'tie'
    assert row['outcome'] == 'no_preference' and row['detection']['guitar'] == 'tie'
    assert 'No preference' in verdict.text


def test_detected_difference_cannot_be_called_identical(tmp_path, monkeypatch):
    sources = staged(tmp_path, monkeypatch)

    def listen(folder, request, cancel):
        body = json.loads(reviewer(folder, request, cancel, choices=('first',)))
        row = body['results'][0]
        if 'reason' in row:
            row.update(choice='tie', outcome='no_difference')
        return json.dumps(body)

    with pytest.raises(review.ReviewError, match='Tie conflicts'):
        comparison.run(sources, 'guitar', threading.Event(), listen)


@pytest.mark.parametrize('stage,field,limit', [
    ('evaluate', 'evaluation', 400), ('prefer', 'reason', 300),
    ('detect', 'detail', 300), ('evaluate', 'detail', 300), ('prefer', 'detail', 300)])
def test_schema_and_validator_limits(tmp_path, monkeypatch, stage, field, limit):
    sources = staged(tmp_path, monkeypatch)
    folder = sources[0].directory
    schema = comparison._schema(stage)
    (folder/'answer-schema.json').write_text(json.dumps(schema))
    fields = schema['properties']['results']['items']['properties']
    body = json.loads(reviewer(folder, '', threading.Event()))
    target = body['results'][0]
    if field == 'detail':
        fields = fields['observations']['items']['properties']
        target = target['observations'][0]
    assert fields[field]['maxLength'] == limit
    for length in (limit-99, limit):
        target[field] = 'a'*length
        comparison._validate(stage, json.dumps(body), sources)
    for bad in ('a'*(limit+1), '', 'I applied the edit.', 'a\nb'):
        target[field] = bad
        with pytest.raises(review.ReviewError):
            comparison._validate(stage, json.dumps(body), sources)
