"""Score private listening records. Counts are descriptive, not independent votes."""
from collections import Counter, defaultdict
from statistics import mean


NULL = {'identical', 'gain'}
PREFERENCE = {'preference'}


def _groups(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def _pair(row):
    return row['song'], row['source'], row['condition']


def _answer(row):
    if row['status'] != 'ok':
        return None
    if row['choice'] == 'tie':
        return 'tie'
    return 'variant' if row['choice'] == row['position'] else 'original'


def _consistent(pair):
    if len(pair) != 2 or {r['position'] for r in pair} != {0, 1}:
        return False
    a, b = map(_answer, pair)
    return a is not None and a == b


def _counts(rows):
    ok = [r for r in rows if r['status'] == 'ok']
    decisive = [r for r in ok if r['choice'] in (0, 1)]
    nulls = [r for r in ok if r['condition'] in NULL]
    positives = [r for r in rows if r['condition'] not in NULL | PREFERENCE]
    human = [r for r in rows if r.get('human') in (0, 1)]
    errors = [r['timing_error'] for r in ok if r.get('timing_error') is not None]
    pairs = list(_groups(rows, _pair).values())
    return dict(planned=len(rows), coverage=[len(ok), len(rows)],
                missing=sum(r['status'] == 'missing' for r in rows),
                invalid=len(rows)-len(ok)-sum(r['status'] == 'missing' for r in rows),
                ties=len(ok)-len(decisive), uncertainty=dict(Counter(r['uncertainty'] for r in ok)),
                first_position=[sum(r['choice'] == 0 for r in decisive), len(decisive)],
                false_preferences=[sum(_answer(r) in ('original', 'variant') for r in nulls),
                                   len(nulls)],
                detection=[sum(_answer(r) == 'variant' for r in positives), len(positives)],
                reversed_agreement=[sum(map(_consistent, pairs)), len(pairs)],
                human_agreement=[sum(r['status'] == 'ok' and r['choice'] == r['human']
                                     for r in human), len(human)],
                timing_samples=len(errors), mean_absolute_error_s=mean(errors) if errors else None)


def _gate(rows, live):
    # One trial unit per independent source and condition. Never pool repeats as songs.
    eligible = [r for r in rows if r['split'] == 'holdout' and not r['synthetic']]
    pairs = _groups(eligible, _pair)
    counts = Counter()
    songs = defaultdict(set)
    for (song, _, kind), pair in pairs.items():
        if kind not in ('identical', 'bass', 'preference'):
            continue
        complete = len(pair) == 2 and {r['position'] for r in pair} == {0, 1}
        complete = complete and all(r['status'] == 'ok' for r in pair)
        if kind == 'identical':
            counts['nulls'] += 1
            if complete:
                counts['false'] += int(any(r['choice'] != 'tie' for r in pair))
                songs['nulls'].add(song)
            else:
                counts['incomplete_nulls'] += 1
        if kind == 'bass':
            counts['positive'] += 1
            counts['correct'] += int(complete and all(_answer(r) == 'variant' for r in pair))
            counts['consistent'] += int(_consistent(pair) and _answer(pair[0]) != 'tie')
            if complete:
                songs['positive'].add(song)
        if kind == 'preference':
            judged = [r for r in pair if r.get('human') in (0, 1)]
            if judged:
                counts['human'] += 1
                counts['agree'] += int(complete and _consistent(pair) and
                                       all(r['choice'] == r['human'] for r in judged))
                if complete:
                    songs['human'].add(song)
    n, p, h = counts['nulls'], counts['positive'], counts['human']
    coverage = {k: len(songs[k]) for k in ('nulls', 'positive', 'human')}
    checks = dict(live=live, songs=min(coverage.values()) >= 5,
                  nulls=n >= 20 and not counts['incomplete_nulls'] and counts['false'] <= 1,
                  detection=p >= 20 and counts['correct']*20 >= 18*p,
                  consistency=p >= 20 and counts['consistent']*20 >= 17*p,
                  agreement=h >= 20 and counts['agree']*20 >= 16*h,
                  complete=all(r['status'] == 'ok' for r in eligible))
    return dict(thresholds_met=all(checks.values()), checks=checks, songs=coverage,
                false_preferences=[counts['false'], n], detection=[counts['correct'], p],
                reversed_agreement=[counts['consistent'], p], human_agreement=[counts['agree'], h])


def score(rows, *, live=False):
    labels = _groups(rows, lambda r: r['source'])
    if any(len({r['song'] for r in group}) > 1 for group in labels.values()):
        raise ValueError('Source overlap between song IDs')
    for field in ('source', 'song'):
        for group in _groups(rows, lambda r: r[field]).values():
            if len({r['split'] for r in group}) > 1:
                raise ValueError('Development and holdout overlap')
    for group in _groups(rows, lambda r: r['song']).values():
        starts = {r['source']: r['start'] for r in group if 'start' in r}
        ordered = sorted(starts.values())
        if any(b-a < 4 for a, b in zip(ordered, ordered[1:])):
            raise ValueError('Overlapping windows cannot count as independent evidence')
    def breakdown(key):
        return {label: _counts(group) for label, group in _groups(rows, lambda r: r[key]).items()}
    return dict(mode='live' if live else 'simulation', overall=_counts(rows),
                by_song=breakdown('song'), by_condition=breakdown('condition'),
                by_split=breakdown('split'), gates={'bass': _gate(rows, live)},
                automatic_keep=False,
                note='Descriptive counts. Repeats are correlated. Restoration and producer approval remain separate.')
