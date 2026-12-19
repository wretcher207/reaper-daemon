"""Deterministic stereo QC controls with independent expected sample locations."""
from pathlib import Path
import shutil
import tempfile

import production_qc as qc

RATE = 32000
HALF = RATE//2


def tone(seconds=2):
    import numpy as np
    t = np.arange(RATE*seconds)/RATE
    x = .12*np.sin(2*np.pi*220*t)
    return np.column_stack((x, x))


def fixtures():
    import numpy as np
    x = tone()
    yield 'clean', x, {}
    x = tone()
    x[HALF-2:HALF+3, 0] = 1
    yield 'rail', x, {'clipping': [HALF-2], 'jump': [HALF-2, HALF+3]}
    x = tone()
    x[HALF, 0] = .95
    yield 'discontinuity', x, {'jump': [HALF]}
    x = tone()
    x[HALF-200:HALF+RATE] = 0
    yield 'dropout', x, {'silence': [HALF-200]}
    x = tone()
    x[-1] = .2
    yield 'abrupt_end', x, {'cut_tail': [len(x)-1]}
    x = tone()
    x[:, 1] *= -1
    yield 'antiphase', x, {'mono_loss': [0]}
    x = tone()
    x[HALF:RATE] *= .1
    yield 'level', x, {'level_change': [HALF, RATE]}
    x = tone()
    x[HALF+200:HALF+264, :] = .5
    yield 'crest', x, {'dynamic_change': [HALF, RATE]}
    x = tone()
    x[HALF-1:HALF+2, 0] = np.nan
    yield 'invalid', x, {'nonfinite': [HALF-1]}
    yield 'empty_signal', np.zeros_like(x), {'no_signal': [0], 'silence': [0]}
    yield 'bad_header', None, {'decode': [0]}
    # Negative controls. Events are deliberate, so flags count as false alarms.
    x = tone()
    x[HALF:RATE+1] = 0
    yield 'planned_rest', x, {}
    x = tone()
    x[HALF:HALF+2] = .98
    yield 'hard_hit', x, {}
    x = tone()
    x[HALF:RATE] *= .15
    yield 'breakdown', x, {}
    x = tone()
    x[HALF-5:HALF+5, 0] = 1
    yield 'distortion', x, {}


def benchmark(root):
    import soundfile as sf
    totals, cases = {}, {}
    def record(name, field):
        row = totals.setdefault(name, dict(hits=0, misses=0, false_alarms=0,
                    tolerance_samples=HALF if name in ('mono_loss', 'level_change', 'dynamic_change') else 1))
        row[field] += 1
    for name, x, expected in fixtures():
        path = root/(name+'.wav')
        if x is None:
            path.write_bytes(b'invalid stereo file')
        else:
            sf.write(path, x, RATE, subtype='FLOAT')
        report = qc.scan(path, measure_loudness=False)
        cases[name] = report['counts']
        for row in report['findings']:
            kind = row['detector']
            targets = expected.get(kind, [])
            tolerance = HALF if kind in ('mono_loss','level_change','dynamic_change') else 1
            nearest = min(targets, key=lambda t: abs(t-row['sample']), default=None)
            if nearest is not None and abs(nearest-row['sample']) <= tolerance:
                targets.remove(nearest)
                record(kind, 'hits')
            else:
                record(kind, 'false_alarms')
        for kind, targets in expected.items():
            for _ in targets:
                record(kind, 'misses')
    if shutil.which('ffmpeg'):
        path = root/'delivery.wav'
        sf.write(path, tone(), RATE, subtype='FLOAT')
        report = qc.scan(path, qc.Targets(peak_dbfs=-24, lufs=-10))
        for kind in ('peak_limit', 'loudness'):
            record(kind, 'hits' if report['counts'].get(kind) == 1 else 'misses')
            totals[kind]['tolerance_samples'] = None
    return totals, cases


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        totals, cases = benchmark(Path(tmp))
        for name, row in sorted(totals.items()):
            print(name, row)
        print(cases)
