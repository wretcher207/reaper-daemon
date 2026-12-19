"""Explicit, local production guidance. No implicit producer or learning from trials."""
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

DATABASE = Path(__file__).resolve().parent/'console'/'production'/'taste'/'store.sqlite3'
FIELDS = {'project', 'style', 'instrument', 'task', 'context'}
HELP = """Choose a profile name such as alex. Each command needs the name.
/taste enable alex
/taste prefer alex fills project=demo instrument=drums | Leave space
/taste reject alex tone style=metal | Harsh highs
/taste show alex
/taste plan alex project=demo instrument=drums
/taste correct alex ID | New wording
/taste withdraw alex ID
/taste catalog alex
/taste export alex
/taste disable alex
/taste remove alex ID
/taste erase alex confirm
See docs/CONSOLE.md for exceptions and adding your own songs."""


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[\w.-]{1,80}', value):
        raise ValueError('Use a short name without spaces.')
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 500:
        raise ValueError('Use one line of up to 500 characters.')
    return value.strip()


def _scope(value):
    if not isinstance(value, dict) or value.keys() - FIELDS:
        raise ValueError('Use project, style, instrument, task or context.')
    return {k: _key(v) for k, v in value.items()}


def _parse(words):
    result = {}
    for word in words:
        k, _, v = word.partition('=')
        if k in result:
            raise ValueError('Give each field once.')
        result[k] = v
    return _scope(result)


