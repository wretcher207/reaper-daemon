"""No DAW or model. Exercise producer decisions through panel commands."""
import json
import threading
import time

import pytest

import console_listening as listening
from listening_session import Session


@pytest.mark.parametrize('mode', ['keep', 'stale', 'timeout', 'cancel', 'expired', 'wrong'])
def test_decision(mode):
    writes = []
    snapshot = dict(listening_session='one', listening_project='p', project_state_change_count=5,
                    tracks=[], transport={}, paging={'has_more':False})
    ctx = dict(tracks=[])

    def send(cmd, payload):
        if cmd == 'get_context':
            return dict(ok=True, data=ctx)
        if cmd == 'get_mix_snapshot':
            return dict(ok=True, data=snapshot)
        assert cmd == 'keep_audition'
        writes.append(payload.copy())
        if mode == 'timeout':
            raise TimeoutError()
        return dict(ok=True, data={'value':.625})

    session = Session()
    session.sync(send, ctx)
    cancel = threading.Event()
    if mode == 'cancel':
        cancel.set()
    if mode == 'stale':
        snapshot['project_state_change_count'] += 1
    change = dict(expires=time.time()+(-1 if mode == 'expired' else 60), proposed_value=.625)
    slots = {'audition':dict(token='abc', change=change, session=session)}
    def keep():
        listening.handle('/keep wrong' if mode == 'wrong' else '/keep abc',
                         slots, print, cancel, send)
    if mode in ('keep','cancel'):
        keep()
    else:
        with pytest.raises(ValueError):
            keep()
    assert ('audition' in slots) == (mode == 'wrong')
    with pytest.raises(ValueError):
        keep()
    assert writes == ([change] if mode in ('keep','timeout') else [])


def test_blind_stdio_cannot_read_project():
    import subprocess
    import sys
    import console_codex
    import tempfile
    listening.ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=listening.ROOT) as folder:
        calls = [dict(jsonrpc='2.0',id=1,method='tools/list',params={}),
                 dict(jsonrpc='2.0',id=2,method='tools/call',
                      params=dict(name='get_context',arguments={}))]
        result = subprocess.run([sys.executable, console_codex.__file__, '--blind', folder],
                                input=''.join(json.dumps(c)+chr(10) for c in calls),
                                capture_output=True,text=True,check=True,timeout=15)
    catalog, denied = map(json.loads,result.stdout.splitlines())
    assert [t['name'] for t in catalog['result']['tools']] == ['listen_excerpt']
    assert denied['error']['code'] == -32602


def test_audition_priority_is_separate_from_setting(monkeypatch, tmp_path):
    import console_audition
    seen = []
    def preview(arg, *args):
        seen.append(arg)
        return dict(folder=tmp_path)
    monkeypatch.setattr(console_audition, 'audition_change', preview)
    setting = 'Private | Plugin | Output Gain | -0.5 dB'
    def run(suffix):
        return console_audition.handle('/audition', setting + suffix, None, {}, print,
                                       threading.Event(), None)
    with pytest.raises(ValueError):
        run(' | focus=private text')
    assert not seen
    assert run(' | focus=punch') == (tmp_path, 'punch')
    assert run('') == (tmp_path, 'balance')
    assert seen == [setting, setting]
