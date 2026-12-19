"""P12 with a synthetic host. Never import a live sender or open a REAPER tab."""
from copy import deepcopy
from pathlib import Path
import shutil
from threading import Event

import pytest

import creative_candidates as plans
import creative_audition as audition
import drum_workshop as workshop
import songplan


class Studio:
    simulated = True

    def empty(self, tab):
        return self.tabs[tab] == {'revision': 0}

    def __init__(self):
        self.tabs = {'source': {'revision': 42}}
        self.active = 'source'
        self.log = []
        self.fault = None

    def snapshot(self):
        return dict(active=self.active, project='Demo', stopped=True, tabs=list(self.tabs),
                    source=self.tabs['source']['revision'], session='fixture',
                    revision=self.tabs[self.active]['revision'])

    def dispatch(self, expected, command, payload):
        assert expected == self.snapshot()
        self.log.append(command)
        if command == 'new_project_tab':
            if self.fault != 'same':
                self.active = f'tab{len(self.tabs)}'
                self.tabs[self.active] = dict(revision=0)
            return {'ok': True}
        assert self.active != 'source'
        tab = self.tabs[self.active]
        tab['revision'] += 1
        if command == 'set_tempo':
            tab['bpm'] = payload['bpm']
        if command == 'add_fx_chain':
            tab.update(chain=payload['chain_name'], routing='stereo')
        if self.fault == 'switch':
            self.active = 'source'
        return {'ok': not (command == 'add_track' and self.fault == 'partial')}

    def sound(self, tab):
        return self.tabs[tab].get('chain'), self.tabs[tab].get('routing')

    def render_groove(self, root, *, dsl_text, kit_map, seed, **kwargs):
        assert kwargs['expected'] == self.snapshot()
        assert self.active != 'source'
        score = f'@map {kit_map}\n'+dsl_text
        rows, info = workshop.drum_notes(score, seed)
        self.tabs[self.active].update(rows=rows, ppq=info['ppq'], kit=kit_map)
        self.tabs[self.active]['revision'] += 1
        return 0, 'simulated'

    def readback(self, tab):
        rows = deepcopy(self.tabs[tab]['rows'])
        if self.fault in ('dur', 'pitch', 'vel', 'tick'):
            rows[0][self.fault] += 1
        return self.tabs[tab]['ppq'], rows

    def capture(self, expected, frames, rate):
        import numpy as np
        assert expected == self.snapshot() and self.active != 'source'
        self.log.append('capture')
        if self.fault == 'silent':
            return np.zeros((frames, 2))
        if self.fault == 'drift':
            self.tabs[self.active]['routing'] = 'other'
        if self.fault == 'repeat':
            return np.full((frames, 2), .1)
        # Short test pulses follow the verified events, with different timbres per family.
        tab = self.tabs[self.active]
        kit = workshop.groovekit.load_maps()[tab['kit']]
        x = np.zeros(frames)
        t = np.arange(rate//8)/rate
        for note in tab['rows']:
            start = round(note['tick']*60*rate/(tab['ppq']*tab['bpm']))
            frequency = {kit['KICK_R']: 95, kit['KICK_L']: 95, kit['SNARE']: 325}.get(note['pitch'], 2100)
            pulse = np.sin(2*np.pi*frequency*t)*np.exp(-36*t)
            x[start:start+len(t)] += pulse*note['vel']/600
        return np.column_stack((x, x))


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(plans, 'OUTPUT', tmp_path)
    monkeypatch.setattr(plans.history, 'required', lambda: False)
    library = songplan.inst.load_library(str(plans.ROOT), include_user=False)
    library['monarch-drums']['chain'] = 'fixture'
    monkeypatch.setattr(songplan.inst, 'load_library', lambda root: library)
    snapshot = dict(project='Demo', regions=[dict(name='A', start=0, end=3)],
                    tempo=dict(count=0, markers=[], at_start=dict(bpm=160, numerator=4, denominator=4)),
                    items=[dict(muted=False, notes=[dict(start=1)])])
    result = plans.prepare('Demo | A | 2 | drums=monarch-drums | build | hit | rest', snapshot, Event())
    host = Studio()
    return result, host, library


def prepare(case):
    result, host, _ = case
    return audition.Comparison(result, host, source='source', template='fixture', routing='stereo')


@pytest.mark.parametrize('fault', ['same', 'switch', 'partial', 'dur', 'tick', 'pitch', 'vel'])
def test_guarded_draft(case, fault):
    run = prepare(case)
    host = case[1]
    host.fault = fault
    with pytest.raises(ValueError):
        run.hear(run.request(), Event())
    assert host.tabs['source'] == {'revision':42}
    assert 'capture' not in host.log and host.log.count('new_project_tab') == 1
    assert run.state == 'recovery_required'
    with pytest.raises(ValueError):
        run.hear(run.request(), Event())


def test_missing_library(case):
    del case[2]['monarch-drums']['chain']
    with pytest.raises(ValueError, match='chain'):
        prepare(case)
    assert not case[1].log


@pytest.mark.parametrize('fault', ['meter','duplicate','approval','sheet','source','budget','cancel'])
def test_no_write(case, fault):
    result, host, _ = case
    if fault == 'meter':
        result['brief']['meter'] = '7/8'
    if fault == 'duplicate':
        result['plans']['contrast'] = result['plans']['continuation']
    cancel = Event()
    with pytest.raises((ValueError, InterruptedError)):
        run = prepare(case)
        approval = run.request()
        if fault == 'approval':
            approval['fingerprints'].clear()
        if fault == 'sheet':
            (Path(result['workspace'])/'fresh'/'sheet.json').write_text('{}')
        if fault == 'source':
            host.tabs['source']['revision'] += 1
        if fault == 'budget':
            approval['captures'] = 4
        if fault == 'cancel':
            cancel.set()
        run.hear(approval, cancel)
    assert not host.log


def audio():
    pytest.importorskip('numpy')
    pytest.importorskip('soundfile')
    pytest.importorskip('scipy')
    if not shutil.which('ffmpeg'):
        pytest.skip('ffmpeg required')


@pytest.mark.parametrize('fault', ['silent','drift','repeat'])
def test_bad_capture(case, fault):
    audio()
    run = prepare(case)
    case[1].fault = fault
    with pytest.raises(ValueError):
        run.hear(run.request(), Event())
    assert run.captures == (2 if fault == 'repeat' else 1)
    assert run.state == 'recovery_required'


def test_three_and_revision(case):
    audio()
    import soundfile as sf
    from tools.listening_test import loudness
    run = prepare(case)
    host = case[1]
    approval = run.request()
    clips = run.hear(approval, Event())
    assert len(clips) == 3 and run.captures == 3 and len(host.tabs) == 4
    assert {p.name for p in clips} == {'1.wav','2.wav','3.wav'}
    levels = [loudness(*sf.read(path)) for path in clips]
    assert max(levels)-min(levels) <= .1
    original_bytes = clips[1].read_bytes()
    clips[1].write_bytes(b'changed')
    with pytest.raises(ValueError, match='Preview changed'):
        run.select(2, 'Stale preview')
    clips[1].write_bytes(original_bytes)
    old = deepcopy(host.tabs)
    seen = []
    run.review(lambda paths: seen.append(paths), Event())
    with pytest.raises(ValueError):
        run.review(lambda paths: seen.append(paths), Event())
    assert seen == [clips]
    revision = run.revise(2, 'thin')
    assert revision['captures'] == 1 and revision['fingerprints'][0] not in approval['fingerprints']
    with pytest.raises(ValueError):
        run.hear(approval, Event())
    updated = run.hear(revision, Event())
    assert len(updated) == 3 and run.captures == 4
    assert all(host.tabs[k] == v for k,v in old.items())
    with pytest.raises(ValueError):
        run.revise(1,'hold')
    run.review(lambda paths: seen.append(paths), Event())
    assert len(seen) == 2
    host.fault = 'vel'
    with pytest.raises(ValueError, match='part changed'):
        run.select(2, 'Stale draft')
    host.fault = None
    result = run.select(2, 'Leave space for the next downbeat')
    assert result['tab'] == 'tab4' and result['fingerprint'] == revision['fingerprints'][0]
    assert host.tabs['source'] == {'revision':42}
    assert run.state == 'selected'


def test_no_live_host_or_open_transport(case):
    host = case[1]
    host.simulated = False
    with pytest.raises(ValueError, match='disabled'):
        prepare(case)
    host.simulated = True
    snapshot = host.snapshot()
    host.snapshot = lambda: dict(snapshot, stopped=False)
    with pytest.raises(ValueError, match='transport'):
        prepare(case)
    assert not host.log


def test_identical_scores_with_different_titles(case):
    result, host, _ = case
    folder = Path(result['workspace'])
    sheet = workshop.read_json(folder/'fresh'/'sheet.json')
    sheet['title'] = 'Contrast'
    altered = result['plans']['contrast']
    altered['fingerprint'] = songplan.fingerprint(sheet)
    altered['dsl_sha256'] = result['plans']['continuation']['dsl_sha256']
    import json
    (folder/'contrast'/'sheet.json').write_text(json.dumps(sheet))
    (folder/'directions.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='overlap'):
        prepare(case)
    assert not host.log
