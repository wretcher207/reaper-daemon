"""Generated panel evidence and scripted P01 answers. Never call a model or REAPER."""
import hashlib
import json
import shutil
import wave
from threading import Event
from unittest.mock import Mock

import pytest

import console_codex
import console_listening
import console_sidecar
import production_panel as panel
import production_review as review


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(console_listening, 'ROOT', tmp_path/'staged')
    path = tmp_path/'private.wav'
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, 32000, 0, 'NONE', ''))
        f.writeframes(bytes.fromhex('0008000800f800f8')*32000)
    return [panel.Clip(path.read_bytes(), 12.5)]


def reply(folder, detail='momentum|concern|The ending drags', *, start=.1, end=.6,
          uncertainty='low', serve=True):
    rows = []
    hashes = json.loads((folder/'sources.json').read_text())
    for i, path in enumerate(review.directories(folder, len(hashes))):
        if serve:
            review.retrieved(path, i, hashes[i])
        obs = [] if detail is None else [dict(position='single', start_s=start, end_s=end, detail=detail)]
        rows.append(dict(source_index=i, uncertainty=uncertainty, observations=obs))
    return json.dumps(dict(schema_version=1, results=rows, summary='PRIVATE prior answer'))


def test_separate_turns_and_disagreement(scene):
    seen = []

    def listen(folder, prompt, cancel):
        assert 'PRIVATE' not in prompt and 'private.wav' not in prompt
        assert '12.5' not in prompt and 'history' not in prompt.split('Output contract')[0]
        seen.append((folder, (folder/'request').read_text(), (folder/'clip.wav').read_bytes()))
        if len(seen) == 2:
            assert 'distortion' not in prompt and 'timing' not in prompt
            return reply(folder, 'momentum|clear|Attention holds', start=.3)
        return reply(folder)

    report = panel.run(scene, ('producer','listener'), 2, listen, Event())
    assert seen[0][0] != seen[1][0] and seen[0][1] != seen[1][1] and seen[0][2] == seen[1][2]
    assert all(not path.exists() for path, _, _ in seen)
    assert report['attempts'] == 2 and report['state'] == 'complete'
    assert len(report['disagreement']) == 1 and not report['agreement']
    group = report['disagreement'][0]
    assert group['start'] == pytest.approx(12.8) and group['end'] == pytest.approx(13.1)
    assert report['follow_up'] and not report['edits']
    assert 'PRIVATE' not in json.dumps(report)


def test_agreement_and_single_baseline(scene):
    def listen(folder, prompt, cancel):
        return reply(folder)
    single = panel.run(scene, ('producer',), 1, listen, Event())
    pair = panel.run(scene, ('producer','listener'), 2, listen, Event())
    assert len(pair['agreement']) == 1 and not single['agreement']
    assert len(single['single']) == 1
    assert single['sources'] == pair['sources']
    assert pair['follow_up'] and not pair['edits']


def test_no_false_overlap(scene):
    answers = iter([(.1,.3), (.3,.6)])
    def listen(folder, prompt, cancel):
        a,b = next(answers)
        return reply(folder, start=a, end=b)
    report = panel.run(scene, ('producer','listener'), 2, listen, Event())
    assert len(report['single']) == 2 and not report['agreement']


@pytest.mark.parametrize('detail', [None, 'distortion|concern|Sharp clipping', 'bad', 'momentum|concern|I muted it'])
def test_abstain_or_out_of_scope(scene, detail):
    answers = iter(['momentum|clear|Good pace', detail])
    result = panel.run(scene, ('producer','listener'), 2,
                       lambda f, p, c: reply(f, next(answers)), Event())
    assert result['state'] == 'partial' and result['unsupported']
    assert not result['agreement'] and len(result['single']) == 1


