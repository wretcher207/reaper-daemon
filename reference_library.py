"""Private local reference search. No project writes, renders or model requests."""
from contextlib import closing
import hashlib
import math
from pathlib import Path
import sqlite3
import tempfile
import zlib

import console_listening as listening
import reference_mix as ref


DATABASE = Path(__file__).resolve().parent/'console'/'production'/'references'/'library.sqlite3'
VERSION = 1
EXTENSIONS = {'.wav', '.flac', '.aiff', '.aif', '.ogg', '.mp3', '.w64', '.caf'}
INTENTS = ('overall', 'low-end', 'punch', 'tone', 'melody', 'density')


def _local(value):
    path = Path(value).expanduser()
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
        raise ValueError('Choose a local file or folder by its full path.')
    return path.resolve()


def _selected(paths, cancel):
    for value in paths:
        ref.check_cancel(cancel)
        root = _local(value)
        if root.is_dir():
            for path in root.iterdir():
                ref.check_cancel(cancel)
                if (path.suffix.lower() in EXTENSIONS and not path.is_symlink()
                        and path.is_file() and path.resolve().parent == root):
                    yield path
        else:
            yield root


def _digest(path, cancel):
    digest = hashlib.sha256()
    with path.open('rb') as file:
        for block in iter(lambda: file.read(1024*1024), b''):
            ref.check_cancel(cancel)
            digest.update(block)
    return digest.hexdigest()


