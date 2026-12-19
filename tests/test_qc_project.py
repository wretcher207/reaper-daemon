"""Read-only scope, project timing and incomplete evidence."""
import threading
import pytest
import production_qc as qc
import console_listening as listening


class Fake:
    def __init__(self):
        self.calls = []
        self.track = dict(guid='track', name='Kit', fx=[dict(scope='track', guid='fx', name='EQ')])
        self.notes = [(36, 110, .1), (38, 87, .2), (36, 110, .3), (36, 110, .3)]
        self.truncated = self.stale = self.absent = False
        self.points = [(0, .1, 'base'), (.001, .9, 'base'), (.002, .1, 'layer')]

    def __call__(self, cmd, payload):
        self.calls.append(cmd)
        if cmd == 'get_mix_snapshot':
            data = dict(listening_session='s', listening_project='p', tracks=[self.track],
                        transport={}, paging=dict(has_more=False),
                        project_state_change_count=int(self.stale and len(self.calls)>1))
        else:
            assert payload['target_track_guid'] == 'track'
            if cmd == 'get_items':
                data = dict(item_count=1, items=[dict(index=0, guid='i', position=0, length=1,
                                                    muted=False, source_state='midi')])
            elif cmd == 'get_midi_notes':
                assert payload['project_time'] and payload['item_index'] == 0
                notes = [dict(index=i, pitch=p, velocity=v, muted=False, channel=0, start_seconds=t,
                              end_seconds=t+.05, start_qn=t*2, end_qn=t*2+.1)
                         for i,(p,v,t) in enumerate(self.notes)]
                data = dict(track=self.track, item=dict(guid='i', start_seconds=0, length_seconds=1,
                            loop_source=False, take_offset=0), notes=notes, note_count=len(notes),
                            truncated=self.truncated)
            elif cmd == 'get_fx_parameters':
                assert payload['fx_guid'] == 'fx'
                data = dict(track=self.track, fx=self.track['fx'][0], paging=dict(has_more=False),
                            parameters=[dict(index=4, name='Gain')])
            elif cmd == 'get_fx_param_automation':
                assert payload['fx_guid'] == 'fx' and payload['param_index'] == 4
                points = [dict(time=t, value=v, automation_item_id=lane) for t,v,lane in self.points]
                data = dict(track=self.track, fx=self.track['fx'][0], parameter=dict(index=4, name='Gain'),
                            envelope=dict(exists=not self.absent), points=points, point_count=len(points))
            else:
                raise AssertionError(cmd)
        return dict(ok=True, data=data)


def test_velocity_and_layer():
    send = Fake()
    result = qc.project(send, 'midi', 'Kit=drums', threading.Event())
    assert [f['detector'] for f in result['findings']] == ['velocity_repeat','layer']
    assert result['findings'][0]['start'] == .3
    assert result['notes_checked'] == 4
    assert result['complete']


def test_switches_and_ranges():
    send = Fake()
    send.notes = [(0, 127, .1), (40, 90, .2), (100, 90, .5)]
    r = qc.project(send, 'midi', 'Kit=argent', threading.Event())
    assert r['articulations'][0]['split'] == 'pinch'
    assert [f['pitch'] for f in r['findings']] == [100]


@pytest.mark.parametrize('kind', ['truncated', 'timing'])
def test_unsupported(kind):
    send = Fake()
    if kind == 'truncated':
        send.truncated = True
    else:
        send.notes.append((36, 110, float('nan')))
    r = qc.project(send, 'midi', 'Kit=drums', threading.Event())
    assert not r['complete'] and r['skipped'] and not r['findings']


def test_envelope_read_only():
    send = Fake()
    r = qc.project(send, 'automation', 'Kit | EQ | Gain', threading.Event())
    assert r['points_checked'] == 3
    assert [f['start'] for f in r['findings']] == [.001]
    send.points = []
    send.absent = True
    assert not qc.project(send, 'automation', 'Kit | EQ | Gain', threading.Event())['findings']


def test_ambiguous_or_stale():
    send = Fake()
    send.track['fx'] *= 2
    with pytest.raises(ValueError):
        qc.project(send, 'automation', 'Kit | EQ | Gain', threading.Event())
    send.stale = True
    send.calls.clear()
    with pytest.raises(ValueError, match='changed'):
        qc.project(send, 'midi', 'Kit=drums', threading.Event())


def test_help():
    listening.handle('/qc', {}, print, threading.Event(), None)
