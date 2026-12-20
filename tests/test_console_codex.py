"""Offline tests for the opt-in Codex adapter. No account or DAW needed."""
import base64
import hashlib
import json
import subprocess
import sys
import threading
import wave
from pathlib import Path

import pytest
import production_review as reviews

import console_codex as adapter


def staged_response(argv):
    schema = Path(argv[argv.index('--output-schema')+1])
    obj = response(blind=True)
    fields = json.loads(schema.read_text())['properties']['results']['items']['properties']
    row = obj['results'][0]
    if 'evaluation' in fields:
        obj['schema_version'] = 3
        row.pop('choice')
        row['evaluation'] = 'The second has clearer attacks.'
    elif 'reason' in fields:
        obj['schema_version'] = 3
        row.update(outcome='preferred', reason='Clearer rhythm.')
    assert set(fields) == set(row)
    return obj, schema.parent


def test_restricted_stdio():
    requests = [
        ('tools/list', {}),
        ('tools/call', {'name': 'raw_command', 'arguments': {}}),
    ]
    lines = [json.dumps(dict(jsonrpc='2.0', id=i, method=m, params=p))
             for i, (m, p) in enumerate(requests)]
    run = subprocess.run([sys.executable, adapter.__file__, '--mcp'],
                         input='\n'.join(lines)+'\n', text=True, capture_output=True,
                         check=True, timeout=10)
    catalog, denied = map(json.loads, run.stdout.splitlines())
    assert {t['name'] for t in catalog['result']['tools']} == adapter.READS | {'listen_excerpt'}
    assert denied['error']['code'] == -32602


def test_only_staged_clip(tmp_path, monkeypatch):
    monkeypatch.setattr(adapter, 'ROOT', tmp_path)
    directory = tmp_path / 'console' / 'audition'
    directory.mkdir(parents=True)
    assert adapter.excerpt({})['isError']
    clip = directory / 'clip.wav'
    clip.write_bytes(b'test')
    (directory / 'clip.json').write_text(json.dumps({'sha256': hashlib.sha256(b'test').hexdigest()}))
    audio = adapter.excerpt({'path': __file__})['content'][1]
    assert base64.b64decode(audio['data']) == b'test'
    clip.write_bytes(b'changed')
    assert adapter.excerpt({})['isError']


def test_turn(tmp_path, monkeypatch):
    output = []
    monkeypatch.setattr(adapter, 'emit', lambda **kw: output.append(kw))
    fake = tmp_path / 'fake.py'
    fake.write_text("""import sys,json
assert 'which track' in sys.stdin.read()
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Drums'}}))
print(json.dumps({'type':'turn.completed'}))
""")
    history = []
    adapter.turn([sys.executable, str(fake)], 'which track', history, threading.Event())
    assert history == [['which track', 'Drums']]
    assert output[-1]['subtype'] == 'success'
    adapter.turn([sys.executable, '-c', 'raise SystemExit(1)'], 'fail', history, threading.Event())
    assert output[-1]['is_error'] and len(history) == 1


def test_blind_catalog():
    cmd = adapter.command('codex','python','opaque', blind=True)
    assert [x for x in cmd if 'approval_mode' in x] == [
        'mcp_servers.reaper.tools.listen_excerpt.approval_mode="approve"']


def test_command():
    cmd = adapter.command('codex', 'python')
    assert 'read-only' in cmd and '--ignore-user-config' in cmd
    assert cmd[cmd.index('--disable')+1] == 'shell_tool'
    assert cmd[-1] == '-'
    assert 'mcp_servers.reaper.required=true' in cmd
    assert {v for v in cmd if 'approval_mode' in v} == {
        f'mcp_servers.reaper.tools.{name}.approval_mode="approve"'
        for name in adapter.READS | {'listen_excerpt'}}


def test_incomplete_retrieval_never_offers_keep(tmp_path, monkeypatch):
    import console_listening
    folder = make_stage(tmp_path, blind=True)
    child = make_stage(folder / "1", blind=True)
    (child / "served").touch()
    trial = dict(folder=folder, folders=[folder, child], summary="hidden", token="secret")
    slots = {}
    def handle(*args):
        slots["audition"] = trial
        return folder, "Listen"
    monkeypatch.setattr(console_listening, "handle", handle)
    output = []
    monkeypatch.setattr(adapter, "emit", lambda **event: output.append(event))
    monkeypatch.setattr(adapter, "exchange", lambda *a, **kw: pytest.fail("stale staging"))
    adapter.turn([], "/audition x", [], threading.Event(), slots)
    assert output[-1]["is_error"]
    assert "audition" not in slots
    assert "secret" not in str(output) and "hidden" not in str(output)