def test_receipt_reuse_and_failure(scene):
    ticket = []
    def listen(folder, prompt, cancel):
        if not ticket:
            ticket.append((folder/'request').read_text())
            return reply(folder)
        (folder/'served').write_text(ticket[0])
        return reply(folder, serve=False)
    result = panel.run(scene, ('producer','listener'), 2, listen, Event())
    assert result['state'] == 'partial' and result['attempts'] == 2
    assert len(result['single']) == 1


def test_cancel_third(scene):
    calls = []
    def listen(folder, prompt, cancel):
        calls.append(folder)
        if len(calls) == 3:
            cancel.set()
        return reply(folder)
    result = panel.run(scene, ('producer','listener','musician','engineer'), 4, listen, Event())
    assert result['state'] == 'cancelled' and result['attempts'] == len(calls) == 3
    assert len(result['agreement'][0]['claims']) == 2
    assert all(not f.exists() for f in calls)


@pytest.mark.parametrize('roles, budget', [(('producer','listener'),1), (('producer',),True),
                                           (('producer','producer'),2), (('unknown',),1), ((),0)])
def test_invalid_budget_or_roles(scene, roles, budget):
    external = Mock()
    with pytest.raises(ValueError):
        panel.run(scene, roles, budget, external, Event())
    external.assert_not_called()


def test_unavailable_audio(scene):
    external = Mock()
    with pytest.raises(ValueError):
        panel.run([panel.Clip(b'bad', 0)], ('producer',), 1, external, Event())
    external.assert_not_called()


def test_console_routes(scene, monkeypatch):
    external = Mock(side_effect=AssertionError)
    monkeypatch.setattr(console_codex, 'exchange', external)
    monkeypatch.setattr(console_codex, 'emit', Mock())
    history = []
    console_codex.turn([], '/panel', history, Event())
    assert not history
    sidecar = Mock(config={'provider':'claude'})
    assert not console_sidecar.ConsoleSidecar.send_now(sidecar, '/panel qc')['ok']
    sidecar._write_stdin.assert_not_called()
    external.assert_not_called()


def test_qc_adapter_and_private_history(scene, monkeypatch):
    for dep in ('numpy','soundfile','scipy'):
        pytest.importorskip(dep)
    path = console_listening.ROOT.parent/'private.wav'
    slots = dict(qc=(path, dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                               excerpts=[dict(start=0, end=1, detector='SECRET')])))
    seen, lines, history = [], [], [['SECRET', 'private answer']]
    def exchange(argv, request, cancel):
        assert '--ephemeral' in argv and '--blind' in str(argv)
        assert 'SECRET' not in request and 'private answer' not in request
        seen.append(request)
        folder, = console_listening.ROOT.iterdir()
        return reply(folder)
    monkeypatch.setattr(console_codex, 'exchange', exchange)
    monkeypatch.setattr(console_codex, 'answer', lines.append)
    monkeypatch.setattr(console_codex, 'emit', Mock())
    monkeypatch.setattr(console_codex.sys, 'argv', ['adapter','codex','python'])
    console_codex.turn([], '/panel qc', history, Event(), slots)
    assert not seen
    console_codex.turn([], '/panel qc review 2', history, Event(), slots)
    assert len(seen) == 2 and len(history) == 1
    assert slots['panel']['agreement']
    assert any('Agreement' in line for line in lines)
    path.write_bytes(b'changed')
    console_codex.turn([], '/panel qc review 2', history, Event(), slots)
    assert len(seen) == 2


def test_p03_master_only(scene, tmp_path):
    for dep in ('numpy','soundfile','scipy'):
        pytest.importorskip(dep)
    if not shutil.which('ffmpeg'):
        pytest.skip('Needs FFmpeg')
    import production_focus
    from tools import focus_mix
    send, session = focus_mix.fixture(tmp_path/'fixture')
    path, digest = production_focus.investigate(send, session, tmp_path/'focus')
    clips = panel.focus_clips(path, digest)
    assert len(clips) == 3 and clips[0].start >= 12
    result = panel.run(clips, ('listener',), 1, lambda f,p,c: reply(f, end=.12), Event())
    assert len(result['single']) == 3
    with pytest.raises(ValueError):
        panel.focus_clips(path, '0'*64)


