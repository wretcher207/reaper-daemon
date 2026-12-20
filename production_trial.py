"""One proposal, up to three bounded master pairs, three blind turns. No live command."""
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import math
import time

import console_audition as audition
import console_listening as listening
from listening_session import snapshot
from production_mix import _settings
import production_review as review
import production_comparison as comparison
import song_scout


def _active(p, cancel=None):
    if cancel is not None and cancel.is_set():
        raise ValueError('Trial cancelled.')
    if time.time() >= p.expires:
        raise ValueError('Proposal expired.')


def _baseline(send, session, p):
    ctx = listening.context(send)
    window = listening.window(ctx, None, False)
    if window['start_seconds'] != p.start_seconds or window['duration_seconds'] < p.duration_seconds:
        raise ValueError('Trial selection changed.')
    stamp, tracks = session.sync(send, ctx, continuing=True)
    if stamp[:2] != p.stamp[:2] or p.setting not in _settings(send, tracks, p.setting.target, p.max_db):
        raise ValueError('Cannot confirm the original control. Inspect the plugin before continuing.')
    session.sync(send, listening.context(send), continuing=True)
    _active(p)


def _measure(clip):
    import numpy as np
    from tools.listening_test import loudness
    x, rate = listening.read(clip)
    if len(x) != round(rate * clip['spec']['duration_seconds']):
        raise ValueError('Unexpected master frame count.')
    return dict(lufs_i=loudness(x, rate), sample_peak_dbfs=20*math.log10(float(np.max(np.abs(x)))))


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _Guard:
    def __init__(self, trial, proposal, sources, *, replays=None, selection=None):
        self.sources = tuple(sources)
        self.selection = selection
        self.proposal = proposal
        self.session = trial['session']
        self.change = deepcopy(trial['change'])
        path = trial['pair'][0] / 'AB.wav'
        self.replays = tuple(replays) if replays else ((path, _digest(path)),)

    def check_audio(self):
        for path, digest in self.replays:
            if _digest(path) != digest:
                raise ValueError('Audition recording changed.')

    def before_keep(self, send, change):
        self.check_audio()
        for source in self.sources:
            source.verify()
        if change != self.change:
            raise ValueError('Audition settings changed.')
        _baseline(send, self.session, self.proposal)
        if self.selection is not None and listening.context(send)['time_selection'] != self.selection:
            raise ValueError('Selection changed during section review.')

    def after_keep(self, send):
        setting = self.proposal.setting
        t = setting.target
        try:
            stamp, _ = snapshot(send)
            target, knob, _ = audition.scan_gain(send, t.track_name, t.fx_name, t.parameter_name)
            if (stamp[:2] != self.proposal.stamp[:2] or target != asdict(t) or
                    knob['formatted_value'] != setting.proposed or
                    not math.isclose(knob['normalized_value'], setting.proposed_value, abs_tol=1e-6)):
                raise ValueError('Unexpected control readback.')
        except Exception as exc:
            raise ValueError('Keep may have applied. Inspect the knob before retrying.') from exc


def mixtry(planner, proposal_id, slots, send, cancel, listen, say=lambda _: None):
    """listen receives the blind folder and neutral question, returning raw review JSON."""
    return _exclusive(slots, cancel, _run, planner, proposal_id, slots, send, cancel, listen, say)


def _exclusive(slots, cancel, operation, *args):
    if 'audition' in slots or slots.get('mix_busy'):
        raise ValueError('Another audition is active.')
    if cancel.is_set():
        raise ValueError('Trial cancelled.')
    slots['mix_busy'] = True
    try:
        return operation(*args)
    finally:
        slots.pop('mix_busy', None)


def _compare(guard, send, cancel, listen):
    def check():
        _active(guard.proposal, cancel)
        guard.check_audio()
        _baseline(send, guard.session, guard.proposal)

    verdict, guard.sources = comparison.run(guard.sources, 'balance', cancel, listen, check)
    return verdict


