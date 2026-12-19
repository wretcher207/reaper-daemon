"""One proposal, two bounded master captures, one blind review. No live command."""
from copy import deepcopy
from dataclasses import asdict
import hashlib
import math
import time

import console_audition as audition
import console_listening as listening
from listening_session import snapshot
from production_mix import _settings
import production_review as review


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
    def __init__(self, trial, proposal, source):
        self.source = source
        self.proposal = proposal
        self.session = trial['session']
        self.change = deepcopy(trial['change'])
        self.path = trial['pair'][0] / 'AB.wav'
        self.digest = _digest(self.path)

    def check_audio(self):
        if _digest(self.path) != self.digest:
            raise ValueError('Audition recording changed.')

    def before_keep(self, send, change):
        self.check_audio()
        self.source.verify()
        if change != self.change:
            raise ValueError('Audition settings changed.')
        _baseline(send, self.session, self.proposal)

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
    if 'audition' in slots or slots.get('mix_busy'):
        raise ValueError('Another audition is active.')
    if cancel.is_set():
        raise ValueError('Trial cancelled.')
    slots['mix_busy'] = True
    try:
        return _run(planner, proposal_id, slots, send, cancel, listen, say)
    finally:
        slots.pop('mix_busy', None)


def _run(planner, proposal_id, slots, send, cancel, listen, say):
    p, session = planner.take_preview(send, proposal_id)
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
        return dict(result, reason='Sample peak near full scale or level shift above 1.5 LU.')
    sources = review.prepare(trial['folder'], blind=True, count=1)
    guard = _Guard(trial, p, sources[0])
    _active(p, cancel)
    raw = listen(trial['folder'], audition.QUESTION, cancel)
    _active(p, cancel)
    verdict = review.validate(raw, sources, blind=True)
    guard.before_keep(send, trial['change'])
    _active(p, cancel)
    row = verdict.results[0]
    edited = ('first', 'second')[trial['edited']-1]
    result.update(reviews=1, choice=row['choice'], uncertainty=row['uncertainty'],
                  observations=row['observations'])
    if row['choice'] == edited and row['uncertainty'] == 'low':
        result['recommendation'] = 'consider proposed setting'
    if 'audition' in slots:
        raise ValueError('Another audition is active.')
    trial.update(guard=guard, proposal_id=p.proposal_id)
    slots['audition'] = trial
    return result