def test_interrupt_does_not_admit_next_worker():
    running = threading.Event()
    release = threading.Event()
    def job(argv, prompt, history, cancel, slots):
        running.set()
        release.wait(3)
    worker = adapter.Worker([], job)
    assert worker.submit("first")
    assert running.wait(2)
    worker.interrupt()
    assert not worker.submit("too soon")
    release.set()
    worker.join()
    assert worker.submit("next")
    worker.join()


def make_stage(folder, blind=False, pair=False):
    folder.mkdir(exist_ok=True)
    path = folder / 'clip.wav'
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, 8000, 0, 'NONE', ''))
        f.writeframes(b'\x01\x01' * 16000)
        if blind or pair:
            f.writeframes(bytes(16000) + b'\x02\x01' * 16000)
    meta = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    if not blind:
        meta['pair'] = pair
    (folder / 'clip.json').write_text(json.dumps(meta))
    return folder


def response(count=1, blind=False, pair=False):
    obj = dict(schema_version=1, results=[])
    if not blind:
        obj['summary'] = 'Measured only by listening.'
    for i in range(count):
        row = dict(source_index=i, observations=[], uncertainty='low')
        if blind:
            row['choice'] = 'second'
        for pos in (['first', 'second'] if blind or pair else ['single']):
            row['observations'].append(dict(position=pos, start_s=0, end_s=.5, detail='Clear attack.'))
        obj['results'].append(row)
    return obj


def comparison_response():
    obj = response(blind=True)
    obj['schema_version'] = 2
    detection = dict.fromkeys(reviews.CUES, 'same')
    detection['bass'] = 'first'
    obj['results'][0].update(detection=detection, outcome='preferred',
                             evaluation='The second has more weight.',
                             reason='The extra weight supports the riff.')
    return obj


def fetch(monkeypatch, folder, index=0):
    monkeypatch.setattr(adapter, 'STAGED', folder)
    result = adapter.excerpt(dict(source_index=index))
    assert result['content'][1]['type'] == 'audio'


def test_receipts_bound_to_every_source(tmp_path, monkeypatch):
    folder = make_stage(tmp_path)
    make_stage(folder / '1')
    reviews.declare(folder, 2)
    sources = reviews.prepare(folder)
    obj = response(2)
    obj['results'].reverse()
    text = json.dumps(obj)
    fetch(monkeypatch, folder)
    with pytest.raises(reviews.ReviewError, match='retrieved'):
        reviews.validate(text, sources)
    (folder/'1'/'served').write_text(sources[0].ticket)
    with pytest.raises(reviews.ReviewError):
        reviews.validate(text, sources)
    fetch(monkeypatch, folder, 1)
    assert reviews.validate(text, sources).results[0]['source_index'] == 0
    with pytest.raises(reviews.ReviewError):
        reviews.prepare(folder)
    (folder/'1'/'clip.wav').write_bytes(b'changed')
    with pytest.raises(reviews.ReviewError, match='changed'):
        reviews.validate(text, sources)


def test_blind_validation(tmp_path, monkeypatch):
    folder = make_stage(tmp_path, True)
    sources = reviews.prepare(folder, blind=True)
    fetch(monkeypatch, folder)
    def parse(obj):
        return reviews.validate(json.dumps(obj), sources, blind=True)
    assert 'Second' in parse(response(blind=True)).text
    for patch in [dict(choice='unavailable'), dict(choice='keep'), dict(extra=True),
                  dict(source_index=False), dict(observations=[]), dict(uncertainty=4)]:
        obj = response(blind=True)
        obj['results'][0].update(patch)
        with pytest.raises(reviews.ReviewError):
            parse(obj)
    for patch in [dict(start_s=True), dict(end_s=2), dict(start_s=-1),
                  dict(end_s=float('nan')), dict(end_s=0), dict(position='first')]:
        obj = response(blind=True)
        obj['results'][0]['observations'][1].update(patch)
        with pytest.raises(reviews.ReviewError):
            parse(obj)
    valid = json.dumps(response(blind=True))
    for bad in [valid*2, ' ' * 17000 + valid, '{"schema_version":1,' + valid[1:]]:
        with pytest.raises(reviews.ReviewError):
            reviews.validate(bad, sources, blind=True)