def _stamp(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns


def _db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=2)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS audio(
            digest TEXT PRIMARY KEY, version INTEGER, rate INTEGER, frames INTEGER,
            duration REAL, hop_frames INTEGER, power BLOB, spectrum BLOB);
        CREATE TABLE IF NOT EXISTS files(
            path TEXT PRIMARY KEY, digest TEXT, size INTEGER, mtime INTEGER, role TEXT, status TEXT);
        CREATE INDEX IF NOT EXISTS by_digest ON files(digest);
    """)
    return db


def _pack(array):
    return zlib.compress(array.astype('<f4').tobytes(), level=3)


def _unpack(blob, columns=1):
    import numpy as np
    values = np.frombuffer(zlib.decompress(blob), dtype='<f4').astype(float)
    return values if columns == 1 else values.reshape(-1, columns)


def index(paths, cancel, *, role=None, database=None):
    """Refresh explicit files and immediate folder children as one transaction."""
    import soundfile as sf
    if role is not None and (not isinstance(role, str) or len(role) > 80 or not role.isprintable()):
        raise ValueError('Use a short role label.')
    summary = dict(scanned=0, reused=0, missing=0, unsupported=[])
    with closing(_db(database or DATABASE)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute('SELECT path FROM files').fetchall():
            ref.check_cancel(cancel)
            if not Path(row['path']).is_file():
                db.execute("UPDATE files SET status='missing' WHERE path=?", (row['path'],))
        visited = set()
        for path in _selected(paths, cancel):
            if path in visited:
                continue
            visited.add(path)
            ref.check_cancel(cancel)
            if not path.is_file():
                raise ValueError(f'File not found. {path.name}')
            stamp = _stamp(path)
            digest = _digest(path, cancel)
            existing = db.execute('SELECT version FROM audio WHERE digest=?', (digest,)).fetchone()
            prior = db.execute('SELECT role FROM files WHERE digest=? ORDER BY path=? DESC, path',
                               (digest, str(path))).fetchone()
            label = role if role is not None else (prior[0] if prior else '')
            status = 'ready'
            if existing and existing['version'] == VERSION:
                summary['reused'] += 1
            else:
                try:
                    with sf.SoundFile(path) as source:
                        ref.validate(source, 1, 0)
                        power, spectra = ref.scan(source, cancel)
                        rate, frames = source.samplerate, source.frames
                    db.execute('INSERT OR REPLACE INTO audio VALUES (?,?,?,?,?,?,?,?)',
                               (digest, VERSION, rate, frames, frames/rate, rate//50,
                                _pack(power), _pack(spectra)))
                    summary['scanned'] += 1
                except (RuntimeError, ValueError) as exc:
                    ref.check_cancel(cancel)
                    status = 'unsupported'
                    summary['unsupported'].append((path.name, str(exc)))
            if _stamp(path) != stamp:
                raise ValueError('Reference changed while indexing. Retry the scan.')
            db.execute('INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?)',
                       (str(path), digest, *stamp, label, status))
        db.execute('DELETE FROM audio WHERE digest NOT IN (SELECT digest FROM files)')
        summary['missing'] = db.execute("SELECT COUNT(*) FROM files WHERE status='missing'").fetchone()[0]
        ref.check_cancel(cancel)
    return summary


def _extra(power, rhythm, music):
    import numpy as np
    color = music[2]
    relative = 10*np.log10(np.maximum(power, 1e-15)/max(float(power.mean()), 1e-15))
    return dict(low=float(color[0]**2), warmth=float(color[1]**2),
                peak=float(relative.max()), rise=float(np.percentile(np.maximum(0, np.diff(relative)), 95)),
                occupancy=1-rhythm['rests'], accents=rhythm['accents'], sustain=float(music[3][2]))


def _rank(intent, fit, a, b):
    # All inputs are ratios or relative levels. Overall eligibility always comes from similarity().
    if intent == 'overall':
        return fit['score'], fit['components']
    if intent == 'tone':
        return fit['components']['instrumentation'], {'six-band tone': fit['components']['instrumentation']}
    if intent == 'melody':
        return fit['components']['melody'], {'pitch sequence': fit['components']['melody']}
    scales = {'low-end': {'low': .15, 'warmth': .15},
              'punch': {'peak': 4, 'rise': 6},
              'density': {'occupancy': .25, 'accents': 2, 'sustain': .25}}
    parts = {key: round(100*math.exp(-abs(a[key]-b[key])/scale))
             for key, scale in scales[intent].items()}
    return round(sum(parts.values())/len(parts)), parts


def _best(row, target, rate, wanted, intent, cancel):
    power, spectra = _unpack(row['power']), _unpack(row['spectrum'], 18)
    target_power, target_music, features = wanted
    needed = math.ceil(len(target)*row['rate']/rate)
    hop = row['hop_frames']
    last = (row['frames']-needed)//hop
    if last < 0:
        return None
    best = None
    for pos, rhythm, confidence in ref.passages(power[:last+len(target_power)], target_power, cancel):
        # Only the final, non-grid-aligned candidate needs a fresh spectral extraction.
        offset = pos*hop/row['rate']
        if pos % 5:
            import soundfile as sf
            with sf.SoundFile(row['path']) as source:
                frames = ref.spectrum(ref.extract(source, offset, len(target), rate), rate)
        else:
            frames = spectra[pos//5:pos//5+needed//(5*hop)]
        music = ref.musical_profile(frames)
        fit = ref.similarity(confidence, target_music, music)
        part = power[pos:pos+len(target_power)]
        score, components = _rank(intent, fit, features, _extra(part, rhythm, music)
                                  if intent in ('density', 'punch', 'low-end') else None)
        if score is None:
            continue
        key = score, fit['score'], fit['raw_fit'], -pos
        if best is None or key > best[0]:
            best = key, dict(path=row['path'], digest=row['digest'], role=row['role'],
                             start=offset, start_frame=pos*hop, rate=row['rate'],
                             intent=intent, score=score, attributes=components, overall=fit,
                             missing=['melody'] if fit['components']['melody'] is None else [],
                             contrast_only=fit['tier'] == 'weak',
                             original_rms_dbfs=round(10*math.log10(float(part.mean())), 2))
    return best[1] if best else None


def search(target, rate, intent, cancel, *, database=None, exclude=None):
    """Keep each recording's best passage and collapse exact duplicate content."""
    database = database or DATABASE
    if intent not in INTENTS:
        raise ValueError('Choose ' + ', '.join(INTENTS)+'.')
    ref.check_cancel(cancel)
    if not database.is_file():
        raise ValueError('Index a reference first with /refindex.')
    if not 32000 <= rate <= 192000 or target.ndim != 2 or target.shape[1] != 2 or not 1 <= len(target)/rate <= 8.001:
        raise ValueError('Use one to eight seconds of stereo audio.')
    power = ref.envelope(target, rate)
    music = ref.musical_profile(ref.spectrum(target, rate))
    wanted = power, music, _extra(power, ref.profile(power), music)
    found, seen, skipped = [], set(), []
    with closing(_db(database)) as db, db:
        rows = db.execute('SELECT * FROM files ORDER BY path').fetchall()
        for file in rows:
            ref.check_cancel(cancel)
            path = Path(file['path'])
            digest = file['digest']
            if file['status'] == 'unsupported':
                skipped.append((path.name, 'unsupported'))
                continue
            try:
                status = 'ready' if _stamp(path) == (file['size'], file['mtime']) else 'changed'
            except OSError:
                status = 'missing'
            if status != 'ready' or file['status'] != 'ready':
                if status == 'ready':
                    status = 'refresh required'
                db.execute('UPDATE files SET status=? WHERE path=?', (status, str(path)))
                skipped.append((path.name, status))
                continue
            if digest == exclude or digest in seen:
                continue
            row = db.execute('SELECT * FROM audio WHERE digest=? AND version=?',
                             (digest, VERSION)).fetchone()
            if not row:
                skipped.append((path.name, 'old feature version'))
                continue
            seen.add(digest)
            match = _best(dict(row) | dict(file), target, rate, wanted, intent, cancel)
            if match:
                found.append(match)
            else:
                skipped.append((path.name, 'insufficient evidence or duration'))
        ref.check_cancel(cancel)
    found.sort(key=lambda r: (-r['score'], -r['overall']['score'], -r['overall']['raw_fit'], r['path']))
    top = []
    for result in found:
        try:
            verified = _digest(Path(result['path']), cancel) == result['digest']
        except OSError:
            verified = False
        if not verified:
            skipped.append((Path(result['path']).name, 'changed'))
            continue
        top.append(result)
        if len(top) == 3:
            break
    return dict(matches=top, skipped=skipped, intent=intent, scope='master approximation')