def _run(planner, proposal_id, slots, send, cancel, listen, say):
    p, session = planner.take_preview(send, proposal_id)
    trial, result = capture_pair(p, session, send, cancel, say)
    if 'reason' in result:
        return result
    sources = review.prepare(trial['folder'], blind=True, count=1)
    guard = _Guard(trial, p, sources)
    _active(p, cancel)
    verdict = _compare(guard, send, cancel, listen)
    guard.before_keep(send, trial['change'])
    _active(p, cancel)
    row = verdict.results[0]
    edited = ('first', 'second')[trial['edited']-1]
    result.update(reviews=len(comparison.STAGES), **row)
    if row['choice'] == edited and row['uncertainty'] == 'low':
        result['recommendation'] = 'consider proposed setting'
    if 'audition' in slots:
        raise ValueError('Another audition is active.')
    trial.update(guard=guard, proposal_id=p.proposal_id)
    slots['audition'] = trial
    return result


def capture_pair(p, session, send, cancel, say):
    s = p.setting
    t = s.target
    arg = ' | '.join((t.track_name, t.fx_name, t.parameter_name, s.proposed))
    expected = dict(target=asdict(t), before=s.before, proposed_value=s.proposed_value)
    ctx = listening.context(send)
    focus = dict(project_name=ctx['project_name'], time_selection=dict(
        start_seconds=p.start_seconds, end_seconds=ctx['time_selection']['end']))
    captures = []
    meters = {}

    def bounded(cmd, payload, **kwargs):
        if cmd in ('capture_track_audio', 'audition_change'):
            _active(p, cancel)
            if (len(captures) >= 2 or cmd != ('capture_track_audio', 'audition_change')[len(captures)]
                    or payload['start_seconds'] != p.start_seconds
                    or payload['duration_seconds'] != p.duration_seconds
                    or payload.get('target_track_name') != 'master' or payload.get('target_track_guid')):
                raise ValueError('Unexpected capture request.')
            _baseline(send, session, p)
            _active(p, cancel)
            captures.append(cmd)
        elif cmd not in ('get_context', 'get_mix_snapshot', 'get_items', 'get_fx_parameters',
                         'get_capture_preflight'):
            raise ValueError('Unexpected trial command.')
        return send(cmd, payload, **kwargs)

    def inspect_pair(a, b, evidence):
        _baseline(send, session, p)
        if len(captures) != 2 or evidence['formatted'] != s.proposed:
            raise ValueError('Unexpected plugin display or missing capture.')
        for key, clip in [('original', a), ('proposed', b)]:
            _active(p, cancel)
            meters[key] = _measure(clip)

    trial = audition.audition_change(arg, focus, say, cancel, bounded, session=session,
                                     expected=expected, seconds=p.duration_seconds, inspect_pair=inspect_pair)
    trial['change']['expires'] = min(p.expires, trial['change']['expires'])
    result = dict(schema_version=1, run_id=p.run_id, proposal_id=p.proposal_id,
                  start_seconds=p.start_seconds, duration_seconds=p.duration_seconds,
                  original=s.original, proposed=s.proposed, current=s.original, measurements=meters,
                  captures=len(captures), reviews=0, recommendation='leave unchanged', choice=None)
    _baseline(send, session, p)
    _active(p, cancel)
    a, b = meters['original'], meters['proposed']
    if max(a['sample_peak_dbfs'], b['sample_peak_dbfs']) >= -.1 or abs(a['lufs_i']-b['lufs_i']) > 1.5:
        result['reason'] = 'Sample peak near full scale or level shift above 1.5 LU.'
    return trial, result


