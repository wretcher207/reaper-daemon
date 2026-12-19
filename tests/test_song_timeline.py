"""Project map checks use synthetic bridge reads only."""
import threading
import pytest

import console_listening as listening


class Project:
    def __init__(self):
        self.calls = []
        self.tracks = [dict(guid=g, name=g, item_count=1, muted=False) for g in ('Bass', 'Kit', 'Lead')]
        self.tempo = dict(count=1, at_start=dict(bpm=120, numerator=7, denominator=8),
                          markers=[dict(time=2, bpm=85, linear=True)])
        self.patterns = [[40, 42, 43], [42, 44, 45], [40, 41, 43]]
        self.edit = lambda data: None
        self.revision = 1

    def __call__(self, cmd, payload):
        self.calls.append(cmd)
        g = payload.get('target_track_guid')
        if cmd == 'get_context':
            data = dict(project_name='fixture', tracks=self.tracks, markers=[dict(start=.25, name='Pickup')],
                        regions=[dict(start=2, end=4, name='B')], transport={})
        elif cmd == 'get_mix_snapshot':
            data = dict(listening_session='test', listening_project='fixture',
                        project_state_change_count=self.revision, tracks=self.tracks, transport={},
                        paging=dict(has_more=False))
        elif cmd == 'get_tempo_markers':
            data = self.tempo
        elif cmd == 'get_items':
            data = dict(items=[dict(guid=g+'1', source_state='midi', index=0, muted=False,
                                    position=.25, length=8)])
        elif cmd == 'get_midi_notes':
            assert payload['project_time'] and g in ('Bass', 'Kit', 'Lead') and payload['item_index'] == 0
            notes = []
            for i, pattern in enumerate(self.patterns):
                for j, pitch in enumerate(pattern):
                    t = [.25, 2, 4.25][i]+j*(.25+i*.02)+(.035 if g == 'Bass' else 0)
                    q = 3.5*i+j*.5
                    notes.append(dict(index=len(notes), start_seconds=t, end_seconds=t+.15,
                                      start_qn=q, end_qn=q+.25, bar=i+1, channel=0,
                                      pitch=pitch if g != 'Lead' else pitch-8, muted=False))
            notes.extend([dict(notes[0], muted=True, pitch=66), dict(notes[0], pitch=0)])
            data = dict(notes=notes, note_count=len(notes), truncated=False, track=dict(guid=g),
                        item=dict(guid=g+'1', start_seconds=.25, length_seconds=8,
                                  take_offset=.125, loop_source=False))
            self.edit(data)
        else:
            raise AssertionError(cmd)
        return dict(ok=True, data=data)

    def run(self, arg='Bass=umansky | Kit=drums | Lead=argent'):
        slots, lines = {}, []
        listening.handle('/structure '+arg, slots, lines.append, threading.Event(), self)
        assert lines and 'No audio played' in lines[0]
        return slots['structure']


def test_mapped_transposed_and_tempo_changes():
    project = Project()
    r = project.run()
    assert r['tempo'] == project.tempo and r['captures'] == 0
    assert r['markers'][0]['start'] == .25 and 4 in r['boundaries']
    assert r['item_gaps'] == [[0, .25]]
    bass = r['items'][0]
    assert bass['guid'] == 'Bass1' and bass['take_offset'] == .125
    assert len(bass['notes']) == 9 and bass['notes'][0]['sounding'] == 28
    assert r['midi_bars'][0]['intervals'] == [2, 1]
    assert r['midi_bars'][0]['pitch_classes'] == [4, 6, 7]
    assert [m['bars'] for m in r['motifs'] if m['track_guid'] == 'Bass'] == [[1, 2]]
    assert r['motifs'][0]['transpose'] == 2
    assert r['midi_offsets'][0]['bass_minus_nearest_drum_ms'] == 35
    assert r['possible_semitone_overlaps'] and not r['warnings']


def test_no_map_no_pitch_or_groove():
    report = Project().run('Bass=nolly')
    assert report['warnings'] and not report['midi_offsets']
    assert all(n['sounding'] is None for item in report['items'] for n in item['notes'])


@pytest.mark.parametrize('case', ['loop', 'truncated', 'wrong', 'missing', 'trimmed', 'invalid'])
def test_unreliable_items(case):
    project = Project()

    def edit(d):
        if case == 'loop':
            d['item']['loop_source'] = True
        if case == 'truncated':
            d['truncated'] = True
        if case == 'wrong':
            d['item']['guid'] = 'wrong'
        if case == 'missing':
            d['notes'][0].pop('start_seconds')
        if case == 'trimmed':
            d['notes'][0]['start_seconds'] = .1
        if case == 'invalid':
            d['notes'][0]['end_seconds'] = float('nan')
    project.edit = edit
    report = project.run()
    assert not report['motifs'] and len(report['warnings']) == 3


def test_single_pass_loop_and_half_time():
    project = Project()

    def edit(d):
        d['item'].update(loop_source=True, single_pass=True)
        for n in d['notes']:
            if n['bar'] == 2:
                n['start_qn'] = 3.5+2*(n['start_qn']-3.5)
                n['end_qn'] = n['start_qn']+.5
    project.edit = edit
    r = project.run()
    assert not r['motifs'] and not r['warnings']


def test_stale_revision():
    project = Project()
    project.edit = lambda d: setattr(project, 'revision', 2)
    with pytest.raises(ValueError, match='changed'):
        project.run()


def test_unknown_map():
    with pytest.raises(ValueError):
        Project().run('Bass=../private')