def _fake_turn(items, *, stream=False):
    events = [dict(type='item.completed', item=item) for item in items]
    events.append(dict(type='turn.completed'))
    lines = [json.dumps(event) for event in events]
    script = f"import sys;sys.stdin.read();print(*{lines!r}, sep=chr(10))"
    return adapter.exchange([sys.executable, '-c', script], 'goal', threading.Event(),
                            stream=stream)


def _message(text, phase=None):
    return dict(type='agent_message', text=text, phase=phase)


_LISTEN = dict(type='mcp_tool_call', tool='listen_excerpt', status='completed',
               result=dict(content=[dict(type='text')]))


@pytest.mark.parametrize('marked', [False, True])
def test_progress_then_blind_verdict(tmp_path, monkeypatch, marked):
    folder = make_stage(tmp_path, True)
    sources = reviews.prepare(folder, blind=True)
    fetch(monkeypatch, folder)
    verdict = json.dumps(response(blind=True))
    items = ([_LISTEN, _message('Checking both halves.', 'commentary'),
              _message(verdict, 'final_answer')] if marked else
             [_message('Listening now.'), _LISTEN, _message(verdict)])
    text = _fake_turn(items)
    assert text == verdict
    assert reviews.validate(text, sources, blind=True).results[0]['choice'] == 'second'


@pytest.mark.parametrize('case', ['conflict', 'disguised', 'early_final', 'late_progress',
                                  'progress_only', 'unmarked_after', 'unknown_phase',
                                  'failed_tool', 'commentary_verdict', 'premature_verdict'])
def test_reject_ambiguous_turns(case):
    verdict = json.dumps(response(blind=True))
    other = verdict.replace('"choice": "second"', '"choice": "first"')
    final = _message(verdict, 'final_answer')
    progress = _message('Checking.', 'commentary')
    cases = {
        'conflict': [_message(other), _LISTEN, final],
        'disguised': [_message(other, 'commentary'), _LISTEN, final],
        'early_final': [_message('Checking.', 'final_answer'), _LISTEN, final],
        'late_progress': [_LISTEN, final, progress],
        'progress_only': [progress, _LISTEN],
        'unmarked_after': [_LISTEN, _message('Checking.'), _message(verdict)],
        'unknown_phase': [_message('Checking.', 'unknown'), _LISTEN, final],
        'failed_tool': [_message('Checking.'), dict(_LISTEN, status='failed'), final],
        'commentary_verdict': [_LISTEN, _message(verdict, 'commentary')],
        'premature_verdict': [final, _LISTEN],
    }
    with pytest.raises(reviews.ReviewError):
        _fake_turn(cases[case])


def test_progress_does_not_change_streaming_chat(monkeypatch):
    seen = []
    monkeypatch.setattr(adapter, 'answer', seen.append)
    items = [_message('Checking.', 'commentary'), _LISTEN, _message('Done.', 'final_answer')]
    assert _fake_turn(items, stream=True) == 'Checking. Done.'
    assert seen == ['Checking.', 'Done.']


@pytest.mark.parametrize('line, detail', [
    ('private', 'invalid_json=1'),
    ('[]', 'invalid_event=1'),
    ('{"type":"item.completed","item":"private"}', 'invalid_event=1'),
    ('{"type":"item.completed","item":{"type":"agent_message"}}', 'invalid_message=1'),
    ('{"type":"error","message":"private"}', 'error=1'),
    ('{"type":"turn.completed"}', 'completed=2'),
])
def test_cli_failure_details_are_private(line, detail, capfd):
    tool = dict(type='mcp_tool_call', tool='listen_excerpt', status='completed',
                result=dict(content=[dict(type='text', text='private'), dict(type='private')]))
    lines = [json.dumps(dict(type='item.completed', item=tool)), line,
             '{"type":"turn.completed"}',
             '{"type":"item.completed","item":{"type":"agent_message","text":"private"}}']
    script = f"import sys;sys.stdin.read();print(*{lines!r}, sep=chr(10))"
    with pytest.raises(reviews.ReviewError) as caught:
        adapter.exchange([sys.executable, '-c', script], 'goal', threading.Event())
    reason = str(caught.value)
    assert 'private' not in reason + capfd.readouterr().err
    assert detail in reason and 'late_message=1' in reason
    assert 'listen_completed=1' in reason and 'text_blocks=1' in reason


