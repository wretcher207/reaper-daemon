import hashlib
import json
import shutil
import threading
from unittest.mock import Mock

import pytest

import console_listening as listening
import reference_mix as ref


def test_commands():
    assert {'/reference', '/refmap', '/refplay'} <= listening.COMMANDS


@pytest.mark.parametrize('offset', ['-1','nan','inf','bad'])
def test_invalid_offset(tmp_path, offset):
    path = tmp_path/'space here.wav'
    path.touch()
    with pytest.raises(ValueError):
        ref.parse(f'{path} | {offset}', False)
    assert ref.parse(f'"{path}" | auto | bass', True) == (path,None,'bass')
    with pytest.raises(ValueError):
        ref.parse(f'{path} | 1', True)


def test_replay_only_verified_files(tmp_path, monkeypatch):
    path = tmp_path/'AB.wav'
    path.write_bytes(b'a')
    slots = dict(reference_pairs=[(path,hashlib.sha256(b'a').hexdigest())])
    play = Mock()
    monkeypatch.setattr(listening, 'play', play)
    cancel = threading.Event()
    listening.handle('/refplay 1',slots,print,cancel,None)
    play.assert_called_once_with(path,cancel)
    path.write_bytes(b'b')
    for arg in ('0','1','2'):
        with pytest.raises(ValueError):
            listening.handle('/refplay '+arg,slots,print,cancel,None)


def test_choose():
    pytest.importorskip('scipy')
    np = pytest.importorskip('numpy')
    target = np.tile(np.array([1.,.01,.1,.05]),25)
    power = np.r_[np.zeros(100),target,np.ones(100),target]
    used = []
    cancel = threading.Event()
    assert ref.choose(power,target,used,cancel) == (100,False)
    assert ref.choose(power,target,used,cancel) == (300,False)
    assert ref.choose(target,target,[(0,100)],cancel) == (0,True)
    cancel.set()
    with pytest.raises(ValueError,match='cancelled'):
        ref.choose(power,target,[],cancel)


def test_silence_and_mono(tmp_path):
    np = pytest.importorskip('numpy')
    sf = pytest.importorskip('soundfile')
    for channels in (1,2):
        p = tmp_path/'empty.wav'
        sf.write(p,np.zeros((44100,channels)),44100)
        with sf.SoundFile(p) as f:
            with pytest.raises(ValueError):
                ref.validate(f,1,0)
                ref.scan(f,threading.Event())
            with pytest.raises(ValueError):
                ref.validate(f,1,1)


