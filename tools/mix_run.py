"""Generated P14 exercise. No live bridge, private recordings or external model."""
import argparse
import json
from pathlib import Path
import tempfile
import threading
from uuid import uuid4

import console_listening as listening
from production_run import Run
from tools.mix_check import ROWS, Sections, reviewer, setup


class Studio(Sections):
    simulated = True
    supported_windows = ROWS
    preview_values = (.4875, .5125)
    interrupt = None
    regression = False
    receipt = None

    def samples(self, start, change):
        if self.history and self.regression:
            return super().samples(start, False)
        if change and self.preview == .5125:
            original = super().samples(start, False)
            return self.drums + (original-self.drums)*10**(.5/20)
        return super().samples(start, change or bool(self.history))

    def __call__(self, cmd, payload, **kwargs):
        if cmd == 'audition_change':
            self.preview = payload['proposed_value']
            if self.interrupt == 'before_write':
                raise TimeoutError
            if self.interrupt in ('during_preview', 'after_readback'):
                self.calls.append(cmd)
                self.knob.update(normalized_value=self.preview, formatted_value='-0.5 dB')
                self.revision += 1
                if self.interrupt == 'after_readback':
                    self.observed = self('get_fx_param_automation', {})['data']['parameter'].copy()
                raise TimeoutError
        if cmd == 'keep_audition' and payload['proposed_value'] != .4875:
            raise ValueError('Only the initial cut has a simulated rollback.')
        reply = super().__call__(cmd, payload, **kwargs)
        if cmd == 'audition_change' and self.interrupt == 'before_ack':
            raise TimeoutError
        if cmd == 'keep_audition':
            self.receipt = uuid4().hex
            self.history[-1] = (self.receipt, self.history[-1][1])
            if self.interrupt == 'after_keep':
                raise TimeoutError
            reply['data']['receipt'] = self.receipt
        return reply

    def rollback(self, receipt, stamp):
        if (not self.history or not receipt or self.history[-1][0] != receipt
                or self.receipt != receipt or stamp != ('offline', 'generated', self.revision)
                or self.knob['normalized_value'] != .4875):
            raise ValueError('Cannot identify this exact change.')
        _, self.knob = self.history.pop()
        self.receipt = None
        self.revision += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['/mixrun'])
    parser.add_argument('--demo', action='store_true', help='Run the generated tie case after the dry plan')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        listening.ROOT = folder/'audio'
        host = Studio()
        run = Run(*setup(folder, host), ROWS, host, folder/'journal')
        dry = run.plan()
        print(json.dumps(dry, indent=2))
        if args.demo:
            report = run.start(dry, threading.Event(),
                               lambda *a: reviewer(*a, choices=('tie',)*len(ROWS)))
            print(json.dumps(dict(state=report['state'], counts=report['counts'], edits=len(host.history))))


if __name__ == '__main__':
    main()