@pytest.mark.parametrize('ending', ['missing', 'failed', 'exit', 'extra', 'ok'])
def test_cli_buffers_structured_messages(ending):
    events = [dict(type='item.completed', item=dict(type='agent_message', text='private'))]
    if ending == 'extra':
        events *= 2
    if ending == 'failed':
        events.append(dict(type='turn.failed'))
    if ending != 'missing':
        events.append(dict(type='turn.completed'))
    script = 'import sys;sys.stdin.read();' + ''.join(f'print({json.dumps(e)!r});' for e in events)
    if ending == 'exit':
        script += 'sys.exit(1)'
    def run():
        return adapter.exchange([sys.executable, '-c', script], 'goal', threading.Event())
    if ending == 'ok':
        assert run() == 'private'
    else:
        with pytest.raises(reviews.ReviewError) as caught:
            run()
        reason = str(caught.value)
        assert 'private' not in reason
        assert {'missing': 'completed=0', 'failed': 'turn.failed=1',
                'exit': 'exit=1', 'extra': 'messages=2'}[ending] in reason


@pytest.mark.parametrize('cmd', ['/listen', '/diagnose', '/refmap', '/without', '/compare',
                                 '/audition', '/songcheck', '/scout'])
@pytest.mark.parametrize('valid', [False, True])
def test_staged_commands(tmp_path, monkeypatch, cmd, valid):
    import console_listening
    import song_scout
    monkeypatch.setattr(sys, 'argv', ['adapter', 'codex', 'python'])
    blind = cmd in ('/audition', '/songcheck')
    pair = cmd in ('/refmap', '/without', '/compare')
    folder = make_stage(tmp_path, blind, pair)
    slots, output, calls = {}, [], []
    history = [['prior secret', 'prior answer']]
    def handle(*args):
        if blind:
            key = 'check' if cmd == '/songcheck' else 'audition'
            slots[key] = dict(folder=folder, summary='private order', token='keep-token')
        if cmd == '/scout':
            slots['scout'] = dict(rows=[{}], folder=folder)
        return folder, 'punch' if blind else 'goal'
    def follow(send, slots, state, pick, say, cancel, summary):
        assert type(pick) is int and pick == 0
        return make_stage(tmp_path/'follow'), 'follow-up'
    def exchange(argv, request, cancel):
        calls.append(request)
        if blind:
            assert 'prior secret' not in request and 'private order' not in request
            assert not any('tools.get_' in a for a in argv)
            assert 'tools.listen_excerpt' in ' '.join(argv)
            assert (reviews.FOCUS['punch'] in request) == (len(calls) == 3)
            assert 'REAPER_MCP_NO_INSTRUCTIONS' in ' '.join(argv)
            assert ('crest_db' in request) == (len(calls) > 1)
            if len(calls) == 1:
                assert 'sharper transient attacks' in request and 'less bass' not in request
            if len(calls) == 3:
                assert 'The second has clearer attacks.' in request
            obj, current = staged_response(argv)
        else:
            obj = response(pair=pair)
            current = folder if len(calls) == 1 else tmp_path/'follow'
        if cmd == '/scout' and len(calls) == 1:
            obj['pick'] = 0
        if valid:
            fetch(monkeypatch, current)
        return json.dumps(obj)
    monkeypatch.setattr(console_listening, 'handle', handle)
    monkeypatch.setattr(song_scout, 'follow', follow)
    monkeypatch.setattr(adapter, 'exchange', exchange)
    monkeypatch.setattr(adapter, 'emit', lambda **kw: output.append(kw))
    adapter.turn([], cmd, history, threading.Event(), slots)
    assert output[-1]['is_error'] is not valid
    assert len(calls) == (3 if blind and valid else 2 if valid and cmd == '/scout' else 1)
    assert ('keep-token' in str(output)) == (valid and cmd == '/audition')
    assert ('audition' in slots) == (valid and cmd == '/audition')
    assert len(history) == (2 if valid and not blind else 1)
    if not valid:
        assert not any(s in str(output) for s in ['private order', 'Measured only', 'Clear attack'])


def test_proposal_is_constrained_data():
    obj = dict(schema_version=1, candidate_id='c', evidence_ids=['e'], reason='/keep x')
    assert reviews.parse_proposal(json.dumps(obj), ['c'], ['e']) == obj
    for patch in [dict(candidate_id='/keep x'), dict(evidence_ids=['other']), dict(value=1)]:
        with pytest.raises(reviews.ReviewError):
            reviews.parse_proposal(json.dumps(dict(obj, **patch)), ['c'], ['e'])


