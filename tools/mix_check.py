"""Generated /mixcheck demonstration. The listener is scripted and has no order key."""
import argparse
import json
from pathlib import Path
import tempfile
import threading

import console_listening as listening
from production_trial import mixcheck
from tools.mix_try import Simulation, reviewer, setup


ROWS = [dict(start=start, seconds=2) for start in (12, 24, 36)]


class Sections(Simulation):
    def samples(self, start, change):
        import numpy as np
        delay, level = {12: (0, 1), 24: (.08, .6), 36: (.18, 1.4)}[start]
        bass = np.roll(self.bass, round(delay*self.rate), axis=0)
        return self.drums + bass*level*(10**(-.5/20) if change else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['/mixcheck'])
    parser.parse_args()
    send = Sections()

    def listen(folder, question, cancel):
        return reviewer(folder, question, cancel, choices=('tie',)*3)

    with tempfile.TemporaryDirectory() as tmp:
        listening.ROOT = Path(tmp)/'audio'
        result = mixcheck(*setup(Path(tmp), send), ROWS, {}, send, threading.Event(), listen)
        print(json.dumps(dict(simulation=True, report=result, edits=len(send.history)), indent=2))


if __name__ == '__main__':
    main()
