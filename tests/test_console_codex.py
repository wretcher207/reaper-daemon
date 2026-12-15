"""Offline tests for the opt-in Codex adapter. No account or DAW needed."""
import base64
import hashlib
import json
import subprocess
import sys
import threading

import console_codex as adapter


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
