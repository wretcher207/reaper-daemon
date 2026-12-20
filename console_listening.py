"""Panel-only listening commands. Models never receive a render tool."""
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile

import verifyloop
from listening_session import Session

ACTIONS = [{'label': label, 'prompt': prompt} for label, prompt in
           [('Listen', '/listen'), ('Save A', '/a'), ('Save B', '/b'), ('Compare', '/compare')]]
SONG = {'/structure', '/flag', '/without', '/map', '/scout', '/songcheck'}
REFERENCE = {'/refindex', '/refsearch', '/refmatch', '/reference', '/refmap', '/refplay'}
COMMANDS = REFERENCE | SONG | {'/panel', '/directions', '/taste', '/qc', '/arrangement', '/audition', '/keep', '/revert', '/hear', '/listen', '/a', '/b', '/compare', '/play', '/diagnose', '/diagnose_mix'}
ROOT = Path(__file__).resolve().parent / 'console' / 'listening'


def new_folder():
    ROOT.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=ROOT))


def context(send):
    reply = send('get_context', {'include_fx': False})
    if not reply.get('ok'):
        raise ValueError(f"Could not read the live project. {reply.get('error')}")
    return reply['data']


def window(ctx, focus, track):
    transport = ctx['transport']
    if any(transport.get(k) for k in ('playing', 'recording', 'paused')):
        raise ValueError('Stop playback before listening.')
    ts = ctx['time_selection']
    if not ts.get('active'):
        raise ValueError('Select at least one second on the REAPER timeline.')
    start, end = ts['start'], ts['end']
    if not (0 <= start and 1 <= end-start and math.isfinite(end)):
        raise ValueError('Select at least one second on the REAPER timeline.')
    if focus:
        bounds = focus.get('time_selection') or {}
        if (focus.get('project_name') != ctx['project_name'] or
                abs(bounds.get('start_seconds', -2)-start) > .001 or
                abs(bounds.get('end_seconds', -2)-end) > .001):
            raise ValueError('The project or selection changed. Send again.')
    target = {'guid': None, 'name': 'master'}
    if isinstance(track, str):
        matches = [t for t in ctx['tracks'] if t['guid'] == track]
        if len(matches) != 1:
            raise ValueError('Invalidated track identity.')
        target = matches[0]
    elif track:
        selected = [t for t in ctx['tracks'] if t['selected']]
        if len(selected) != 1:
            raise ValueError('Select exactly one track or use the master buttons.')
        target = selected[0]
        if focus and [t['guid'] for t in focus.get('selected_tracks', [])] != [target['guid']]:
            raise ValueError('Track selection changed. Send again.')
    return dict(project=ctx['project_name'], start_seconds=start, duration_seconds=min(8., end-start),
                guid=target['guid'], name=target['name'])


def capture(send, focus, track, reference, say, cancel, *, session=None,
            reuse=False, continuing=False, seconds=8):
    import soundfile as sf
    ctx = context(send)
    def resolve(state):
        current = window(state, focus, track)
        current['duration_seconds'] = min(seconds, current['duration_seconds'])
        return current
    spec = resolve(ctx)
    if reference and spec != reference['spec']:
        raise ValueError('B needs the same project, track and time range as A.')
    session = session or Session()
    stamp, tracks = session.sync(send, ctx, continuing=continuing)
    if reference and tuple(reference['identity']) != stamp[:2]:
        raise ValueError('Project identity changed since A.')
    if reuse:
        cached = session.get(spec)
        if cached:
            say(f"Reusing {spec['name']} from this project revision.")
            return cached
    length = spec['duration_seconds']
    say(f"Rendering {length:g}s of {spec['name']} from {spec['start_seconds']:.3f}s. "
        f"REAPER may freeze for about {length:.1f}s.")
    if cancel.wait(.5):
        raise ValueError('Cancelled before capture.')
    folder = new_folder()
    evidence = {}
    def guarded(command, payload, **kwargs):
        if command == 'capture_track_audio':
            if cancel.is_set() or resolve(context(send)) != spec:
                raise ValueError('Capture cancelled or selection changed.')
            reply = session.render(send, command, payload, **kwargs)
            if reply.get('ok'):
                evidence.update(reply['data']['listening_media'])
            return reply
        return send(command, payload, **kwargs)
    result = verifyloop.measure(guarded, spec['name'], seconds=length,
                                start_seconds=spec['start_seconds'], track_guid=spec['guid'],
                                output_dir=str(folder), keep_wav=True, _analyzer_loader=lambda: None)
    if not result.get('ok'):
        raise ValueError(f"Capture failed. {result.get('error')}")
    if result.get('silent') or not math.isfinite(float(result['lufs_i'])):
        raise ValueError('Silent or unmeasurable recording. Check routing and range.')
    scope = result['capture_scope']
    guid = result['track']['guid']
    if track:
        if scope != 'isolated_track' or not result['isolation_verified'] or guid != spec['guid']:
            raise ValueError('REAPER could not verify track isolation. Try the master.')
    elif scope != 'master_output':
        raise ValueError('Unexpected master capture scope.')
    if reference and guid != reference['guid']:
        raise ValueError('Target identity changed since A.')
    if resolve(context(send)) != spec:
        raise ValueError('The selection changed during the render.')
    path = Path(result['file_path']).resolve()
    info = sf.info(path)
    if path.parent != folder.resolve() or info.channels != 2 or abs(info.duration-length) > .001:
        raise ValueError('Expected a fresh stereo capture matching the selected duration.')
    clip = dict(spec=spec, scope=scope, guid=guid, note=result.get('capture_note'),
                identity=stamp[:2], media=evidence, cached=False,
                path=path, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                lufs=result['lufs_i'])
    read(clip)
    session.save(clip)
    return clip