@pytest.mark.parametrize('cmd', ['/reference','/refmap'])
def test_command_to_staged_pairs(tmp_path,monkeypatch,cmd):
    np = pytest.importorskip('numpy')
    sf = pytest.importorskip('soundfile')
    pytest.importorskip('scipy')
    if not shutil.which('ffmpeg'):
        pytest.skip('Requires FFmpeg')
    monkeypatch.setattr(listening,'ROOT',tmp_path)
    def tone(rate):
        t = np.arange(2*rate)/rate
        return np.column_stack([np.sin(2*np.pi*hz*t) for hz in (90,1500)])
    p = tmp_path/'mix.wav'
    r = tmp_path/'private reference.wav'
    sf.write(p,tone(48000)*.4,48000,subtype='PCM_24')
    sf.write(r,np.vstack([np.zeros((44100,2)),tone(44100)*.1]),44100,subtype='PCM_24')
    ctx = dict(project_name='studio',transport={},tracks=[],
               time_selection=dict(start=0,end=2,active=True))
    def send(command,payload):
        assert command == 'get_context'
        return dict(ok=True,data=ctx)
    def capture(scoped,*args,**kwargs):
        spec = listening.window(listening.context(scoped),None,False)
        return dict(path=p,scope='master_output',note='master',spec=spec,
                    sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    monkeypatch.setattr(listening,'capture',capture)
    monkeypatch.setattr(ref.song_scout,'begin',lambda *_:(ctx,dict(windows=[
        dict(start=0,seconds=2),dict(start=3,seconds=2)])))
    slots = dict(session=Mock())
    start = 'auto' if cmd == '/refmap' else '1'
    folder, prompt = listening.handle(f'{cmd} "{r}" | {start} | low end',
                                       slots,print,threading.Event(),send)
    assert 'low end' in prompt and str(r) not in prompt
    report = json.loads((folder/'reference.json').read_text())
    rows = report['pairs']
    assert report['comparable_indices'] == []
    assert 'weak pairs only' in prompt
    assert all(r['similarity']['score'] <= 54 for r in rows)
    assert len(rows) == len(slots['reference_pairs']) == (2 if cmd=='/refmap' else 1)
    for i,row in enumerate(rows):
        assert row['reference_start'] == 1
        assert row['original_lufs'][0]-row['original_lufs'][1] == pytest.approx(12.04,abs=.06)
        assert abs(row['mix_minus_reference_db']['60-120']) <= .05
        delivered = folder/str(i) if i else folder
        levels = json.loads((delivered/'clip.json').read_text())['matched_lufs']
        assert abs(levels[0]-levels[1]) <= .1
        audio,rate = sf.read(delivered/'clip.wav')
        assert len(audio)==4.5*rate and not audio[2*rate:-2*rate].any()


def test_help_never_renders():
    send = Mock()
    for cmd in ('/reference','/refmap'):
        assert listening.handle(cmd,{},print,threading.Event(),send) is None
    send.assert_not_called()


def test_confidence_limits_and_reasons():
    base = dict(seconds=8, accents=3, bursts=0, spread=6, rests=0, pulse=[.2,.4,.3])
    assert ref.confidence(base,base)['score'] == 100
    for profile, reason in [(dict(base,seconds=2),'less than three seconds'),
                            (dict(base,accents=.2),'too few distinct accents')]:
        weak = ref.confidence(profile,profile)
        assert weak['tier'] == 'weak' and weak['limitation'] == reason
    faster = dict(base,accents=6,bursts=3)
    assert ref.confidence(base,faster)['tier'] == 'usable'
    assert ref.confidence(base,faster)['limitation'] == 'rapid bursts'
    gated = dict(faster, spread=19, rests=.12)
    assert ref.confidence(base,gated)['tier'] == 'weak'
    assert ref.confidence(base,gated) == ref.confidence(gated,base)


def test_rhythm_rejects_mismatch_preserves_level_changes():
    np = pytest.importorskip('numpy')
    pytest.importorskip('scipy')
    slow = np.tile([1]+[.08]*24,16)
    fast = np.tile([1]+[.08]*4,80)
    a = ref.profile(slow)
    assert ref.confidence(a,ref.profile(slow*.01))['score'] == 100
    assert ref.confidence(a,ref.profile(fast))['tier'] == 'weak'
    # An overlapping strong candidate beats a distinct but unrelated one.
    pos, overlap = ref.choose(np.r_[slow,fast],slow,[(0,400)],threading.Event())
    assert pos == 0 and overlap
    for invalid in (np.zeros(400),np.full(400,np.nan),np.ones(2)):
        with pytest.raises(ValueError):
            ref.profile(invalid)


def test_musical_similarity_and_selection():
    np = pytest.importorskip('numpy')
    pytest.importorskip('scipy')
    rate = 48000
    t = np.arange(rate//2)/rate
    def passage(notes, extra=0):
        signal = np.concatenate([(np.sin(2*np.pi*f*t) + extra*np.sin(2*np.pi*6000*t))
                                 * np.exp(-5*t) for f in notes])
        return np.column_stack((signal, -signal))
    def music(x):
        return ref.musical_profile(ref.spectrum(x, rate))
    notes = [440, 550, 660, 880]*2
    x = passage(notes)
    other = passage(sorted(notes))
    power = ref.envelope(x, rate)
    p = ref.profile(power)
    rhythm = ref.confidence(p, p)
    def score(y):
        return ref.similarity(rhythm, music(x), music(y))
    assert score(.2*x)['score'] == 100
    assert score(other)['components']['melody'] < 60
    assert score(passage(notes, 2))['components']['instrumentation'] < 50
    assert score(np.tile(x[:rate//10], (40,1)))['components']['genre_compatibility'] < 100
    frames = ref.spectrum(np.vstack((other, x)), rate)
    pos, _ = ref.choose(np.tile(power, 2), power, [], threading.Event(),
                        (music(x), lambda i: frames[i//5:i//5+40]))
    assert pos == 200


def test_pitch_unavailable_and_weak_rhythm_caps():
    np = pytest.importorskip('numpy')
    pytest.importorskip('scipy')
    p = ref.profile(np.tile([1]+[.1]*24, 8))
    frames = np.ones((40,18))
    flat = ref.musical_profile(frames)
    result = ref.similarity(ref.confidence(p,p), flat, flat)
    assert result['components']['melody'] is None
    assert result['score'] == 79
    weak = ref.confidence(p, dict(p, accents=0))
    assert ref.similarity(weak, flat, flat)['score'] <= 54
