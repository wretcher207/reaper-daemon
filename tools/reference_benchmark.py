"""Generated reference retrieval benchmark. No user files, bridge or listener."""
from pathlib import Path
import tempfile
import threading

import reference_library as library
import reference_mix as ref


def phrase(label, rate, *, bass=.15, decay=7, brightness=.03):
    """Four seconds. Each label defines both a pitch order and accent pattern."""
    import numpy as np
    rng = np.random.default_rng(901+label)
    pitches = rng.permutation([220, 330, 440, 550, 660, 880, 990, 1100])
    gaps = rng.permutation([3, 4, 4, 5, 5, 6, 6, 7])
    notes = []
    for hz, ticks in zip(pitches, gaps):
        t = np.arange(rate*int(ticks)//10)/rate
        signal = (.35*np.sin(2*np.pi*hz*t)+bass*np.sin(2*np.pi*80*t)
                  +brightness*np.sin(2*np.pi*6000*t))*np.exp(-decay*t)
        notes.append(signal)
    x = np.concatenate(notes)
    return np.column_stack((x, .9*x))


def benchmark(folder):
    import numpy as np
    import soundfile as sf
    cancel = threading.Event()
    database = folder/'controls.sqlite3'
    rate = 32000
    paths, catalog, expected = [], [], []
    for label in range(6):
        path = folder/f'control-{label}.wav'
        target = phrase(label, rate)
        other = phrase(label+10, rate, decay=15)
        first = label % 2 == 0
        song = np.vstack([target, other] if first else [other, target])
        sf.write(path, song, rate, subtype='PCM_24')
        expected.append((path, 0 if first else 4))
        catalog.append(sf.read(path)[0])
        paths.append(path)
    library.index(paths, cancel, database=database)
    # Same audio concatenated for the existing single-file picker.
    full = np.vstack(catalog)
    power, spectra = ref.envelope(full, rate), ref.spectrum(full, rate)
    results = []
    for label, (path, start) in enumerate(expected):
        query_rate = 44100
        x = .4*phrase(label, query_rate, brightness=.05)
        matches = library.search(x, query_rate, 'overall', cancel, database=database)['matches']
        ranks = [(Path(m['path']), m['start']) for m in matches]
        wanted = ref.envelope(x, query_rate)
        music = ref.musical_profile(ref.spectrum(x, query_rate))
        used = []
        baseline = [ref.choose(power, wanted, used, cancel,
                    (music, lambda pos: spectra[pos//5:pos//5+40]))[0]/50 for _ in range(3)]
        truth = label*8+start
        results.append(dict(label=label, library=ranks.index((path, start))+1 if (path, start) in ranks else None,
                            single=baseline.index(truth)+1 if truth in baseline else None))
    return results


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        rows = benchmark(Path(tmp))
        print(rows)
        for method in ('library', 'single'):
            print(method, sum(r[method] is not None for r in rows), 'of', len(rows), 'in top three')
