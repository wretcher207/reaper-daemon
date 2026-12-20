"""No live sender, DAW, model or audio stack required."""
from dataclasses import asdict
import hashlib
import json
import threading

import pytest

import console_audition
from console_listening import context, window
from listening_session import Session
import production_mix as mix
from tools.mix_plan import Controls, scripted


@pytest.fixture
def scene(tmp_path):
    send = Controls()
    session = Session()
    ctx = context(send)
    clips, sources = [], []
    for i, guid in enumerate([None, 'synthetic-1', 'synthetic-2']):
        spec = window(ctx, None, guid)
        path = tmp_path/str(i)
        path.write_bytes(bytes([i]))
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        source_guid = guid or 'master-guid'
        clips.append(dict(spec=spec, path=path, sha256=sha, guid=source_guid,
                          scope='isolated_track' if i else 'master_output'))
        sources.append(dict(spec, guid=source_guid, sha256=sha, source_id=str(i), rms_dbfs=-19,
                            band_rms_dbfs={'60-120': -21}, sample_peak_dbfs=-6))
    report = dict(project='Generated', restored=True, run_id='run', start_seconds=12,
                  duration_seconds=2, sources=sources)

    def start():
        session.sync(send, ctx)
        for clip in clips:
            session.save(clip)
        return mix.Planner(session, report, [send.mapping()])

    yield send, start
    assert set(send.calls) <= {'get_context', 'get_mix_snapshot', 'get_track_routing',
                               'get_fx_parameters', 'get_fx_param_automation'}


def test_bound_and_manual_parity(scene):
    send, start = scene
    planner = start()

    def choose(request):
        assert 'synthetic-' not in request and 'test-eq' not in request
        menu = json.loads(request)['candidates']
        assert [x['proposed'] for x in menu] == ['-0.5 dB', '0.5 dB']
        return scripted(request)

    p = planner.plan(send, 'run', 'Clarity', .5, choose)
    assert p.evidence_ids == ('2',) and p.stamp == ('offline', 'generated', 1)
    assert p.start_seconds == 12 and p.duration_seconds == 2
    assert planner.validate_proposal(send, p.proposal_id) == p
    manual, label = console_audition.resolve(send, 'Bass | Generated EQ | Band 1 Gain | -0.5 dB')
    assert label == p.setting.original
    assert manual == dict(target=asdict(p.setting.target), before=p.setting.before,
                          proposed_value=p.setting.proposed_value)
    with pytest.raises(ValueError):
        planner.validate_proposal(send, 'another')


@pytest.mark.parametrize('case', ['threshold', 'unit', 'muted', 'bypassed', 'offline', 'automation',
                                  'write', 'missing', 'multiple', 'duplicate', 'too_small', 'index',
                                  'ambiguous_label', 'nonmonotone', 'malformed', 'wrong_guid'])
def test_no_candidate_no_nomination(scene, case):
    send, start = scene
    if case == 'threshold':
        send.knob['name'] = 'Threshold'
    elif case == 'unit':
        send.knob['formatted_value'] = '0.0 %'
    elif case == 'muted':
        send.tracks[1]['muted'] = True
    elif case == 'bypassed':
        send.fx['enabled'] = False
    elif case == 'offline':
        send.fx['offline'] = True
    elif case == 'automation':
        send.automated = True
    elif case == 'write':
        send.route['automation_mode'] = 'write'
    elif case == 'missing':
        send.tracks[1]['fx'] = []
    elif case == 'multiple':
        send.matches = 2
    elif case == 'duplicate':
        send.tracks[1]['fx'].append(dict(send.fx, guid='other'))
    elif case == 'index':
        send.knob['index'] = -1
    elif case == 'wrong_guid':
        send.track['guid'] = 'missing'

    def inspect(cmd, payload):
        reply = send(cmd, payload)
        if cmd == 'get_fx_parameters':
            labels = reply['data']['parameters'][0]['labels']
            if case == 'ambiguous_label':
                labels[38] = '-0.50 dB'
                labels[42] = '+0.50 dB'
            if case == 'nonmonotone':
                labels.reverse()
            if case == 'malformed':
                labels.pop()
        return reply

    assert start().plan(inspect, 'run', 'Clarity', .49 if case == 'too_small' else .5,
                        lambda _: pytest.fail('Unexpected nomination')) is None