def test_middle_failure_and_high_uncertainty(scene):
    calls = []
    def listen(folder, prompt, cancel):
        calls.append(prompt)
        if len(calls) == 2:
            raise RuntimeError('private output')
        return reply(folder, uncertainty='high' if len(calls) == 3 else 'low')
    result = panel.run(scene, ('producer','engineer','listener','musician'), 4, listen, Event())
    assert len(calls) == 4 and result['attempts'] == 4 and result['state'] == 'partial'
    assert len(result['unsupported']) == 2
    assert [c['role'] for c in result['agreement'][0]['claims']] == ['producer','musician']
    assert 'private output' not in json.dumps(result)
    assert json.loads(panel.Path(result['report']).read_text()) == result


def test_all_six_with_explicit_budget(scene):
    issues = iter(['momentum', 'timing', 'balance', 'balance', 'timing', 'momentum'])
    result = panel.run(scene, tuple(panel.ROLES), 6,
                       lambda f,p,c: reply(f, next(issues)+'|clear|No audible problem'), Event())
    assert result['attempts'] == 6 and len(result['agreement']) == 3
    assert result['state'] == 'complete' and not result['edits']


def test_different_sources_never_merge(scene):
    report = panel.run(scene*2, ('listener',), 1, lambda f,p,c: reply(f), Event())
    assert len(report['single']) == 2 and not report['agreement']


def test_mixed_evidence(scene):
    def listen(folder, prompt, cancel):
        data = json.loads(reply(folder))
        data['results'][1]['observations'] = []
        return json.dumps(data)
    report = panel.run(scene*2, ('producer',), 1, listen, Event())
    assert report['state'] == 'partial'
    assert report['unsupported'][0]['source_index'] == 1
    assert report['single'][0]['source_index'] == 0


def test_scripted_actionability_on_same_qc_excerpt(scene):
    for dep in ('numpy', 'soundfile', 'scipy'):
        pytest.importorskip(dep)
    import soundfile as sf
    from tools.qc_benchmark import RATE, tone
    path = console_listening.ROOT.parent/'control.wav'
    x = tone(4)
    x[RATE:RATE+8] = 1
    x[2*RATE:3*RATE] = 0
    sf.write(path, x, RATE)
    slots, lines = {}, []
    def command(prompt, listen=None):
        console_listening.handle(prompt, slots, lines.append, Event(), Mock(side_effect=AssertionError),
                                 arrangement_listener=listen)
    command(f'/qc file "{path}"')
    command('/panel qc')
    assert len(slots['qc'][1]['excerpts']) == 1

    def scripted(folder, prompt, cancel):
        if prompt.startswith('Your role is producer'):
            return reply(folder, 'momentum|concern|The pulse disappears', start=2, end=3)
        assert prompt.startswith('Your role is engineer')
        return reply(folder, 'distortion|concern|A sharp pop interrupts the tone', start=.99, end=1.02)

    command('/panel qc review 1 producer', scripted)
    single = slots['panel']
    command('/panel qc review 2 producer engineer', scripted)
    pair = slots['panel']
    assert single['sources'] == pair['sources']
    targets = [('momentum', 2.5), ('distortion', 1)]
    def localized(report):
        return sum(any(g['topic'] == issue and g['start'] <= at < g['end']
                       for g in report['single']) for issue, at in targets)
    assert localized(single) == 1 and localized(pair) == 2
    assert single['follow_up'] and pair['follow_up']
    command('/panel results')
    assert any('sharp pop' in line for line in lines)
    assert pair['attempts'] == 2 and not pair['agreement']


def test_cancel_before_first_role(scene):
    event = Event()
    event.set()
    external = Mock()
    report = panel.run(scene, panel.DEFAULT, 2, external, event)
    assert report['state'] == 'cancelled' and report['attempts'] == 0
    external.assert_not_called()