@contextmanager
def _store(producer, create=False):
    _key(producer)
    if not create and not DATABASE.exists():
        yield None, False
        return
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        if create:
            db.execute('CREATE TABLE IF NOT EXISTS profiles (name TEXT PRIMARY KEY, enabled INTEGER)')
            for table in ('feedback', 'catalog'):
                db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
                    owner TEXT REFERENCES profiles(name) ON DELETE CASCADE,
                    id TEXT, data TEXT, PRIMARY KEY(owner,id))""")
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT enabled FROM profiles WHERE name=?', (producer,)).fetchone()
        yield db if row or create else None, bool(row and row[0])


def _records(db, producer, table):
    return [json.loads(row[0]) for row in db.execute(
        f'SELECT data FROM {table} WHERE owner=? ORDER BY rowid', (producer,))]


def _matches(scope, target):
    return all(target.get(k) == v for k, v in scope.items())


def plan(producer=None, *, target=None, request=None, defaults=None):
    """Local planner input by decision topic. Never return history or catalog data."""
    target = _scope({} if target is None else target)
    guidance = dict(defaults or {})
    conflicts = []
    current = request or {}
    groups = defaultdict(list)
    if producer is not None:
        with _store(producer) as (db, enabled):
            if enabled:
                for row in _records(db, producer, 'feedback'):
                    if (row['superseded_by'] or row['withdrawn'] or row['topic'] in current
                            or row['action'] not in ('prefer', 'reject')
                            or not _matches(row['scope'], target)):
                        continue
                    # Unknown exception fields cannot safely rule out an exception.
                    if any(all(target.get(k, v) == v for k, v in ex.items())
                           for ex in row['exceptions']):
                        continue
                    groups[row['topic']].append(row)
    for topic, rows in groups.items():
        project = [r for r in rows if 'project' in r['scope']]
        choices = {(r['action'], r['statement']) for r in project or rows}
        if len(choices) == 1:
            action, statement = choices.pop()
            guidance[topic] = f'{action} {statement}'
        else:
            conflicts.append(topic)
            guidance.pop(topic, None)
    guidance.update(current)
    return dict(guidance=guidance, conflicts=sorted(conflicts))


def _decision(action, topic, scope, statement, meta):
    if not isinstance(meta, dict) or meta.keys() - {'alternatives', 'exceptions', 'confidence'}:
        raise ValueError('Use alternatives, exceptions or confidence.')
    choices = meta.get('alternatives', [])
    exceptions = meta.get('exceptions', [])
    confidence = meta.get('confidence')
    if (not isinstance(choices, list) or not isinstance(exceptions, list)
            or any(not ex for ex in exceptions)
            or confidence is not None and (type(confidence) not in (float, int) or not 0 <= confidence <= 1)):
        raise ValueError('Use lists for alternatives and exceptions and a confidence from 0 to 1.')
    return dict(decision_id=uuid4().hex[:12], topic=_key(topic), scope=scope, action=action,
                statement=_text(statement), source='user', date=datetime.now(timezone.utc).isoformat(),
                confidence=confidence, alternatives=[_text(v) for v in choices],
                exceptions=[_scope(v) for v in exceptions], superseded_by=None, withdrawn=False,
                consent_scope='project' if 'project' in scope else 'personal')


def _save(db, owner, row):
    db.execute('INSERT INTO feedback VALUES (?,?,?)', (owner, row['decision_id'], json.dumps(row)))
    return f"Saved {row['decision_id']} for {owner} ({row['consent_scope']})."


def _revise(db, owner, ident, replacement=None):
    found = db.execute('SELECT data FROM feedback WHERE owner=? AND id=?', (owner, ident)).fetchone()
    if not found:
        raise ValueError('Decision not found.')
    row = json.loads(found[0])
    if row['withdrawn'] or row['superseded_by']:
        raise ValueError('That decision is inactive.')
    if replacement is None:
        row['withdrawn'] = True
        result = 'Withdrawn.'
    else:
        new = _decision(row['action'], row['topic'], row['scope'], replacement,
                        {k: row[k] for k in ('alternatives', 'exceptions', 'confidence')})
        row['superseded_by'] = new['decision_id']
        result = _save(db, owner, new)
    db.execute('UPDATE feedback SET data=? WHERE owner=? AND id=?', (json.dumps(row), owner, ident))
    return result


def _structure(report, label, tuning=None):
    if not report or not report.get('project'):
        raise ValueError('Run /structure on a named project first.')
    if report['project'] != label:
        raise ValueError(f"Cached project is {report['project']}. Check the name or refresh /structure.")
    unsafe = {w['track_guid'] for w in report['warnings']}
    tracks = {i['track_guid'] for i in report['items'] if i['role'] in ('guitar', 'bass')} - unsafe
    bars = [b for b in report['midi_bars'] if b['track_guid'] in tracks]
    form = [r['name'] for r in sorted(report['regions'], key=lambda r: r['start']) if r.get('name')]
    return dict(form=form, tuning=_text(tuning) if tuning else None, bars=len(bars),
                intervals=dict(Counter(i for b in bars for i in b['intervals'])),
                onsets=sum(len(set(b['onset_qn'])) for b in bars))


def _tone(path, cancel):
    import reference_library as lib
    if not lib.DATABASE.is_file():
        raise ValueError('Run /refindex on this file first.')
    path = lib._local(path.strip('"'))
    with closing(sqlite3.connect(lib.DATABASE.as_uri()+'?mode=ro', uri=True)) as db:
        row = db.execute("""SELECT digest,size,mtime,spectrum FROM files JOIN audio USING(digest)
            WHERE path=? AND status='ready' AND version=?""", (str(path), lib.VERSION)).fetchone()
    if (not row or not path.is_file() or lib._stamp(path) != row[1:3]
            or lib._digest(path, cancel) != row[0] or lib._stamp(path) != row[1:3]):
        raise ValueError('Run /refindex on this file first.')
    frames = lib._unpack(row[3], 18)
    energy = frames[:, 12:].sum(axis=0)
    if not energy.sum() > 0:
        raise ValueError('No tonal evidence.')
    return dict(digest=row[0], frames=len(frames),
                band_percent=[round(float(v), 2) for v in energy*100/energy.sum()])


def _catalog(rows):
    examples = defaultdict(list)
    intervals = Counter()
    for row in rows:
        song = row['song']
        if row.get('tuning'):
            examples['tuning '+row['tuning']].append(song)
        if row.get('form'):
            examples['form '+' / '.join(row['form'])].append(song)
        if row.get('bars'):
            density = row['onsets']/row['bars']
            examples[f'{density:.1f} onsets per occupied track bar'].append(song)
        for step, count in row.get('intervals', {}).items():
            intervals[step] += count
            unit = 'semitone' if abs(int(step)) == 1 else 'semitones'
            examples[f'{step} {unit}'].append(song)
        if 'band_percent' in row:
            peak = max(range(6), key=row['band_percent'].__getitem__)
            band = ('30-120', '120-300', '300-800', '800-2000', '2000-5000', '5000-12000')[peak]
            examples[f'strongest band {band} Hz'].append(song)
    lines = [f'Songs in catalog ({len(rows)}). These observations stay out of plans.']
    for key, songs in sorted(examples.items(), key=lambda item: -len(item[1])):
        unit = 'song' if len(songs) == 1 else 'songs'
        lines.append(f"{key} ({len(songs)} {unit}) {', '.join(songs[:3])}")
    if intervals:
        counts = ', '.join(f'{step} by {count}' for step, count in intervals.most_common())
        lines.append(f"{sum(intervals.values())} intervals. Semitone steps by count ({counts}).")
    for row in rows:
        details = [row['id'], row['song']]
        if 'bars' in row:
            details.append(f"{row['bars']} occupied track bars")
        if 'frames' in row:
            bands = ', '.join(f'{v:g}%' for v in row['band_percent'])
            details.append(f"{row['frames']} frames, low to high ({bands})")
        lines.append(' '.join(details))
    return '\n'.join(lines)


def _observe(db, owner, action, song, fields, slots, cancel):
    rows = _records(db, owner, 'catalog')
    row = next((r for r in rows if r['song'] == song), None)
    if not row:
        row = dict(song=_key(song), id=uuid4().hex[:12])
    if action == 'my-structure':
        data = _structure(slots.get('structure'), *fields)
        if len(fields) == 1 and row.get('tuning'):
            data['tuning'] = row['tuning']
    else:
        data = _tone(fields[0], cancel)
        if any(r.get('digest') == data['digest'] and r['song'] != song for r in rows):
            raise ValueError('Already counted under another song.')
    row.update(data)
    if cancel.is_set():
        raise InterruptedError
    db.execute('INSERT OR REPLACE INTO catalog VALUES (?,?,?)', (owner, row['id'], json.dumps(row)))
    return f"Updated {song} ({row['id']})."


def execute(arg, slots, cancel):
    if cancel.is_set():
        raise InterruptedError
    header, *fields = [v.strip() for v in arg.split('|')]
    words = header.split()
    if len(words) < 2:
        project = (slots.get('structure') or {}).get('project')
        return HELP + (f'\nCached project for my-structure is {project}.' if project else '')
    action, owner, *args = words
    if action == 'plan' and len(fields) <= 1:
        request = json.loads(fields[0]) if fields else {}
        if not isinstance(request, dict):
            raise ValueError('Give current instructions by topic.')
        result = plan(owner, target=_parse(args), request={_key(k): _text(v) for k, v in request.items()})
        return '\n'.join([f'{k} = {v}' for k, v in result['guidance'].items()] +
                         [f'Conflicting feedback for {k}.' for k in result['conflicts']]) or 'No guidance.'
    if action == 'enable' and (args or fields):
        raise ValueError(HELP)
    with _store(owner, action == 'enable') as (db, enabled):
        if cancel.is_set():
            raise InterruptedError
        if action == 'enable':
            db.execute('INSERT INTO profiles VALUES (?,1) ON CONFLICT(name) DO UPDATE SET enabled=1', (owner,))
            return f'Enabled {owner}.'
        if db is None:
            return 'No profile. Use /taste enable NAME to opt in.'
        if action == 'disable' and not args and not fields:
            db.execute('UPDATE profiles SET enabled=0 WHERE name=?', (owner,))
            return 'Disabled. Records retained.'
        if action == 'erase' and args == ['confirm'] and not fields:
            db.execute('DELETE FROM profiles WHERE name=?', (owner,))
            return 'Profile erased.'
        if action == 'remove' and len(args) == 1 and not fields:
            for table in ('feedback', 'catalog'):
                if db.execute(f'DELETE FROM {table} WHERE owner=? AND id=?', (owner, args[0])).rowcount:
                    return 'Record removed.'
            raise ValueError('Record not found.')
        if action == 'withdraw' and len(args) == 1 and not fields:
            return _revise(db, owner, args[0])
        if action == 'catalog' and not args and not fields:
            return _catalog(_records(db, owner, 'catalog'))
        if action in ('show', 'export') and not args and not fields:
            rows = _records(db, owner, 'feedback')
            if action == 'show':
                lines = [f"{owner} is {'enabled' if enabled else 'disabled'}."]
                for r in rows:
                    status = 'withdrawn' if r['withdrawn'] else ('replaced' if r['superseded_by'] else r['action'])
                    scope = ' '.join(f'{k}={v}' for k, v in r['scope'].items()) or 'personal'
                    lines.append(f"{r['decision_id']} {status} {r['topic']} ({scope}) {r['statement']}"
                                 + (f" except {r['exceptions']}" if r['exceptions'] else ''))
                return '\n'.join(lines)
            path = DATABASE.with_name(f'export-{uuid4().hex}.json')
            with path.open('x', encoding='utf8') as out:
                json.dump(dict(producer=owner, enabled=enabled, feedback=rows,
                               catalog=_records(db, owner, 'catalog')), out, indent=2, ensure_ascii=False)
            return f'Exported to {path}'
        if not enabled:
            raise ValueError('Profile disabled.')
        if action == 'correct' and len(args) == len(fields) == 1:
            return _revise(db, owner, args[0], fields[0])
        if action in ('prefer', 'reject') and args and len(fields) in (1, 2):
            return _save(db, owner, _decision(action, args[0], _parse(args[1:]), fields[0],
                                              json.loads(fields[1]) if len(fields) == 2 else {}))
        if len(args) == 1 and ((action == 'my-structure' and len(fields) in (1, 2))
                               or (action == 'my-audio' and len(fields) == 1)):
            return _observe(db, owner, action, args[0], fields, slots, cancel)
        raise ValueError(HELP)