def _query(fields, session, focus, send, cancel):
    if fields == ['cached']:
        ctx = listening.context(send)
        spec = listening.window(ctx, focus, False)
        session.sync(send, ctx, continuing=True)
        clip = session.get(spec)
        if not clip or clip['scope'] != 'master_output':
            raise ValueError('No verified master recording for this selection.')
        x, rate = listening.read(clip)
        return x, rate, spec['start_seconds'], clip['sha256']
    if not 1 <= len(fields) <= 3:
        raise ValueError('Supply a local file, optional start and duration in seconds.')
    import soundfile as sf
    path = _local(fields[0].strip('"'))
    start = float(fields[1]) if len(fields) > 1 else 0
    if not path.is_file() or not math.isfinite(start) or start < 0:
        raise ValueError('Check the query file and start time.')
    digest = _digest(path, cancel)
    with sf.SoundFile(path) as source:
        rate = source.samplerate
        seconds = float(fields[2]) if len(fields) > 2 else min(8, source.frames/rate-start)
        if not 1 <= seconds <= 8:
            raise ValueError('Choose one to eight seconds.')
        ref.validate(source, seconds, start)
        x = ref.extract(source, start, round(seconds*rate), rate)
    if _digest(path, cancel) != digest:
        raise ValueError('The query file changed during reading.')
    return x, rate, start, digest


