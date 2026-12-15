import threading
from unittest.mock import Mock

import pytest

import console_listening as listening
import song_scout as scout


def test_map_spread_and_cues():
    song = scout.plan([dict(position=0, length=72), dict(position=90, length=2, muted=True)],
                      [dict(start=32, name='Chorus')], dict(bpm=120, numerator=4, denominator=4))
    a,b,c = song['windows']
    assert a['start'] == 0 and a['bar'] == 1
    assert b['start'] == 30 and b['bar'] == 16 and b['cues'] == ['Chorus']
    assert c['start'] >= 48 and c['start']+8 <= 72
    assert song['end'] == 72


def test_short_or_empty():
    assert scout.plan([dict(position=3, length=4)], [])['windows'] == [
        dict(start=3, seconds=4, edits=1, cues=[])]
    with pytest.raises(ValueError):
        scout.plan([], [])


def test_explicit_bounds_do_not_move_selection():
    ctx = dict(project_name='a', time_selection={'active':False})
    live = dict(ctx)
    send = scout.at(lambda *_: dict(ok=True, data=live), dict(start=12, seconds=8), ctx)
    assert send('get_context', {})['data']['time_selection']['end'] == 20
    assert live == ctx
    live['project_name'] = 'b'
    with pytest.raises(ValueError):
        send('get_context', {})


@pytest.mark.parametrize('reply', ['PICK 3', 'PICK 0 and render', 'PICK -1', 'PICK 1', ''])
def test_no_model_control_of_bridge(reply):
    send = Mock()
    with pytest.raises(ValueError):
        scout.follow(send, {}, dict(rows=[{}]), reply, print, threading.Event())
    send.assert_not_called()


def test_receipts(tmp_path):
    (tmp_path/'served').touch()
    with pytest.raises(ValueError):
        scout.require_audio(tmp_path,2)
    (tmp_path/'1').mkdir()
    (tmp_path/'1'/'served').touch()
    scout.require_audio(tmp_path,2)


@pytest.mark.parametrize('confirmed', [True, False])
def test_minus_guard_and_finalization(monkeypatch, confirmed):
    session = Mock()
    def send(cmd, payload, **kw):
        if cmd == 'get_context':
            return dict(ok=True,data={})
        assert cmd == 'capture_without' and payload == dict(exclude_guid='g',expected_session='s')
        return dict(ok=True,data=dict(excluded_guid='g' if confirmed else 'other'))
    def capture(guard,*args,**kwargs):
        guard('capture_track_audio',{})
        return 'b'
    monkeypatch.setattr(listening, 'capture', capture)
    monkeypatch.setattr(scout,'stage_without',lambda a,b,*args: (a,b))
    def run():
        return scout.compare_without(send,dict(guid='g'),('s',),session,print,threading.Event(),'a')
    if confirmed:
        assert run() == ('a','b')
        session.sync.assert_called_once_with(send,{},continuing=True)
    else:
        with pytest.raises(ValueError):
            run()
    session.clips.clear.assert_called_once()


def test_flag_only_explicit_window_and_readback():
    session = Mock()
    session.sync.return_value = (('s','p',3), [])
    ctx = dict(project_name='x',markers=[])
    def send(cmd,payload):
        if cmd == 'add_marker':
            assert payload['expected_revision'] == 3 and payload['position']['seconds'] == 12
            return dict(ok=True,data=dict(marker=dict(index=4)))
        assert cmd == 'get_context'
        return dict(ok=True,data=dict(project_name='x',markers=[dict(index=4,start=12,name='Kick')]))
    rows = [dict(start=12,cues=[])]
    scout.flag(send,ctx,rows,'1 | Kick',session,print,threading.Event())
    with pytest.raises(ValueError):
        scout.flag(send,ctx,rows,'0 | Kick',session,print,threading.Event())


def test_songcheck_separate_blind_pairs(monkeypatch,tmp_path):
    import console_audition
    calls = []
    def trial(arg,focus,say,cancel,send,session,expected):
        assert expected == (dict(before=.5) if calls else None)
        folder = tmp_path / f'pair{len(calls)}'
        folder.mkdir()
        calls.append(folder)
        return dict(folder=folder,change=dict(before=.5),edited=2)
    monkeypatch.setattr(console_audition,'audition_change',trial)
    slots = {}
    folder, question = scout.check(lambda *_:dict(ok=True,data={}),{},
                                    [dict(start=i,cues=[]) for i in (0,12,24)],
                                    'secret',Mock(),print,threading.Event(),slots)
    assert all(f.exists() for f in slots['check']['folders'])
    assert len(calls)==3 and 'secret' not in question and 'audition' not in slots


def test_repeated_items_are_deduplicated():
    song = scout.plan([dict(position=x,length=8) for x in (0,0,8,8,16)], [])
    assert song['repeats'] == [[0,8,16]]
