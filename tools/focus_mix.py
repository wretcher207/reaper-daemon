"""Run /focusmix on deterministic local controls. No live sender or model."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

import production_focus as focus
from listening_session import Session


class Snapshot:
    def __init__(self):
        self.calls = []
        self.tracks = [dict(index=i, guid=f'synthetic-{i}', name=name, selected=True,
                            item_count=0, route='master')
                       for i, name in enumerate(['Drums', 'Bass'], 1)]

    def __call__(self, command, payload):
        self.calls.append(command)
        if command == 'get_context':
            data = dict(project_name='Generated', time_selection=dict(active=True, start=12, end=14),
                        transport={}, tracks=self.tracks)
        elif command == 'get_mix_snapshot':
            data = dict(listening_session='offline', listening_project='generated',
                        project_state_change_count=1, tracks=self.tracks, transport={},
                        paging=dict(has_more=False))
        else:
            raise AssertionError('Only offline snapshot reads are available.')
        return dict(ok=True, data=data)


def fixture(folder, *, send=None):
    import numpy as np
    import soundfile as sf
    from tools.listening_test import loudness
    folder.mkdir(parents=True)
    send, session = send or Snapshot(), Session()
    ctx = focus.mix.listening.context(send)
    session.sync(send, ctx)
    rate = 48000
    t = np.arange(rate*2)/rate
    # Independent master reference, never reconstructed from the isolated clips.
    for i, (role, hz) in enumerate([('master', 90), ('drum bus', 80), ('bass', 95)]):
        x = np.zeros_like(t)
        for at, delay in zip([.3, .95, 1.6], [0, .035, -.020]):
            local = t-at-(delay if i == 2 else 0)
            inside = (local >= -1e-9) & (local < .24)
            u = local[inside]
            x[inside] = .3*np.cos(2*np.pi*hz*u)*np.exp(-15*u)
        samples = np.column_stack([x, x])
        path = folder/f'{i}.wav'
        sf.write(path, samples, rate, subtype='PCM_24')
        track = send.tracks[i-1] if i else None
        spec = focus.mix.listening.window(ctx, None, track['guid'] if track else False)
        session.save(dict(spec=spec, kind='synthetic', role=role, guid=spec['guid'],
                          scope='isolated_track' if i else 'master_output', path=path,
                          route=track['route'] if i else 'output', cached=False, media={},
                          note='Independent generated timing control.',
                          warning=('Drum bus cannot establish the isolated kick sound.' if i == 1
                                   else 'Independent synthetic control. No physical routing.'),
                          lufs=loudness(sf.read(path)[0], rate),
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    return send, session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['/focusmix'])
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        send, session = fixture(Path(tmp)/'sources')
        path, digest = focus.investigate(send, session, args.folder)
    report = json.loads(path.read_bytes())
    print(path, digest)
    for i, span in enumerate(report['spans']):
        focus.replay(path, digest, i)
        print(span['project_start_s'], span['project_end_s'], span['pairs'])


if __name__ == '__main__':
    main()