def read(clip):
    import numpy as np
    import soundfile as sf
    if hashlib.sha256(clip['path'].read_bytes()).hexdigest() != clip['sha256']:
        raise ValueError('Recording changed since capture.')
    data, rate = sf.read(clip['path'], always_2d=True)
    if not np.isfinite(data).all() or np.max(np.abs(data)) < 1e-6:
        raise ValueError('No usable signal.')
    return data, rate


def match(a, b):
    """Match integrated loudness with attenuation only, then verify the written files."""
    if any(a[k] != b[k] for k in ('spec', 'guid', 'scope')):
        raise ValueError('Mismatched A and B.')
    x, rate = read(a)
    y, rate_b = read(b)
    if rate != rate_b or x.shape != y.shape:
        raise ValueError('Different sample rates or lengths. Capture A and B again.')
    return match_samples(x, y, rate)


def match_samples(x, y, rate):
    import numpy as np
    import soundfile as sf
    from tools.listening_test import loudness
    if x.shape != y.shape or x.ndim != 2 or x.shape[1] != 2:
        raise ValueError('Expected two equal-length stereo recordings.')
    levels = [loudness(t, rate) for t in (x, y)]
    target = min(min(levels), *(level-1-20*math.log10(np.abs(t).max())
                                for level, t in zip(levels, (x, y))))
    folder = new_folder()
    measured = []
    matched = []
    for label, level, t in zip('AB', levels, (x, y)):
        path = folder / f'{label}.wav'
        sf.write(path, t * 10**((target-level)/20), rate, subtype='PCM_24')
        signal, _ = sf.read(path)
        measured.append(loudness(signal, rate))
        matched.append(signal)
    if not all(map(math.isfinite, measured)) or abs(measured[0]-measured[1]) > .1:
        raise ValueError('Matched files differ by more than 0.1 LU.')
    pair = np.vstack([matched[0], np.zeros((rate//2, 2)), matched[1]])
    sf.write(folder / 'AB.wav', pair, rate, subtype='PCM_24')
    return folder, levels, measured


def preview_samples(x, rate, pair):
    """Prepare the exact signal used for staging and offline verification."""
    from scipy.signal import resample_poly
    import numpy as np
    out_rate = min(rate, 32000 if pair else 48000)
    if out_rate != rate:
        divisor = math.gcd(rate, out_rate)
        x = resample_poly(x, out_rate//divisor, rate//divisor, axis=0)
    if pair:
        # Resampling can smear a few samples into the separator. Restore
        # digital silence and verify the exact file sent to the listener.
        frames = (len(x) - out_rate//2)//2
        x[frames:-frames] = 0
    return x / max(1., np.abs(x).max() * 1.01), out_rate


def stage(clip, pair=None, *, blind=False):
    import soundfile as sf
    folder = new_folder()
    meta = dict(clip['spec'], scope=clip['scope'], note=clip['note'], pair=bool(pair))
    if pair:
        x, rate = sf.read(pair[0] / 'AB.wav')
        meta.update(order='A, 0.5 seconds silence, B', matched_lufs=pair[2])
    else:
        x, rate = read(clip)
    x, out_rate = preview_samples(x, rate, bool(pair))
    path = folder / 'clip.wav'
    sf.write(path, x, out_rate, subtype='PCM_16')
    if pair:
        from tools.listening_test import loudness
        delivered, _ = sf.read(path)
        frames = (len(delivered) - out_rate//2)//2
        levels = [loudness(t, out_rate) for t in (delivered[:frames], delivered[-frames:])]
        if not all(map(math.isfinite, levels)) or abs(levels[0]-levels[1]) > .1:
            raise ValueError('The audio preview drifted over 0.1 LU. Use /play for the full-rate pair.')
        meta['matched_lufs'] = levels
    if blind:
        meta = {}
    meta['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder / 'clip.json').write_text(json.dumps(meta), encoding='utf-8')
    return folder


def play(path, cancel):
    player = shutil.which('ffplay')
    if not player:
        raise ValueError('Install ffplay for local playback.')
    with subprocess.Popen([player, '-nodisp', '-autoexit', '-loglevel', 'error', str(path)],
                          stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as p:
        while p.poll() is None:
            if cancel.wait(.1):
                p.terminate()
                return
        if p.returncode:
            raise ValueError('Playback failed. Check the default audio device.')


def handle(prompt, slots, say, cancel, send, *, arrangement_listener=None):
    text, _, raw = prompt.partition('\n\n<focus>\n')
    focus = json.loads(raw.split('\n</focus>')[0]) if raw else {}
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) == 2 else ''
    if cmd == '/panel':
        import production_panel
        return production_panel.handle(arg, slots, say, cancel, arrangement_listener)
    if cmd == '/structure':
        slots.pop('directions', None)
    if cmd == '/directions':
        import creative_candidates
        say(creative_candidates.execute(arg, slots, cancel))
        return None
    if cmd == '/taste':
        import producer_preferences
        say(producer_preferences.execute(arg, slots, cancel))
        return None
    if cmd in ('/audition', '/keep', '/revert', '/hear'):
        from console_audition import handle as audition
        return audition(cmd, arg, focus, slots, say, cancel, send)
    if 'audition' in slots and cmd == '/a':
        raise ValueError('Keep or Revert the current audition first.')
    session = slots.setdefault('session', Session())
    if cmd == '/qc':
        import production_qc
        return production_qc.handle(arg, slots, say, cancel, send, arrangement_listener)
    if cmd == '/arrangement':
        import timeline_audio
        return timeline_audio.handle(arg, slots, say, cancel, send, arrangement_listener)
    if cmd in REFERENCE:
        from reference_mix import handle as reference
        return reference(cmd, arg, focus, slots, say, cancel, send)
    if cmd in SONG:
        from song_scout import handle as song
        slots.pop('scout', None)
        slots.pop('check', None)
        return song(cmd, arg, focus, slots, say, cancel, send)
    refresh = arg == '--refresh' or arg.startswith('--refresh ')
    if refresh:
        arg = arg[len('--refresh'):].strip()
    if cmd in ('/diagnose', '/diagnose_mix'):
        from mix_diagnosis import diagnose, stage_review
        report, clips = diagnose(send, focus=focus, say=say, cancel=cancel,
                                 session=session, refresh=refresh)
        say('Measured ' + ', '.join(f"{s['name']} {s['lufs_i']:.1f} LUFS" for s in report['sources']))
        return stage_review(report, clips, arg)
    track = arg.lower() == 'track' or arg.lower().startswith('track ')
    question = arg[5:].strip() if track else arg
    if cmd == '/a' and arg.lower() == 'last':
        last = slots.get('last')
        if not last or last['spec'] != window(context(send), focus, bool(last['spec']['guid'])):
            raise ValueError('Listen first and keep the same selection.')
        slots.clear()
        slots['session'] = session
        slots['a'] = last
        say('Saved the last Listen recording as A. No new render.')
        return None
    if cmd in ('/a', '/b') and question:
        raise ValueError('Use /a or /b for master, /a track or /b track for one selected track.')
    if cmd in ('/compare', '/play'):
        if not slots.get('pair'):
            raise ValueError('Save A and B first.')
        clip, pair = slots['a'], slots['pair']
        if context(send)['project_name'] != clip['spec']['project']:
            raise ValueError('These captures belong to a different project.')
        if cmd == '/play':
            label = arg.upper() or 'AB'
            if label not in ('A', 'B', 'AB'):
                raise ValueError('Use /play a, /play b or /play.')
            say(f'Playing matched {label} on the default audio device.')
            play(pair[0] / f'{label}.wav', cancel)
            return None
        return stage(clip, pair), (arg or 'Compare A then B. Describe audible differences and uncertainty. '
                                  'If indistinguishable, say so. Do not assume either is better.')
    if cmd == '/b' and 'a' not in slots:
        raise ValueError('Save A first.')
    clip = capture(send, focus, track, slots.get('a') if cmd == '/b' else None, say, cancel,
                   session=session, reuse=cmd == '/listen' and not refresh)
    if cancel.is_set():
        return None
    if cmd == '/listen':
        folder = stage(clip)
        slots['last'] = clip
        return folder, question or 'Describe the selection and flag anything worth checking.'
    if cmd == '/a':
        slots.clear()
        slots['session'] = session
        slots['a'] = clip
        say(f"Saved A locally at {clip['lufs']:.2f} LUFS. Make your change, then save B.")
    else:
        pair = match(slots['a'], clip)
        slots.update(b=clip, pair=pair)
        _, levels, measured = pair
        say(f'A {levels[0]:.2f}, B {levels[1]:.2f} LUFS. Matched to {measured[0]:.2f} LUFS '
            f'within {abs(measured[0]-measured[1]):.2f} LU. Use /play or Compare.')
    return None
