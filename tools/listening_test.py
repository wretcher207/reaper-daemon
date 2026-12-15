"""Offline blind listening trials. Requires numpy, scipy, soundfile and ffmpeg."""
import argparse
import json
from pathlib import Path
import random
import subprocess

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfiltfilt


def loudness(x, rate):
    result = subprocess.run([
        'ffmpeg', '-nostdin', '-hide_banner', '-f', 'f32le', '-ar', str(rate),
        '-ac', str(x.shape[1]), '-i', 'pipe:0', '-af', 'loudnorm=print_format=json',
        '-f', 'null', '-'], input=x.astype('<f4').tobytes(), stderr=subprocess.PIPE,
        check=True, timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    report = result.stderr.decode(errors='replace')
    value = float(json.loads(report[report.rindex('{'):report.rindex('}')+1])['input_i'])
    if not np.isfinite(value):
        raise ValueError('No usable loudness reading')
    return value


def prepare(source, folder):
    x, rate = sf.read(source, always_2d=True, frames=sf.info(source).samplerate * 4)
    if len(x) < 3 * rate or x.shape[1] != 2 or not np.isfinite(x).all():
        raise ValueError('Expected at least three seconds of valid stereo audio')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    delayed = np.zeros_like(x)
    n = int(.14 * rate)
    delayed[n:] = x[:-n]
    variants = {'dry': x, 'echo': x + .48 * delayed}
    for label, hz, kind in [('less bass', 220, 'lowpass'), ('less treble', 3500, 'highpass')]:
        band = sosfiltfilt(butter(2, hz, kind, fs=rate, output='sos'), x, axis=0)
        variants[label] = x - .65 * band
    levels = {k: loudness(v, rate) for k, v in variants.items()}
    target = min(-20, min(levels[k] - 20*np.log10(np.max(np.abs(v))) - 1
                          for k, v in variants.items()))
    clips = {k: v * 10 ** ((target-levels[k])/20) for k, v in variants.items()}
    measured = {k: loudness(v, rate) for k, v in clips.items()}
    if max(measured.values()) - min(measured.values()) > .15:
        raise ValueError('Loudness match failed')
    trials = [(a,b) for k in clips for a,b in [('dry', k), (k, 'dry')]]
    random.SystemRandom().shuffle(trials)
    for i, (a,b) in enumerate(trials, 1):
        pair = np.vstack([clips[a], np.zeros((rate//2,2)), clips[b]])
        sf.write(folder / f'{i}.wav', pair, rate, subtype='PCM_24')
    (folder/'key.json').write_text(json.dumps(dict(trials=trials, lufs=measured), indent=2))
    print(f'{len(trials)} trials, loudness spread {max(measured.values())-min(measured.values()):.2f} LU')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('folder')
    args = parser.parse_args()
    prepare(args.source, args.folder)
