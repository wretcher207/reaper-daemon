"""Offline /mixtry exercise with a generated two-track mix and scripted reviewer."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import threading

import console_listening as listening
from listening_session import Session
import mix_diagnosis
from production_mix import Planner
from production_trial import mixtry
from tools.mix_plan import Controls, scripted


class Simulation(Controls):
    preview_values = (.4875,)

    def __init__(self):
        import numpy as np
        super().__init__()
        self.revision = 1
        self.history = []
        self.captures = []
        self.rate = 48000
        t = np.arange(self.rate*2)/self.rate
        phase = t % .5
        drum = .35*np.exp(-16*phase)*np.sin(2*np.pi*80*t)
        bass = .18*np.sin(2*np.pi*95*t)*np.exp(-2*phase)
        self.drums = np.column_stack([drum, drum])
        self.bass = np.column_stack([bass, bass])
        self.master = self.drums+self.bass
        self.variant = self.drums+self.bass*10**(-.5/20)
        for track in self.tracks:
            track.update(soloed=False)

    def samples(self, start, change):
        return self.variant if change else self.master

    def __call__(self, cmd, payload, **kwargs):
        import soundfile as sf
        from tools.listening_test import loudness
        if cmd == 'get_mix_snapshot':
            reply = super().__call__(cmd, payload)
            reply['data']['project_state_change_count'] = self.revision
            return reply
        if cmd == 'get_capture_preflight':
            return dict(ok=True, data=dict(capture_allowed=True))
        if cmd not in ('capture_track_audio', 'audition_change', 'keep_audition'):
            return super().__call__(cmd, payload)
        self.calls.append(cmd)
        assert payload['expected_revision'] == self.revision
        assert payload['expected_project'] == 'generated'
        self.revision += 1
        if cmd != 'capture_track_audio':
            assert payload['expected_session'] == 'offline'
            assert payload['before'] == self.knob['normalized_value'] == .5
            assert payload['proposed_value'] in self.preview_values
        if cmd == 'keep_audition':
            self.history.append(('Keep audition: Bass / Band 1 Gain', self.knob.copy()))
            self.knob.update(normalized_value=.4875, formatted_value='-0.5 dB')
            return dict(ok=True, data=dict(value=.4875))
        self.captures.append((cmd, payload['start_seconds'], payload['duration_seconds']))
        change = cmd == 'audition_change'
        samples = self.samples(payload['start_seconds'], change)
        sf.write(payload['output_file'], samples, self.rate, subtype='PCM_24')
        data = dict(file_path=payload['output_file'], start_seconds=payload['start_seconds'], duration_seconds=2,
                    restored=True, revision_after=self.revision, listening_media=dict(still_offline=0),
                    capture_scope='master_output', track=dict(guid='master'),
                    render_loudness_lufs=loudness(samples, self.rate))
        if change:
            value = payload['proposed_value']
            data['audition'] = dict(value=value, formatted=f'{(value-.5)*40:.1f} dB')
        return dict(ok=True, data=data)

    def undo(self):
        name, self.knob = self.history.pop()
        self.revision += 1
        return name


def setup(folder, send):
    import soundfile as sf
    from tools.listening_test import loudness
    session = Session()
    ctx = listening.context(send)
    session.sync(send, ctx)
    for i, samples in enumerate([send.master, send.drums, send.bass]):
        guid = f'synthetic-{i}' if i else None
        spec = listening.window(ctx, None, guid)
        path = folder/f'{i}.wav'
        sf.write(path, samples, send.rate, subtype='PCM_24')
        session.save(dict(spec=spec, path=path, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          scope='isolated_track' if i else 'master_output', guid=guid or 'master',
                          lufs=loudness(samples, send.rate), media={}, note='Synthetic', cached=True))
    report, _ = mix_diagnosis.diagnose(send, session=session, cache_only=True)
    planner = Planner(session, report, [send.mapping()])
    proposal = planner.plan(send, planner.run_id, 'Clarify drum attacks', .75, scripted)
    return planner, proposal.proposal_id


def reviewer(folder, question, cancel, *, choices=('tie',)):
    import console_codex as adapter
    saved = adapter.STAGED, adapter.BLIND
    try:
        adapter.STAGED, adapter.BLIND = folder, True
        for i in range(len(choices)):
            audio = adapter.excerpt({'source_index': i})['content'][1]
            if audio['type'] != 'audio':
                raise ValueError('Missing staged pair.')
    finally:
        adapter.STAGED, adapter.BLIND = saved
    observations = [dict(position=pos, start_s=0, end_s=.2, detail='Simulated attack.')
                    for pos in ('first', 'second')]
    schema = json.loads((folder/'answer-schema.json').read_text())
    version, = schema['properties']['schema_version']['enum']
    fields = schema['properties']['results']['items']['properties']
    results = []
    for i, choice in enumerate(choices):
        row = dict(source_index=i, observations=observations, uncertainty='low')
        if version == 1:
            row.update(choice=choice)
        elif 'evaluation' in fields:
            row.update(evaluation='Simulated mix impact.')
        else:
            row.update(choice=choice, outcome='no_difference' if choice == 'tie' else 'preferred',
                       reason='Simulated producer preference.')
        results.append(row)
    return json.dumps(dict(schema_version=version, results=results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['/mixtry'])
    parser.parse_args()
    send, slots, cancel = Simulation(), {}, threading.Event()
    with tempfile.TemporaryDirectory() as tmp:
        listening.ROOT = Path(tmp)/'audio'
        result = mixtry(*setup(Path(tmp), send), slots, send, cancel, reviewer)
        token = slots['audition']['token']
        listening.handle('/keep '+token, slots, print, cancel, send)
        kept = send.knob['formatted_value']
        undo = send.undo()
        print(json.dumps(dict(simulation=True, preview=result, manual_keep=kept,
                              undo=undo, final=send.knob['formatted_value']), indent=2))


if __name__ == '__main__':
    main()
