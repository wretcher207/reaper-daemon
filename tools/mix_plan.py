"""Offline /mixplan demonstration. Simulated plugin and scripted nomination only."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import tempfile

import production_focus
from production_mix import Gain, Planner
from tools.focus_mix import Snapshot, fixture


class Controls(Snapshot):
    def __init__(self):
        super().__init__()
        self.track = dict(guid='synthetic-2', name='Bass', index=2)
        self.fx = dict(guid='test-eq', name='Generated EQ', index=0, scope='track',
                       enabled=True, offline=False)
        self.knob = dict(index=3, name='Band 1 Gain', normalized_value=.5, formatted_value='0.0 dB')
        self.route = dict(track=self.track, automation_mode='trim/read', master_send=True)
        for t in self.tracks:
            t.update(solo=0, muted=False, fx=[])
        self.tracks[1].update(fx=[self.fx], routing=self.route)
        self.automated = False
        self.matches = 1

    def mapping(self):
        return Gain(self.track['guid'], self.track['name'], self.fx['guid'], self.fx['name'],
                    self.fx['index'], self.knob['index'], self.knob['name'])

    def __call__(self, command, payload):
        if command in ('get_context', 'get_mix_snapshot'):
            return super().__call__(command, payload)
        self.calls.append(command)
        if command == 'get_track_routing':
            data = self.route
        elif command == 'get_fx_parameters':
            labels = [f'{(v-.5)*40:.1f} dB' for v in payload['format_values']]
            data = dict(track=self.track, fx=self.fx, paging=dict(matched_count=self.matches),
                        parameters=[dict(self.knob, labels=labels)])
        elif command == 'get_fx_param_automation':
            data = dict(track=self.track, fx=self.fx, parameter=self.knob,
                        automation_mode=self.route['automation_mode'], envelope=dict(exists=self.automated))
        else:
            raise AssertionError(command)
        return dict(ok=True, data=data)


def scripted(request):
    choice = json.loads(request)['candidates'][0]
    return json.dumps(dict(schema_version=1, candidate_id=choice['candidate_id'],
                           evidence_ids=[choice['evidence_id']],
                           reason='A small cut may make the drum attacks easier to hear.'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['/mixplan'])
    parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        send = Controls()
        _, session = fixture(Path(tmp)/'clips', send=send)
        path, _ = production_focus.investigate(send, session, Path(tmp)/'report')
        planner = Planner(session, json.loads(path.read_bytes()), [send.mapping()])
        result = planner.plan(send, planner.run_id, 'Clarify drum attacks', .75, scripted)
        print(json.dumps(dict(simulation=True, proposal=asdict(result), reads=sorted(set(send.calls))),
                         indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
