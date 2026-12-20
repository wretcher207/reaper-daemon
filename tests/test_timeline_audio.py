"""Generated audio only. Exercise local analysis and a single scripted review."""
import json
import threading

import pytest

np = pytest.importorskip('numpy')
sf = pytest.importorskip('soundfile')
pytest.importorskip('scipy')

import console_codex as adapter
import console_listening as listening
from listening_session import Session
from tools.mix_plan import Controls
import timeline_audio as audio


@pytest.fixture
def master(tmp_path, monkeypatch):
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'staged')
    rate = 16000
    t = np.arange(rate//2)/rate
    phrase = np.concatenate([.2*np.sin(2*np.pi*hz*t) for hz in (440, 660, 440, 550)])
    x = np.concatenate((phrase, phrase*.25, np.zeros(rate*2), phrase, phrase*.6))
    path = tmp_path/'test master.wav'
    sf.write(path, np.column_stack((x, -x)), rate)
    return path


def callback(monkeypatch, count=3, skip=False):
    def listen(folder, question, cancel):
        monkeypatch.setattr(adapter, 'STAGED', folder)
        monkeypatch.setattr(adapter, 'BLIND', True)
        assert 'test master' not in question
        rows = []
        for i in range(count):
            if not skip or i:
                result = adapter.excerpt(dict(source_index=i))
                assert result['content'][1]['type'] == 'audio'
                assert 'single excerpt' in result['content'][0]['text']
            obs = dict(position='single', start_s=.2, end_s=.4, detail='Scripted observation.')
            rows.append(dict(source_index=i, uncertainty='medium', observations=[obs]))
        return json.dumps(dict(schema_version=1, summary='Try a shorter pause before the return.',
                               results=rows))
    return listen


def test_bars_rests_and_pickup(master):
    report = audio.master(master, bar_edges=[0, 2, 4, 6, 8, 10])
    assert report['grid'] == 'bars' and report['full_file']
    assert report['seconds_analyzed'] == 10 and report['seconds_heard'] == 0
    assert not report['skipped_ranges'] and 4 in report['possible_boundaries']
    assert report['windows'][2]['rests'] == [[4, 6]]
    assert report['windows'][0]['pitch_class_estimates'][0] == 9
    assert report['similar_audio_windows']
    assert audio.master(master, bar_edges=[0, .25, 2, 4.5, 10])['windows'][0]['end'] == .25


def test_arrangement(master, monkeypatch):
    r = audio.arrangement(audio.master(master), callback(monkeypatch), path=master)
    assert r['seconds_heard'] == 6 and r['reviews'] == 1
    assert len(r['observations']) == 3 and r['alternative'].startswith('Try')
    assert sum(b-a for a, b in r['unheard_ranges']) == 4
    assert r['observations'][-1]['start'] == r['reviewed_ranges'][-1][0]+.2


@pytest.mark.parametrize('case', ['receipt', 'changed', 'silent', 'cancel', 'grid'])
def test_failures(master, monkeypatch, case):
    r = audio.master(master)
    event = threading.Event()
    if case == 'changed':
        master.write_bytes(b'changed')
    if case == 'cancel':
        event.set()
    if case == 'silent':
        sf.write(master, np.zeros(16000), 16000)
    with pytest.raises(ValueError):
        if case == 'silent':
            audio.master(master)
        elif case == 'grid':
            audio.master(master, bar_edges=[0, 5, 4, 10])
        else:
            audio.arrangement(r, callback(monkeypatch, skip=True), path=master, cancel=event)


def test_cache_only(master, tmp_path, monkeypatch):
    send, session = Controls(), Session()
    session.sync(send, listening.context(send))
    x, rate = sf.read(master, frames=32000)
    path = tmp_path/'passage.wav'
    sf.write(path, x, rate)
    spec = dict(project='Generated', name='master', guid=None, start_seconds=12, duration_seconds=2)
    session.save(dict(spec=spec, scope='master_output', path=path, sha256=audio._hash(path)))
    slots = dict(session=session, survey_windows=(session.state, [dict(start=12, seconds=2)], 30))
    listening.handle('/arrangement review cached', slots, print, threading.Event(), send,
                     arrangement_listener=callback(monkeypatch, 1))
    r = slots['arrangement']
    assert not r['full_file'] and r['seconds_analyzed'] == r['seconds_heard'] == 2
    assert r['skipped_ranges'] == [[0, 12], [14, 30]] and r['observations'][0]['start'] == 12.2
    path.write_bytes(b'tamper')
    with pytest.raises(ValueError):
        listening.handle('/arrangement cached', slots, print, threading.Event(), send)
    assert 'arrangement' not in slots


def test_local_only_and_explicit_review(master, monkeypatch):
    import sys
    slots = {}
    monkeypatch.setattr(adapter, 'answer', lambda _: None)
    monkeypatch.setattr(sys, 'argv', ['console', 'fake', 'python'])
    calls = []

    def exchange(argv, question, event):
        args = json.loads(next(a.split('=', 1)[1] for a in argv if a.startswith('mcp_servers.reaper.args=')))
        assert args[1] == '--blind' and 'get_context' not in str(argv)
        calls.append(question)
        return callback(monkeypatch)(audio.Path(args[2]), question, event)
    monkeypatch.setattr(adapter, 'exchange', exchange)
    for arg in ('', ' file '+str(master)):
        adapter._listening('/arrangement'+arg, '/arrangement', slots, threading.Event(), [])
    assert not calls and slots['arrangement']['seconds_heard'] == 0
    adapter._listening('/arrangement review file '+str(master), '/arrangement', slots, threading.Event(), [])
    assert len(calls) == 1 and slots['arrangement']['seconds_heard'] == 6