def _match(arg, slots, focus, send, say, cancel):
    import soundfile as sf
    slots.pop('reference_pairs', None)
    previous = slots.get('library_search')
    if not previous or arg not in [str(i+1) for i in range(len(previous['matches']))]:
        raise ValueError('Choose a numbered result from the last search.')
    result = previous['matches'][int(arg)-1]
    path = Path(result['path'])
    x, rate, start, digest = _query(previous['query'], slots['session'], focus, send, cancel)
    if (digest != previous['digest'] or start != previous['start'] or not path.is_file()
            or _digest(path, cancel) != result['digest']):
        raise ValueError('The query or reference changed. Refresh the index and search again.')
    with tempfile.TemporaryDirectory() as tmp, sf.SoundFile(path) as source:
        query = Path(tmp)/'master.wav'
        sf.write(query, x, rate, subtype='FLOAT')
        clip = dict(path=query, sha256=_digest(query, cancel), spec=dict(start_seconds=start,
                    duration_seconds=len(x)/rate, name='master'), scope='master_output', note=None)
        _, _, pairs = ref.compare(source, None, result['start'], [clip], '', say, cancel, archived=True)
    if _digest(path, cancel) != result['digest']:
        raise ValueError('Reference changed during comparison.')
    if previous['query'] == ['cached']:
        slots['session'].sync(send, listening.context(send), continuing=True)
    ref.check_cancel(cancel)
    slots['reference_pairs'] = pairs
    say('Use /refplay 1 to hear this pair locally.')


def handle(cmd, arg, focus, slots, say, cancel, send):
    if not arg or arg == 'help':
        say('Use /refindex with a file or folder. Use /refsearch overall | cached or '
            '/refsearch tone | "file.wav" | start | seconds. Choose /refmatch 1, then /refplay 1.')
        return
    if 'audition' in slots:
        raise ValueError('Keep or Revert the current audition first.')
    if cmd == '/refmatch':
        return _match(arg, slots, focus, send, say, cancel)
    slots.pop('library_search', None)
    slots.pop('reference_pairs', None)
    fields = [part.strip() for part in arg.split('|')]
    if cmd == '/refindex':
        if len(fields) > 2:
            raise ValueError('Choose one file or folder and an optional role.')
        result = index([fields[0].strip('"')], cancel, role=fields[1] if len(fields) == 2 else None)
        say(f"Scanned {result['scanned']}, reused {result['reused']}, missing {result['missing']}, "
            f"unsupported {len(result['unsupported'])}.")
        for name, reason in result['unsupported'][:5]:
            say(f'{name} ({reason})')
        return
    if len(fields) < 2 or fields[0] not in INTENTS:
        raise ValueError('Choose '+', '.join(INTENTS)+' followed by | and a file or cached.')
    query = fields[1:]
    x, rate, start, digest = _query(query, slots['session'], focus, send, cancel)
    result = search(x, rate, fields[0], cancel, exclude=digest)
    if query == ['cached']:
        slots['session'].sync(send, listening.context(send), continuing=True)
    slots['library_search'] = dict(result, query=query, digest=digest, start=start)
    say(f"Compared {len(x)/rate:g}s of the full mix. Bass and guitar estimates include other instruments.")
    for i, match in enumerate(result['matches'], 1):
        fit = match['overall']
        parts = ', '.join(f"{k.replace('genre_compatibility', 'style cues')} "
                          f"{v if v is not None else 'unclear'}" for k, v in match['attributes'].items())
        role = f" ({match['role']})" if match['role'] else ''
        detail = ' Contrast only.' if match['contrast_only'] else ''
        if fit['limitation']:
            detail += " Limited by "+fit['limitation'].replace('genre compatibility', 'style cues')+'.'
        if match['missing'] and fit['limitation'] != 'too little clear pitch':
            detail += ' Pitch evidence is missing.'
        score = f"overall {fit['score']}/100"
        if fields[0] != 'overall':
            score = f"{fields[0]} {match['score']}/100, "+score
        say(f"{i}. {Path(match['path']).name}{role} at {match['start']:.4f}s, {score}. {parts}.{detail}")
    if not result['matches']:
        say('No usable matches for this search.')
    if result['skipped']:
        say(f"Skipped {len(result['skipped'])}. " +
            ', '.join(f'{name} ({reason})' for name, reason in result['skipped'][:3]))
