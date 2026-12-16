"""Local benchmark. Run as python -m tools.evaluate_listening. No model call by default."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import secrets
import shutil
import sys
import threading

import console_codex as adapter
import console_listening as listening
from production_review import ReviewError
from production_evidence import Receipt, load_verified, record_pair
from tools.listening_scores import score

ROOT = Path(__file__).resolve().parents[1]
PREFER = 'Which passage would you keep for tonal balance and clarity? Choose tie if neither is better.'
CONDITIONS = {
    'identical': PREFER,
    'gain': PREFER,
    'preference': PREFER,
    'bass': 'Which passage has less bass relative to the midrange?',
    'subtle': 'Which passage has less treble relative to the midrange?',
    'narrow': 'Which passage has a narrower stereo image?',
    'clip': 'Which passage sounds more clipped or distorted?',
    'transient': 'Which passage has a brief missing attack? Start its observation at the dropout.',
    'reorder': 'Which passage has a brighter first half relative to its second half?',
}


def schedule(conditions, seed):
    pairs = [(name, pos) for name in conditions for pos in (0, 1)]
    random.Random(seed).shuffle(pairs)
    return pairs


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _version():
    files = [Path(__file__), ROOT/'production_review.py', ROOT/'console_codex.py',
             ROOT/'console_listening.py', ROOT/'production_evidence.py', ROOT/'tools/listening_test.py']
    return digest(b''.join(p.read_bytes() for p in files))


def _write(path, data):
    with path.open('x', encoding='utf8') as f:
        json.dump(data, f, allow_nan=False, indent=2)


def _read(path):
    return json.loads(path.read_text(encoding='utf8'))


def signal(rate=32000):
    """Deterministic diagnostic tones, stereo noise and gated pulses."""
    import numpy as np
    t = np.arange(4*rate)/rate
    noise = np.random.default_rng(73).normal(size=(len(t), 2))
    tones = .21*np.sin(2*np.pi*90*t) + .10*np.sin(2*np.pi*550*t)
    tones += np.where(t < 2, .01, .10)*np.sin(2*np.pi*4900*t)
    pulse = (.03 + .09*np.exp(-35*(t % .5)))
    return tones[:,None] + noise*pulse[:,None]


def _variants(x, rate):
    import numpy as np
    from scipy.signal import butter, sosfiltfilt
    def band(hz, kind):
        return sosfiltfilt(butter(3, hz, kind, fs=rate, output='sos'), x, axis=0)
    low = band(220, 'lowpass')
    high = band(3500, 'highpass')
    # Target the strongest short attack away from the edges.
    hop = rate//100
    rms = np.sqrt((x.reshape(-1, hop, 2)**2).mean(axis=(1, 2)))
    peak = int(np.argmax(np.diff(rms)[24:-25])) + 25
    dropout = x.copy()
    dropout[peak*hop:(peak+12)*hop] = 0
    limit = np.quantile(abs(x), .80)
    if limit < 1e-5:
        raise ValueError('Not enough active signal')
    return dict(identical=x, gain=x*.5, preference=x-.32*low, bass=x-.85*low,
                subtle=x-.16*high, narrow=.15*x+.85*x.mean(axis=1, keepdims=True),
                clip=np.clip(x, -limit, limit), transient=dropout,
                reorder=np.roll(x, len(x)//2, axis=0)), peak/100


def _clip(x, rate, start, kind):
    import soundfile as sf
    path = listening.new_folder()/'original.wav'
    sf.write(path, x, rate, subtype='PCM_24')
    return dict(path=path, kind=kind, sha256=digest(path.read_bytes()), guid=None,
                spec=dict(start_seconds=start, duration_seconds=4), scope='master_output', note=None)


def _receipt(folder, row):
    return Receipt(folder/'runs'/row['run']/'pair.json', row['manifest_hash'])


def _verified(folder, row):
    receipt = _receipt(folder, row)
    replay = load_verified(receipt)
    if replay.blind()['sha256'] != row['audio_hash']:
        raise ValueError('Presentation changed')
    return receipt, replay


def prepare(folder, *, seed=None, source=None, song='generated', start=0,
            split='development', conditions=None):
    """One song window per private folder. No bridge or model calls."""
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    rate = 32000
    seed = secrets.randbits(64) if seed is None else seed
    if split not in ('development', 'holdout') or not song.strip():
        raise ValueError('Expected a song and evaluation split')
    if source is not None and song == 'generated':
        raise ValueError('Use the same private song ID for every window of one song')
    if source is None:
        if split != 'development' or start:
            raise ValueError('Generated controls are development only')
        x = signal(rate)
    else:
        with sf.SoundFile(source) as f:
            if f.channels != 2 or f.samplerate < 32000 or start < 0:
                raise ValueError('Expected a stereo source at 32 kHz or higher')
            f.seek(round(start*f.samplerate))
            x = f.read(4*f.samplerate)
            if len(x) != 4*f.samplerate:
                raise ValueError('Need four full seconds')
            if f.samplerate != rate:
                x = resample_poly(x, rate, f.samplerate, axis=0)
    if not np.isfinite(x).all() or abs(x).max() < 1e-5:
        raise ValueError('Silent or invalid input')
    x = .65*x/abs(x).max()
    variants, onset = _variants(x, rate)
    selected = list(CONDITIONS if conditions is None else conditions)
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= CONDITIONS.keys():
        raise ValueError('Unknown or repeated condition')
    if 'narrow' in selected and (x[:,0]-x[:,1]).std() < 1e-5:
        raise ValueError('Need stereo content for narrowing')
    spectrum = (abs(np.fft.rfft(x, axis=0))**2).sum(axis=1)
    hz = np.fft.rfftfreq(len(x), 1/rate)
    for names, mask in [({'bass', 'preference'}, hz < 200), ({'subtle'}, hz > 4000)]:
        if names.intersection(selected) and spectrum[mask].sum() < spectrum.sum()*.001:
            raise ValueError('Insufficient band energy for the requested comparison')
    # The reordered passage with the higher spectral centroid at the start is the target.
    centroids = []
    for half in np.split(x, 2):
        power = (abs(np.fft.rfft(half, axis=0))**2).sum(axis=1)
        centroids.append(float(np.average(np.fft.rfftfreq(len(half), 1/rate), weights=power)))
    if 'reorder' in selected and abs(centroids[0]-centroids[1]) < 10:
        raise ValueError('Ambiguous order control. Choose a more contrasting passage.')
    folder.mkdir(parents=True, exist_ok=False)
    kind = 'synthetic' if source is None else 'external'
    base = _clip(x, rate, start, kind)
    silent = _clip(np.zeros_like(x), rate, start, 'synthetic')
    try:
        listening.read(silent)
    except ValueError as exc:
        if 'No usable signal' not in str(exc):
            raise
    else:
        raise ValueError('Silent control accepted')
    rows = []
    for i, (name, position) in enumerate(schedule(selected, seed)):
        changed = _clip(variants[name], rate, start, 'synthetic')
        ordered = [changed, base] if position == 0 else [base, changed]
        pair = listening.match_samples(*(listening.read(c)[0] for c in ordered), rate)
        staged = listening.stage(ordered[0], pair, blind=True)
        receipt = record_pair(folder/'runs', ordered, pair, staged)
        replay = load_verified(receipt)
        if name == 'reorder' and centroids[0] > centroids[1]:
            position = 1-position
        rows.append(dict(id=f'{i+1:03}', song=song, source=base['sha256'], split=split, start=start,
                         synthetic=source is None, condition=name, position=position,
                         onset=onset if name == 'transient' else None,
                         run=receipt.path.parent.name, manifest_hash=receipt.sha256,
                         audio_hash=replay.blind()['sha256'],
                         matched_lufs=replay.manifest['presentation']['matched_lufs']))
    plan = dict(seed=seed, model=adapter.MODEL, version=_version(), silence='rejected',
                seconds=8.5, start=start, trials=rows)
    _write(folder/'private.json', plan)
    return plan


def _question(name):
    return CONDITIONS[name] + ' Listen to both halves. Choose tie if indistinguishable.'


def _trials(folder):
    plan = _read(folder/'private.json')
    if plan['model'] != adapter.MODEL or plan['version'] != _version():
        raise ValueError('Benchmark implementation or model changed. Prepare a new run.')
    return plan['trials']


def review(folder, ids, *, live=False, turns=0):
    """Explicitly selected trials only. Reserve each attempt before dispatch."""
    rows = _trials(folder)
    selected = [r for r in rows if r['id'] in ids]
    if not ids or len(selected) != len(ids) or turns != (len(ids) if live else 0):
        raise ValueError('Trial IDs and live budget must agree exactly')
    mode = 'live' if live else 'simulation'
    target = folder/mode
    target.mkdir(exist_ok=True)
    jobs = []
    for row in selected:
        path = target/(row['id']+'.json')
        if path.exists():
            raise ValueError('Trial already attempted')
        receipt, _ = _verified(folder, row)
        jobs.append((row, receipt, path))
    exe = shutil.which('codex') if live else None
    if live and not exe:
        raise ValueError('Codex CLI unavailable')
    print(json.dumps(dict(turns=turns, clips=[(r['id'],r['song'],r['audio_hash']) for r in selected])),
          flush=True)
    for row, receipt, path in jobs:
        reserved = dict(status='incomplete', mode=mode, audio_hash=row['audio_hash'])
        _write(path, reserved)
        try:
            if live:
                verdict = adapter.review_archived(receipt, threading.Event(), exe=exe,
                    python=sys.executable, question=_question(row['condition']))
                answer = verdict.results[0]
            else:
                # Scripted position bias, deliberately independent of the answer key.
                answer = dict(choice='first', uncertainty='high', observations=[])
            result = dict(reserved, status='ok', answer=answer)
        except (OSError, ValueError, RuntimeError) as exc:
            result = dict(reserved, status='failed', error=type(exc).__name__,
                          reason=str(exc) if isinstance(exc, ReviewError) else 'Review execution failed')
        tmp = path.with_suffix('.tmp')
        _write(tmp, result)
        tmp.replace(path)
        if result['status'] != 'ok':
            raise RuntimeError(result['reason'])


def export_human(folder):
    """Copy only anonymous clips and questions. Collect judgments before revealing the key."""
    out = folder/'human'
    out.mkdir()
    ratings = {}
    for row in _trials(folder):
        _, replay = _verified(folder, row)
        shutil.copyfile(replay.staged, out/(row['id']+'.wav'))
        ratings[row['id']] = dict(question=_question(row['condition']), choice=None,
                                  audio_hash=row['audio_hash'])
    _write(out/'ratings.json', ratings)


def _choice(value):
    return {'first': 0, 'second': 1, 'tie': 'tie', None: None}[value]


def report(folders, *, live=False):
    mode = 'live' if live else 'simulation'
    rows = []
    versions = set()
    for folder in folders:
        plan = _read(folder/'private.json')
        versions.add((plan['model'], plan['version']))
        ratings = folder/'human'/'ratings.json'
        human = _read(ratings) if ratings.exists() else {}
        for row in plan['trials']:
            _verified(folder, row)
            path = folder/mode/(row['id']+'.json')
            data = _read(path) if path.exists() else None
            rating = human.get(row['id'])
            if rating and rating['audio_hash'] != row['audio_hash']:
                raise ValueError('Human rating refers to different audio')
            if data and (data['audio_hash'] != row['audio_hash'] or data['mode'] != mode):
                raise ValueError('Result belongs to different audio or mode')
            status = data['status'] if data else 'missing'
            result = data['answer'] if status == 'ok' else {}
            choice = _choice(result.get('choice'))
            error = None
            if row['onset'] is not None and result.get('observations'):
                position = ('first', 'second')[row['position']]
                mark = next(o for o in result['observations'] if o['position'] == position)
                error = round(abs(mark['start_s']-row['onset']), 5)
            rows.append(dict(row, choice=choice, status=status, timing_error=error,
                             uncertainty=result.get('uncertainty'),
                             human=_choice(rating.get('choice')) if rating else None))
    if len(versions) != 1:
        raise ValueError('Report each model and benchmark version separately')
    model, version = versions.pop()
    summary = score(rows, live=live)
    summary.update(model=model, version=version, current=(model == adapter.MODEL and version == _version()))
    if not summary['current']:
        for gate in summary['gates'].values():
            gate['thresholds_met'] = False
            gate['checks']['current_version'] = False
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    prep = sub.add_parser('prepare')
    prep.add_argument('folder', type=Path)
    prep.add_argument('--seed', type=int)
    prep.add_argument('--conditions', nargs='+', choices=CONDITIONS)
    prep.add_argument('--source', type=Path)
    prep.add_argument('--song', default='generated')
    prep.add_argument('--start', type=float, default=0)
    prep.add_argument('--split', choices=['development','holdout'], default='development')
    run = sub.add_parser('review')
    run.add_argument('folder', type=Path)
    run.add_argument('--ids', nargs='+', required=True)
    run.add_argument('--live', action='store_true')
    run.add_argument('--turns', type=int, default=0)
    sub.add_parser('human').add_argument('folder', type=Path)
    scoring = sub.add_parser('score')
    scoring.add_argument('folders', nargs='+', type=Path)
    scoring.add_argument('--live', action='store_true')
    args = vars(parser.parse_args())
    action = args.pop('action')
    if action == 'prepare':
        plan = prepare(**args)
        print(f"Prepared {len(plan['trials'])} private trials. No model calls.")
    elif action == 'review':
        review(**args)
    elif action == 'human':
        export_human(**args)
    else:
        print(json.dumps(report(**args), indent=2))


if __name__ == '__main__':
    main()