@pytest.mark.parametrize('case', ['renamed', 'changed', 'envelope', 'route', 'expired', 'clip', 'solo'])
def test_stale(scene, case, monkeypatch, tmp_path):
    send, start = scene
    planner = start()
    p = planner.plan(send, 'run', 'Clarity', 1, scripted)
    if case == 'renamed':
        send.fx['name'] = 'Other'
    elif case == 'changed':
        send.knob.update(normalized_value=.5125, formatted_value='0.5 dB')
    elif case == 'envelope':
        send.automated = True
    elif case == 'route':
        send.route['master_send'] = False
    elif case == 'expired':
        monkeypatch.setattr(mix.time, 'time', lambda: p.expires)
    elif case == 'clip':
        (tmp_path/'2').write_bytes(b'altered')
    elif case == 'solo':
        send.tracks[0]['solo'] = 1
    for _ in range(2):
        with pytest.raises(ValueError):
            planner.validate_proposal(send, p.proposal_id)


@pytest.mark.parametrize('limit', [True, 0, -1, 1.51, float('nan'), float('inf')])
def test_limit(scene, limit):
    send, start = scene
    with pytest.raises(ValueError):
        start().plan(send, 'run', 'Clarity', limit, scripted)


@pytest.mark.parametrize('case', ['wrong_track', 'invented', 'write', 'revision', 'selection'])
def test_untrusted_or_stale_answer(scene, case):
    send, start = scene
    planner = start()
    changed = False

    def inspect(cmd, payload):
        reply = send(cmd, payload)
        if changed and case == 'revision' and cmd == 'get_mix_snapshot':
            reply['data']['project_state_change_count'] += 1
        if changed and case == 'selection' and cmd == 'get_context':
            reply['data']['time_selection']['start'] += .25
        return reply

    def answer(request):
        nonlocal changed
        changed = True
        a = json.loads(scripted(request))
        if case == 'wrong_track':
            a['evidence_ids'] = ['1']
        if case == 'invented':
            a['candidate_id'] = 'invented'
        if case == 'write':
            a['normalized_value'] = .1
        return json.dumps(a)

    with pytest.raises(ValueError):
        planner.plan(inspect, 'run', 'Clarity', 1, answer)


def test_abstention_replaces_prior_plan(scene):
    send, start = scene
    send.knob['name'] = 'Output Gain'
    planner = start()
    old = planner.plan(send, 'run', 'Clarity', 1, scripted)
    abstain = json.dumps(dict(schema_version=1, candidate_id=None, evidence_ids=[],
                              reason='Insufficient evidence.'))
    assert planner.plan(send, 'run', 'Clarity', 1, lambda _: abstain) is None
    with pytest.raises(ValueError):
        planner.validate_proposal(send, old.proposal_id)


def test_cancel_before_and_during_nomination(scene):
    send, start = scene
    planner = start()
    cancel = threading.Event()

    def nominate(request):
        cancel.set()
        return scripted(request)

    with pytest.raises(ValueError, match='cancelled'):
        planner.plan(send, 'run', 'Clarity', 1, nominate, cancel=cancel)
    with pytest.raises(ValueError, match='cancelled'):
        planner.plan(send, 'run', 'Clarity', 1, lambda _: pytest.fail(), cancel=cancel)


def test_wrong_diagnosis(scene):
    send, start = scene
    with pytest.raises(ValueError, match='diagnosis'):
        start().plan(send, 'unknown', 'Clarity', 1, scripted)