@pytest.mark.parametrize('mode', ['malformed', 'cancel', 'claim', 'unavailable', 'command',
                                  'unsupported', 'legacy'])
def test_no_publication_or_control_from_invalid_answer(tmp_path, monkeypatch, mode):
    import console_listening
    import reaper_mcp
    folder = make_stage(tmp_path, blind=True)
    monkeypatch.setattr(sys, 'argv', ['adapter', 'codex', 'python'])
    output, slots, history = [], {}, []
    cancel = threading.Event()
    def handle(*args):
        slots['audition'] = dict(folder=folder, summary='secret', token='token-1')
        return folder, 'balance'
    def exchange(argv, request, stop):
        obj, current = staged_response(argv)
        fetch(monkeypatch, current)
        if mode == 'unsupported' and current == folder:
            obj['results'][0]['choice'] = 'tie'
        if mode == 'legacy':
            obj = comparison_response()
        if mode == 'malformed':
            return 'private raw /keep'
        if mode == 'cancel':
            cancel.set()
        if mode == 'claim':
            obj['results'][0]['observations'][0]['detail'] = 'I applied the edit.'
        if mode == 'unavailable':
            obj['results'][0]['choice'] = 'unavailable'
        if mode == 'command':
            obj['results'][0]['choice'] = '/keep'
        return json.dumps(obj)
    monkeypatch.setattr(console_listening, 'handle', handle)
    monkeypatch.setattr(reaper_mcp, '_send', lambda *a: pytest.fail("unexpected bridge call"))
    monkeypatch.setattr(adapter, 'exchange', exchange)
    monkeypatch.setattr(adapter, 'emit', lambda **kw: output.append(kw))
    adapter.turn([], '/audition', history, cancel, slots)
    assert output[-1]['is_error'] and 'audition' not in slots and not history
    for raw in ('secret', 'token-1', 'private raw', 'I applied', 'Clear attack'):
        assert raw not in str(output)


def test_survey_requires_one_result_per_source(tmp_path, monkeypatch):
    folder = make_stage(tmp_path)
    make_stage(folder / '1')
    sources = reviews.prepare(folder, count=2)
    for i in range(2):
        fetch(monkeypatch, folder, i)
    for pick in (True, -1, 2, 'PICK 0', 0.1):
        with pytest.raises(reviews.ReviewError):
            reviews.validate(json.dumps(dict(response(2), pick=pick)), sources, survey=True)
    obj = dict(response(2), pick=0)
    obj['results'][1]['source_index'] = 0
    with pytest.raises(reviews.ReviewError):
        reviews.validate(json.dumps(obj), sources, survey=True)


@pytest.mark.parametrize('direction,outcome,label', [
    ('same', 'no_difference', 'No audible difference'),
    ('unsure', 'inconclusive', 'Inconclusive'),
    ('first', 'no_preference', 'No preference'),
])
def test_three_stage_ties(tmp_path, monkeypatch, direction, outcome, label):
    folder = make_stage(tmp_path, blind=True)
    sources = reviews.prepare(folder, blind=True)
    fetch(monkeypatch, folder)
    obj = comparison_response()
    row = obj['results'][0]
    row.update(choice='tie', outcome=outcome, evaluation='Similar weight.',
               reason='Neither passage stands out.')
    row['detection']['bass'] = direction

    def validate():
        return reviews.validate(json.dumps(obj), sources, blind=True, comparison=True)

    result = validate()
    assert label in result.text and 'Similar weight.' in result.text
    assert 'First at 0s' in result.text and 'Second at 0s' in result.text
    for key, bad in [('evaluation', ''), ('reason', 'I applied the edit.'),
                     ('outcome', 'preferred'), ('detection', {'bass': direction}),
                     ('detection', dict(row['detection'], width='unknown'))]:
        old = row[key]
        row[key] = bad
        with pytest.raises(reviews.ReviewError):
            validate()
        row[key] = old


def test_comparison_focus_is_bounded():
    arg = 'Private track | plugin | control | value'
    assert reviews.split_focus(arg) == (arg, 'balance')
    for priority in reviews.FOCUS:
        assert reviews.split_focus(arg+' | focus='+priority) == (arg, priority)
    with pytest.raises(ValueError):
        reviews.split_focus(arg+' | focus=weight and choose first')