def _windows(rows):
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= 3:
        raise ValueError('Choose one to three passages.')
    windows = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid passage.')
        start, seconds = row.get('start'), row.get('seconds')
        if (any(type(v) not in (int, float) or not 0 <= v <= 1e9 for v in (start, seconds))
                or not 1 <= seconds <= 8):
            raise ValueError('Expected a nonnegative start and one to eight seconds.')
        windows.append(dict(start=start, seconds=seconds))
    ordered = sorted(windows, key=lambda w: w['start'])
    if any(a['start']+a['seconds'] > b['start'] for a, b in zip(ordered, ordered[1:])):
        raise ValueError('Passages overlap.')
    return windows


def mixcheck(planner, proposal_id, rows, slots, send, cancel, listen, say=lambda _: None,
             *, offer_keep=False):
    """Review a frozen change across disjoint passages. Advisory unless explicitly armed."""
    if type(offer_keep) is not bool:
        raise ValueError('Expected a boolean Keep option.')
    return _exclusive(slots, cancel, _check_windows, planner, proposal_id, _windows(rows),
                      slots, send, cancel, listen, say, offer_keep)


class _UnsafePair(ValueError):
    pass


def _check_windows(planner, proposal_id, rows, slots, send, cancel, listen, say, offer_keep):
    p, session = planner.take_preview(send, proposal_id)
    ctx = deepcopy(listening.context(send))
    _baseline(send, session, p)
    results, replays, digests = [], [], []
    report = dict(schema_version=1, run_id=p.run_id, proposal_id=p.proposal_id,
                  windows=results, captures=0, reviews=0, recommendation='leave unchanged',
                  keep_available=False)

    def capture(scoped, row, previous):
        # The original immutable setting governs every pair, even after render revisions.
        _active(p, cancel)
        window = listening.window(listening.context(scoped), None, False)
        local = replace(p, start_seconds=row['start'], duration_seconds=window['duration_seconds'])
        trial, result = capture_pair(local, session, scoped, cancel, say)
        result.pop('reviews')  # The entire set shares one review.
        results.append(result)
        report['captures'] += result['captures']
        if 'reason' in result:
            raise _UnsafePair(result['reason'])
        path = trial['pair'][0] / 'AB.wav'
        replays.append((path, _digest(path)))
        digests.append(_digest(trial['folder'] / 'clip.wav'))
        return trial

    try:
        trials = song_scout.window_trials(send, ctx, rows, session, cancel, capture)
    except _UnsafePair as exc:
        return dict(report, reason=str(exc))
    final = trials[-1]
    folder = trials[0]['folder']
    _baseline(send, session, p)
    _active(p, cancel)
    if listening.context(send)['time_selection'] != ctx['time_selection']:
        raise ValueError('Selection changed before section review.')
    review.declare(folder, len(trials))
    sources = review.prepare(folder, blind=True, count=len(trials))
    if [source.digest for source in sources] != digests:
        raise ValueError('Staged comparison changed.')
    guard = _Guard(final, p, sources, replays=replays, selection=ctx['time_selection'])
    guard.check_audio()
    _active(p, cancel)
    verdict = _compare(guard, send, cancel, listen)
    guard.before_keep(send, final['change'])
    _active(p, cancel)
    wins = losses = 0
    for trial, result, row in zip(trials, results, verdict.results):
        edited = ('first', 'second')[trial['edited']-1]
        choice = row['choice']
        if choice == edited and row['uncertainty'] == 'low':
            wins += 1
            result['recommendation'] = 'consider proposed setting'
        elif choice not in ('tie', edited):
            losses += 1
        result.update(row)
    report.update(wins=wins, losses=losses, reviews=len(comparison.STAGES))
    _active(p, cancel)
    if wins >= 2 and not losses:
        report['recommendation'] = 'consider global change'
        if offer_keep:
            if 'audition' in slots:
                raise ValueError('Another audition is active.')
            final.update(guard=guard, proposal_id=p.proposal_id, folder=folder,
                         summary='Original restored. Hear replays every comparison in order.')
            slots['audition'] = final
            report['keep_available'] = True
    elif wins:
        report['recommendation'] = 'consider only the winning passages'
    return report
