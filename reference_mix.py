"""Local reference selection and level-matched review for the Codex panel."""
import hashlib
import json
import math
import shutil
from pathlib import Path

import console_listening as listening
import mix_diagnosis as mix
import song_scout


def parse(arg, mapped):
    fields = [s.strip() for s in arg.split('|', 2)]
    if not fields[0]:
        raise ValueError('Supply an audio file, optionally followed by | auto | question.')
    path = Path(fields[0].strip('"')).expanduser()
    if not path.is_file():
        raise ValueError('Reference file not found.')
    start = None
    if len(fields) > 1 and fields[1].lower() not in ('', 'auto'):
        if mapped:
            raise ValueError('Use /reference for an exact reference start in seconds.')
        start = float(fields[1])
        if not math.isfinite(start) or start < 0:
            raise ValueError('Choose a nonnegative reference start in seconds.')
    return path, start, fields[2] if len(fields) == 3 else ''


def envelope(samples, rate):
    """20 ms stereo power frames, independent of channel phase."""
    import numpy as np
    n = rate // 50
    frames = samples[:len(samples)//n*n].reshape(-1, n, 2)
    if not np.isfinite(samples).all():
        raise ValueError('Invalid audio samples.')
    return np.mean(frames.astype(float)**2, axis=(1, 2))


def profile(power):
    """Describe activity in a 50 Hz power envelope without comparing EQ or level."""
    import numpy as np
    from scipy.signal import find_peaks
    if len(power) < 49 or not np.isfinite(power).all() or power.max() < 1e-12:
        raise ValueError('Insufficient active audio for a rhythm comparison.')
    level = 10*np.log10(np.maximum(power, 1e-12))
    relative = level - np.percentile(level, 95)
    attacks = np.clip(np.diff(np.maximum(-30, relative)), 0, 12)
    centered = attacks - attacks.mean()
    corr = np.correlate(centered, centered, mode='full')[len(centered)-1:]
    corr /= max(corr[0], 1e-8)
    # A local accent is an energy peak, not a drum transcription.
    peaks, _ = find_peaks(relative, prominence=4, distance=3, height=-10)
    seconds = len(power)/50
    return dict(seconds=seconds, accents=len(peaks)/seconds,
                bursts=float(np.sum(np.diff(peaks) <= 6))/seconds,
                spread=float(np.percentile(relative, 90)-np.percentile(relative, 10)),
                rests=float(np.mean(relative < -18)),
                pulse=np.array([np.max(corr[i:i+4]) for i in range(3, 36, 4)]))


def confidence(a, b):
    """Heuristic 0 to 100. The weights and cutoffs are listening aids."""
    # Ratio for accent density, absolute rates for bursts (both may be zero).
    rates = [x['accents'] + .25 for x in (a, b)]
    pulse_error = math.dist(a['pulse'], b['pulse']) / math.sqrt(len(a['pulse']))
    space_error = abs(a['spread']-b['spread'])/6 + abs(a['rests']-b['rests'])*4
    factors = {
        'accent density': min(rates)/max(rates),
        'rapid bursts': math.exp(-abs(a['bursts']-b['bursts'])/1.5),
        'gaps and sustain': math.exp(-space_error),
        'pulse repetition': math.exp(-pulse_error/.20),
    }
    raw = 100*sum(w*f for w,f in zip((.30,.25,.20,.25), factors.values()))
    score = round(raw)
    reason = min(factors, key=factors.get)
    if min(a['seconds'], b['seconds']) < 3:
        score, reason = min(score, 54), 'less than three seconds'
    elif min(a['accents'], b['accents']) < .5:
        score, reason = min(score, 54), 'too few distinct accents'
    tier = 'strong' if score >= 80 else 'usable' if score >= 55 else 'weak'
    return dict(score=score, raw_fit=round(raw, 3), tier=tier,
                limitation=reason if score < 95 else None,
                components={k:round(100*v) for k,v in factors.items()})


def spectrum(samples, rate):
    """100 ms frames aligned to five envelope hops. Combine stereo after FFT."""
    import numpy as np
    n = 5*(rate//50)
    frames = samples[:len(samples)//n*n].reshape(-1, n, 2)
    bins = np.fft.rfftfreq(n, 1/rate)
    energy = (abs(np.fft.rfft(frames*np.hanning(n)[None,:,None], axis=1))**2).sum(axis=2)
    edges = np.searchsorted(bins, [30, 120, 300, 800, 2000, 5000, 12000])
    bands = np.column_stack([energy[:,a:b].sum(axis=1) for a,b in zip(edges,edges[1:])])
    # Pool pitches across octaves. Ignore sub-bass and cymbal wash.
    lo, hi = np.searchsorted(bins, [160, 1600])
    notes = np.rint(12*np.log2(bins[lo:hi]/440)).astype(int) % 12
    chroma = np.sqrt(energy[:,lo:hi] @ np.eye(12)[notes])
    return np.column_stack((chroma, bands))


def musical_profile(frames):
    import numpy as np
    chroma, bands = frames[:,:12], frames[:,12:]
    total = bands.sum(axis=1)
    active = total > max(total.max()*.001, 1e-20)
    pitch = chroma - chroma.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(pitch, axis=1)
    pitched_energy = (chroma**2).sum(axis=1)
    voiced = active & (pitched_energy > .01*total) & (norm**2 > .08*pitched_energy)
    pitch = pitch / np.maximum(norm[:,None], 1e-15)
    pitch[~voiced] = 0
    # A single key shift must explain the whole sequence.
    sequence = np.fft.rfft(pitch, axis=1)
    color = np.sqrt((bands / np.maximum(total[:,None], 1e-20)*active[:,None]).sum(axis=0)
                    / max(1, active.sum()))
    # Style cues: bass and treble attack rates, sustained energy and texture.
    low, high = bands[:,:2].sum(axis=1), bands[:,4:].sum(axis=1)
    def attacks(level):
        return np.mean((level[1:] > 3*level[:-1]) & (level[1:] > level.max()*.01))
    style = np.array([attacks(low), attacks(high), np.mean(total > .25*total.max()),
                      np.mean(voiced)])
    return sequence, voiced.sum(), color, style


def similarity(rhythm, a, b):
    """Combine passage cues while preserving weak rhythm exclusions."""
    import numpy as np
    x, nx, cx, sx = a
    y, ny, cy, sy = b
    n = min(len(x), len(y))
    melody = None
    if min(nx, ny) >= max(5, .2*n):
        agreement = np.fft.irfft((x[:n]*y[:n].conj()).sum(axis=0)).max()
        melody = round(100*float(np.clip(agreement/max(nx, ny), 0, 1)))
    components = {
        'rhythm': rhythm['score'],
        'melody': melody,
        'instrumentation': round(100*math.exp(-2*math.dist(cx, cy))),
        'genre_compatibility': round(100*math.exp(-1.5*math.dist(sx, sy))),
    }
    weights = dict(rhythm=45, melody=20, instrumentation=20, genre_compatibility=15)
    available = [k for k,v in components.items() if v is not None]
    raw = sum(weights[k]*components[k] for k in available)/sum(weights[k] for k in available)
    score = round(raw)
    reason = min(available, key=components.get)
    if rhythm['tier'] == 'weak':
        score = min(score, 54)
        reason = 'rhythm (' + rhythm['limitation'] + ')'
    elif melody is None:
        score = min(score, 79)
        reason = 'too little clear pitch'
    elif reason == 'rhythm':
        reason = rhythm['limitation'] or reason
    return dict(score=score, raw_fit=raw, components=components,
                rhythm_details=rhythm['components'],
                tier='strong' if score >= 80 else 'usable' if score >= 55 else 'weak',
                limitation=reason.replace('_', ' ') if score < 95 else None)


def check_cancel(cancel):
    if cancel.is_set():
        raise ValueError('Reference review cancelled.')


def scan(source, cancel):
    import numpy as np
    if source.frames > source.samplerate*1800:
        raise ValueError('For references over 30 minutes use /reference with a timestamp.')
    chunks, spectra = [], []
    size = (source.samplerate // 50)*100
    for block in source.blocks(blocksize=size, dtype='float32'):
        check_cancel(cancel)
        chunks.append(envelope(block, source.samplerate))
        spectra.append(spectrum(block, source.samplerate))
    power = np.concatenate(chunks)
    if power.max() < 1e-10:
        raise ValueError('Silent reference.')
    return power, np.vstack(spectra)


def passages(power, target, cancel):
    import numpy as np
    wanted = profile(target)
    length = len(target)
    last = len(power)-length
    if last < 0:
        raise ValueError('Reference is too short.')
    floor = max(1e-10, np.percentile(power, 95)*.001)
    for pos in sorted(set(range(0, last+1, 25)) | {last}):
        check_cancel(cancel)
        part = power[pos:pos+length]
        if np.mean(part) <= floor:
            continue
        candidate = profile(part)
        yield pos, candidate, confidence(wanted, candidate)


def choose(power, target, used, cancel, musical=None):
    length = len(target)
    candidates = []
    for pos, _, fit in passages(power, target, cancel):
        if musical:
            wanted_music, reference_frames = musical
            fit = similarity(fit, wanted_music, musical_profile(reference_frames(pos)))
        score = fit['score']
        overlap = any(pos < end and pos+length > start for start,end in used)
        # Prefer distinct windows within a tier, but never trade a good
        # match for a weak one solely to avoid overlapping excerpts.
        candidates.append((score < 55, score < 80, overlap, -score, -fit['raw_fit'], pos))
    if not candidates:
        raise ValueError('No active reference passage found.')
    _, _, overlap, _, _, pos = min(candidates)
    used.append((pos, pos+length))
    return pos, overlap


def extract(source, start, frames, rate):
    import numpy as np
    from scipy.signal import resample_poly
    sr = source.samplerate
    first = round(start*sr)
    count = math.ceil(frames*sr/rate)
    if first + count > source.frames:
        raise ValueError('The reference ends before this passage finishes.')
    source.seek(first)
    data = source.read(count, always_2d=True)
    if not np.isfinite(data).all() or np.max(np.abs(data)) < 1e-6:
        raise ValueError('Silent or invalid reference passage.')
    if sr != rate:
        divisor = math.gcd(sr, rate)
        data = resample_poly(data, rate//divisor, sr//divisor, axis=0)
    return data[:frames]


def stats(path, level):
    clip = dict(path=path, spec=dict(name=path.stem), guid=None, scope='master_output',
                note=None, cached=False, media={}, lufs=level,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    raw, _ = mix.analyze(clip)
    return {k:raw[k] for k in ('lufs_i','crest_db','active_frame_spread_db',
                               'side_minus_mid_db','mono_loss_db','band_rms_dbfs')}


def compare(source, power, start, clips, question, say, cancel, *, archived=False):
    rows, used, pairs = [], [], []
    for index, clip in enumerate(clips):
        check_cancel(cancel)
        x, rate = listening.read(clip)
        if clip['scope'] != 'master_output' or not 1 <= len(x)/rate <= 8.001:
            raise ValueError('Expected a short master passage.')
        wanted_music = musical_profile(spectrum(x, rate))
        offset, overlap = start, False
        if offset is None:
            target = envelope(x, rate)
            sr = source.samplerate
            needed = math.ceil(len(x)*sr/rate)
            hop = sr//50
            # Truncate eligible starts so a partial final frame cannot overrun.
            limit = (source.frames-needed)//hop
            if limit < 0:
                raise ValueError('Reference is too short.')
            levels, spectra = power
            def reference_frames(pos):
                if pos % 5:
                    return spectrum(extract(source, pos*hop/sr, len(x), rate), rate)
                return spectra[pos//5:pos//5+needed//(5*hop)]
            pos, overlap = choose(levels[:limit+len(target)], target, used, cancel,
                                  (wanted_music, reference_frames))
            offset = pos*hop/sr
        y = extract(source, offset, len(x), rate)
        rhythm = confidence(profile(envelope(x, rate)), profile(envelope(y, rate)))
        fit = similarity(rhythm, wanted_music, musical_profile(spectrum(y, rate)))
        fit.pop('raw_fit')  # Only used to break ranking ties between capped scores.
        pair = listening.match_samples(x, y, rate)
        a, b = [stats(pair[0]/f'{name}.wav', level)
                for name, level in zip('AB', pair[2])]
        delta = {k:round(v-b['band_rms_dbfs'][k], 2) for k,v in a['band_rms_dbfs'].items()}
        row = dict(index=index, similarity=fit, mix_start=clip['spec']['start_seconds'],
                   reference_start=round(offset, 4), overlaps_previous=overlap,
                   original_lufs=pair[1], mix=a, reference=b, mix_minus_reference_db=delta)
        if archived:
            # Measure the original samples separately from the loudness-matched comparison.
            import numpy as np
            originals = []
            for signal, level in zip((x, y), pair[1]):
                _, bands = mix.band_frames(signal, rate)
                originals.append(dict(lufs_i=level, rms_dbfs=mix.db(np.mean(signal**2)),
                                      sample_peak_dbfs=mix.db(np.max(signal**2)),
                                      band_rms_dbfs={k: mix.db(v) for k, v in zip(mix.LABELS, bands.mean(axis=0))}))
            row['original_measurements'] = originals
        rows.append(row)
        child = listening.stage(clip, pair)
        if index:
            child.rename(folder / str(index))
        else:
            folder = child
        pairs.append((pair[0]/'AB.wav', hashlib.sha256((pair[0]/'AB.wav').read_bytes()).hexdigest()))
        detail = f" Main limitation is {fit['limitation'].replace('genre compatibility', 'style cues')}." if fit['limitation'] else ""
        if fit['tier'] == 'weak':
            detail += ' Use for contrast only. Try a different reference time.'
        scores = ', '.join(f"{k.replace('genre_compatibility', 'style cues').replace('_', ' ')} {v if v is not None else 'unclear'}"
                           for k,v in fit['components'].items())
        say(f"Pair {index+1}. Mix {row['mix_start']:.2f}s, reference {offset:.2f}s. "
            f"Similarity {fit['score']}/100 ({fit['tier']}). {scores}.{detail} "
            f"Matched within {abs(pair[2][0]-pair[2][1]):.2f} LU. "
            f"Mix relative to reference at 60 to 120 Hz {delta['60-120']:+.1f} dB, "
            f"1 to 2 kHz {delta['1000-2000']:+.1f} dB." +
            (' Reference overlaps an earlier excerpt.' if overlap else ''))
    check_cancel(cancel)
    from production_review import declare
    declare(folder, len(rows))
    eligible = [r['index'] for r in rows if r['similarity']['tier'] != 'weak']
    if not eligible:
        say('No comparable passage found. Avoid making mix changes from these pairs.')
    report = dict(archived=archived, automatic=start is None, pairs=rows,
                  comparable_indices=eligible)
    (folder/'reference.json').write_text(json.dumps(report, allow_nan=False, indent=2), encoding='utf8')
    question = ('Call listen_excerpt separately for every source_index from 0 through '
                f'{len(rows)-1}. Each pair is the project master first, then 0.5s silence, '
                'then an external reference. Report missing audio. Similarity uses rhythm, pitch patterns, tone and style cues. It is a '
                'heuristic. Do not infer exact instruments or genre from scores. Use weak pairs only to explain mismatches. '
                'Only use comparable_indices for mix advice, and reject any that sound unrelated. '
                'If none qualify, recommend a different passage and no mix change. '
                'Distinguish arrangement and performance from mix. '
                'Compare what you hear with the matched band, crest and stereo measurements. '
                'Cite passage times and distinguish recurring differences from local ones. '
                'For comparable passages suggest one reversible test or advise no change. '
                'Never translate a band difference directly to an EQ move. Verify existing '
                'plugins and controls with read tools before naming a setting. No edits. '
                'For archived recordings avoid claims about current settings. Data follows. ' +
                json.dumps(dict(question=question, report=report), allow_nan=False))
    return folder, question, pairs


def validate(source, duration, start):
    if source.channels != 2 or not 32000 <= source.samplerate <= 192000:
        raise ValueError('Choose a stereo reference at 32 to 192 kHz.')
    if (start or 0)+duration > source.frames/source.samplerate + 1e-8:
        raise ValueError('Reference passage too short.')


def handle(cmd, arg, focus, slots, say, cancel, send):
    if cmd in ('/reference','/refmap') and not arg:
        say('Use /reference "file.wav" | auto | question for the selection, or replace auto '
            'with a start in seconds. /refmap "file.wav" compares up to three song windows. '
            'Similarity uses rhythm, melody, instrumentation and genre cues. Below 55 means contrast only. 55 to 79 is usable and 80 or higher '
            'is strong. Each render pauses REAPER for up to eight seconds. /refplay 1 replays the first pair.')
        return
    if cmd == '/refplay':
        pairs = slots.get('reference_pairs', [])
        if (arg or '1') not in [str(i+1) for i in range(len(pairs))]:
            raise ValueError('Choose a pair from the last reference review, starting at 1.')
        path, digest = pairs[int(arg or '1')-1]
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('Reference pair changed.')
        return listening.play(path, cancel)
    if cmd in ('/refindex', '/refsearch', '/refmatch'):
        import reference_library
        return reference_library.handle(cmd, arg, focus, slots, say, cancel, send)
    import soundfile as sf
    if 'audition' in slots:
        raise ValueError('Keep or Revert the current audition first.')
    mapped = cmd == '/refmap'
    path, start, question = parse(arg, mapped)
    session = slots['session']
    if not shutil.which('ffmpeg'):
        raise ValueError('Install FFmpeg before comparing references.')
    import scipy.signal  # Check the resampler before requesting a render.
    original = path.stat()
    with sf.SoundFile(path) as source:
        if mapped:
            ctx, song = song_scout.begin(send, focus, session, say, cancel)
            rows = song['windows']
        else:
            ctx = listening.context(send)
            spec = listening.window(ctx, focus, False)
            session.sync(send, ctx)
            rows = [dict(start=spec['start_seconds'], seconds=spec['duration_seconds'])]
        mix.targets(ctx, [])
        validate(source, max(r['seconds'] for r in rows), start)
        say('Checking the reference locally before capturing the mix.')
        power = scan(source, cancel) if start is None else None
        if start is not None:
            extract(source, start, round(rows[0]['seconds']*source.samplerate), source.samplerate)
        clips = []
        for row in rows:
            check_cancel(cancel)
            clips.append(listening.capture(song_scout.at(send,row,ctx), None, False, None,
                                           say, cancel, session=session, continuing=True, reuse=True))
        session.sync(send, listening.context(send), continuing=True)
        folder, prompt, pairs = compare(source, power, start, clips, question, say, cancel)
        session.sync(send, listening.context(send), continuing=True)
        current = path.stat()
        if (original.st_size, original.st_mtime_ns, original.st_ino) != (
                current.st_size, current.st_mtime_ns, current.st_ino):
            raise ValueError('Reference file changed. Discarding this comparison.')
        slots['reference_pairs'] = pairs
        return folder, prompt
