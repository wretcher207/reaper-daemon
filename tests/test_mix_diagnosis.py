import hashlib
import json

import pytest

import console_codex
import listening_session as live
import mix_diagnosis as mix
import reaper_mcp
import reaperd


def test_target_validation():
    ctx = dict(tracks=[dict(name='L',guid='g1',index=1,selected=True),
                       dict(name='L',guid='g2',index=2,selected=False)])
    assert mix.targets(ctx,None) == ctx['tracks'][:1]
    assert mix.targets(ctx,[]) == []
    assert mix.targets(ctx,['g2']) == ctx['tracks'][1:]
    for value in [['L'], ['bad'], ['g1','g1'], 'L']:
        with pytest.raises(ValueError):
            mix.targets(ctx, value)
    ctx['tracks'][1]['soloed'] = True
    with pytest.raises(ValueError,match='solo'):
        mix.targets(ctx,[])


def test_cache_guards(tmp_path):
    project = {'listening_session':'one','listening_project':'id',
               'project_state_change_count':1,'tracks':[{'name':'t','meters':{}}],
               'transport':{},'paging':{'has_more':False}}
    def send(cmd, payload):
        assert cmd == 'get_mix_snapshot'
        return dict(ok=True,data=project)
    session = live.Session()
    ctx = {'tracks':[]}
    spec = dict(guid='t',start_seconds=0,duration_seconds=2)
    path = tmp_path/'a'
    path.write_bytes(b'one')
    clip = dict(spec=spec,path=path,sha256=hashlib.sha256(b'one').hexdigest())
    session.sync(send,ctx)
    session.save(clip)
    project['tracks'][0]['meters']['left_peak'] = 1
    session.sync(send,ctx)
    assert session.get(spec)['cached']
    assert session.get(dict(spec,start_seconds=1)) is None
    path.write_bytes(b'corrupt')
    assert session.get(spec) is None
    project['project_state_change_count'] += 1
    with pytest.raises(ValueError,match='changed'):
        session.sync(send,ctx,continuing=True)
    assert not session.clips


def test_unverified_rejected():
    session = live.Session()
    data = dict(listening_session='s',listening_project='p',project_state_change_count=3,
                tracks=[],transport={},paging={'has_more':False})
    def send(cmd,payload):
        if cmd=='get_mix_snapshot':
            return dict(ok=True,data=data)
        assert payload['listening'] and payload['expected_revision']==3
        return dict(ok=True,data={'restored':False})
    session.sync(send,dict(tracks=[]))
    with pytest.raises(ValueError,match='restoration'):
        session.render(send,'capture_track_audio',{})


def test_measurements_and_bundle(tmp_path,monkeypatch):
    np = pytest.importorskip('numpy')
    sf = pytest.importorskip('soundfile')
    pytest.importorskip('scipy')
    monkeypatch.setattr(mix.listening,'ROOT',tmp_path)
    tone = .2*np.sin(2*np.pi*100*np.arange(48000)/48000)
    p = tmp_path/'test.wav'
    sf.write(p,np.stack((tone,tone),axis=1),48000)
    clip = dict(spec=dict(name='one',duration_seconds=1),guid='g',scope='master_output',
                lufs=-18,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),path=p,
                note='test',cached=False,media={})
    stats,bands = mix.analyze(clip)
    assert abs(stats['crest_db']-3.01)<.1
    assert stats['mono_loss_db']==0
    assert max(stats['band_rms_dbfs'],key=stats['band_rms_dbfs'].get)=='60-120'
    shared = mix.overlap(bands,bands*.25,['A','B'])['shared_bands'][0]
    assert shared['first_minus_second_db']==pytest.approx(6.02,abs=.01)
    assert shared['simultaneous_pct']==100
    folder,_=mix.stage_review({},[clip,clip],'test')
    import production_review
    production_review.prepare(folder)
    monkeypatch.setattr(console_codex,'STAGED',folder)
    assert console_codex.excerpt({'source_index':1})['content'][1]['type']=='audio'
    assert console_codex.excerpt({'source_index':'..'})['isError']
    assert console_codex.excerpt({'source_index':2})['isError']


def test_cli_and_mcp_surface():
    args = reaperd.build_parser().parse_args(['diagnose-mix','--track','one','--seconds','4'])
    assert args.track==['one'] and args.seconds==4
    assert 'diagnose_mix' in reaper_mcp._TOOL_BY_NAME
    assert 'diagnose_mix' not in console_codex.READS
    assert reaper_mcp.tool_diagnose_mix({'seconds':9})['isError']
