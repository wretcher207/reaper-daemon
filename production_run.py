"""Bounded P14 simulation using P04 proposals and P06 blind section checks.

There is no live sender, automatic retention, or replay of unfinished writes.
"""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import console_audition
import console_listening as listening
from listening_session import Session, snapshot
from production_mix import _settings
import production_trial as trial
import song_scout


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _atomic(path, data):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf8') as f:
        f.write(_json(data))
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def reconcile(root, host):
    """Read only. A stranded ownership record requires inspection, even on a matching knob."""
    _require(getattr(host, 'simulated', False) is True, 'Live mix runs are disabled.')
    lock = Path(root)/'active'
    if not lock.exists():
        return dict(state='idle')
    result = dict(state='recovery_required', identity_matches=False)
    try:
        key = lock.read_text(encoding='ascii')
        if len(key) == 32 and all(c in '0123456789abcdef' for c in key):
            log = json.loads((lock.parent/key/'run.json').read_text(encoding='utf8'))
            stamp, _ = snapshot(host)
            result.update(id=key, pending=log['pending'], last_state=log['state'],
                          identity_matches=list(stamp[:2]) == log['plan']['stamp'][:2])
    except (ValueError, OSError, KeyError, TypeError):
        pass
    return result


class _NoBenefit(ValueError):
    pass


class _Candidate:
    """P06 consumes a single setting with the last confirmed restored revision."""
    def __init__(self, proposal, session):
        self.proposal = proposal
        self.session = session

    def take_preview(self, send, key):
        p = self.proposal
        _require(p is not None and p.proposal_id == key, 'Consumed proposal.')
        self.proposal = None
        trial._baseline(send, self.session, p)
        return p, self.session


class Run:
    def __init__(self, planner, key, windows, host, root, *, candidates=2, previews=12,
                 turns=6, seconds=300, manual=False, verification=1, auto_keep=False):
        self.root = Path(root)
        _require(reconcile(self.root, host)['state'] == 'idle', 'Unresolved recovery journal.')
        _require(auto_keep is False and type(manual) is bool, 'Automatic Keep is disabled.')
        rows = trial._windows(windows)
        _require(all(type(v) is int for v in (candidates, previews, turns, seconds, verification))
                 and 1 <= candidates <= 2 and 2 <= len(rows) <= 3
                 and 2*candidates*len(rows) <= previews <= 12 and len(trial.comparison.STAGES)*candidates <= turns <= 6
                 and 1 <= seconds <= 900 and 0 <= verification <= 1
                 and (not manual or (candidates == 1 and verification == 1)),
                 'Invalid scope or insufficient worst-case budget.')
        _require(all(w in host.supported_windows for w in rows), 'Unsupported generated passage.')
        self.host, self.planner = host, planner
        p = planner.validate_proposal(host, key)
        stamp, tracks = snapshot(host)
        _require(stamp == p.stamp and stamp[:2] == ('offline', 'generated'),
                 'Expected a generated session.')
        options = _settings(host, tracks, p.setting.target, p.max_db)
        selected = [p.setting]+[s for s in options if s != p.setting]
        _require(p.setting in options and len(selected) >= candidates, 'Unavailable gain setting.')
        self.proposals = [p] + [replace(p, setting=s, proposal_id=uuid4().hex,
                                       predicted_benefit='Check the opposite direction.')
                                for s in selected[1:candidates]]
        self.ctx = deepcopy(listening.context(host))
        key = uuid4().hex
        self.path = self.root/key/'run.json'
        limits = dict(previews=previews, turns=turns, keeps=int(manual), rollbacks=int(manual),
                      verification=verification if manual else 0)
        self._plan = dict(id=key, mode='simulation', goal=p.goal, stamp=list(stamp),
                          control=asdict(p.setting.target), max_cumulative_db=p.max_db,
                          diagnosis_id=p.run_id, evidence_ids=list(p.evidence_ids),
                          required_previews=2*candidates*len(rows), required_turns=len(trial.comparison.STAGES)*candidates,
                          decision='producer Keep' if manual else 'recommendation only',
                          original=p.setting.original, before=p.setting.before,
                          settings=[dict(id=v.proposal_id, value=v.setting.proposed_value,
                                         display=v.setting.proposed) for v in self.proposals],
                          windows=rows, limits=limits, seconds=seconds, expires=p.expires,
                          diagnostic_captures=0, diagnostic_turns=0, automatic_keep=False,
                          preview_audio_seconds=2*candidates*sum(w['seconds'] for w in rows),
                          verification_seconds=rows[0]['seconds'] if manual else 0)
        self.log = dict(schema_version=1, created_at=_utc(), plan=self.plan(), state='planned',
                        counts=dict.fromkeys(limits, 0), pending=None, events=[], results=[])
        self.slots = {}
        self.originals = {}
        self.variants = {}
        self.repeated = False
        self.receipt = None
        self.path.parent.mkdir(parents=True)
        self._save()

    def plan(self):
        return deepcopy(self._plan)

    def _save(self):
        _atomic(self.path, self.log)

    def _finish(self, state):
        self.log['state'] = state
        if state != 'awaiting_decision':
            self.log['finished_at'] = _utc()
        self._save()
        if state not in ('recovery_required', 'awaiting_decision'):
            if self._lock.read_text(encoding='ascii') == self._plan['id']:
                self._lock.unlink()
        return deepcopy(self.log)

    def _check(self):
        _require(not self.cancel.is_set(), 'Mix run cancelled.')
        _require(time.monotonic() < self.deadline and time.time() < self._plan['expires'],
                 'Mix run expired.')

    def _intent(self, action, budget, **info):
        self._check()
        _require(self._lock.read_text(encoding='ascii') == self._plan['id'], 'Journal ownership lost.')
        if self.repeated:
            raise _NoBenefit('Preview repeats the baseline or an earlier candidate.')
        counts = self.log['counts']
        _require(counts[budget] < self._plan['limits'][budget], 'Budget exhausted.')
        counts[budget] += 1
        event = dict(action=action, at=_utc(), candidate=self.index, **info)
        self.log['events'].append(event)
        self.log['pending'] = event
        self._save()

    def _done(self, **info):
        self.log['pending'].update(completed_at=_utc(), **info)
        self.log['pending'] = None
        self._save()

    def _failed(self, exc):
        self.log['error'] = type(exc).__name__
        pending = self.log['pending']
        if self.receipt or (pending and pending['action'] != 'review'):
            state = 'recovery_required'
        elif self.cancel.is_set() or isinstance(exc, InterruptedError):
            state = 'cancelled'
        else:
            state = 'failed'
        self._finish(state)

    def _readback(self, kept=False):
        s = self.proposals[self.index].setting
        t = s.target
        target, knob, _ = console_audition.scan_gain(self.host, t.track_name, t.fx_name, t.parameter_name)
        expected = (s.proposed_value, s.proposed) if kept else (s.before, s.original)
        _require(target == asdict(t) and (knob['normalized_value'], knob['formatted_value']) == expected,
                 'Unexpected plugin readback.')
        return knob['formatted_value']

    def _send(self, cmd, payload, **kwargs):
        if cmd in ('get_context', 'get_mix_snapshot', 'get_items', 'get_fx_parameters',
                   'get_capture_preflight', 'get_track_routing', 'get_fx_param_automation'):
            return self.host(cmd, payload, **kwargs)
        _require(cmd in ('capture_track_audio', 'audition_change', 'keep_audition'),
                 'Action outside the mix plan.')
        keep = cmd == 'keep_audition'
        final = bool(self.receipt)
        cost = 'keeps' if keep else ('verification' if final else 'previews')
        setting = self.proposals[self.index].setting
        if not keep:
            window = dict(start=payload['start_seconds'], seconds=payload['duration_seconds'])
            _require(window in self._plan['windows'] and (not final or window == self._plan['windows'][0])
                     and payload.get('target_track_name') == 'master' and not payload.get('target_track_guid'),
                     'Capture outside the approved plan.')
        if cmd != 'capture_track_audio':
            _require(payload['target'] == self._plan['control'] and payload['before'] == setting.before
                     and payload['proposed_value'] == setting.proposed_value,
                     'Control outside the approved plan.')
        self._intent(cmd, cost, expected_revision=payload['expected_revision'],
                     start=payload.get('start_seconds'), seconds=payload.get('duration_seconds'))
        reply = self.host(cmd, payload, **kwargs)
        _require(reply.get('ok') is True, 'Unverified dispatch.')
        data = reply['data']
        if keep:
            self.receipt = data['receipt']
            _require(self.receipt, 'No unique change receipt.')
            stamp, _ = snapshot(self.host)
            _require(stamp[:2] == self.proposals[0].stamp[:2], 'Project changed during Keep.')
            self._done(receipt=self.receipt, value=data['value'], display=self._readback(True),
                       updated_revision=stamp[2])
        else:
            stamp, _ = snapshot(self.host)
            _require(data['restored'] and stamp[:2] == self.proposals[0].stamp[:2]
                     and data['revision_after'] == stamp[2] and not data['listening_media']['still_offline'],
                     'Restoration unverified.')
            display = self._readback(final)
            digest = trial._digest(Path(payload['output_file']))
            start = payload['start_seconds']
            if cmd == 'audition_change':
                if digest in (self.originals[start], self.variants.get(start)):
                    self.repeated = True
                self.variants[start] = digest
            elif not final:
                _require(self.originals.setdefault(start, digest) == digest, 'Master baseline changed.')
            self._done(sha256=digest, updated_revision=stamp[2], display=display)
        return reply

    def start(self, approval, cancel, listen):
        _require(self.log['state'] == 'planned' and _json(approval) == _json(self._plan),
                 'Expired or changed approval.')
        self.cancel = cancel
        self.deadline = time.monotonic()+self._plan['seconds']
        self._check()
        _require(callable(listen), 'A scripted reviewer is required.')
        self._lock = self.root/'active'
        with self._lock.open('x', encoding='ascii') as f:
            f.write(self._plan['id'])
            f.flush()
            os.fsync(f.fileno())
        try:
            self.log.update(state='approved', approved_at=_utc())
            self._save()
            initial, self.session = self.planner.take_preview(self.host, self.proposals[0].proposal_id)
            _require(initial == self.proposals[0], 'Stale diagnosis.')

            def review(folder, question, event):
                stages = trial.comparison.STAGES
                self._intent('review', 'turns', stage=stages[self.log['counts']['turns'] % len(stages)],
                             hashes=json.loads((folder/'sources.json').read_bytes()))
                response = listen(folder, question, event)
                self._done(response_sha256=hashlib.sha256(response.encode()).hexdigest(),
                           retrieved=[(d/'served').is_file() for d in
                                      trial.review.directories(folder, len(self._plan['windows']))])
                self._check()
                return response

            for self.index, proposal in enumerate(self.proposals):
                self._check()
                self.log['state'] = 'comparing'
                result = trial.mixcheck(_Candidate(proposal, self.session), proposal.proposal_id,
                                        self._plan['windows'], self.slots, self._send, cancel, review,
                                        offer_keep=bool(self._plan['limits']['keeps']))
                self.log['results'].append(result)
                trial._baseline(self.host, self.session, proposal)
                self._check()
                if result.get('wins') != len(self._plan['windows']):
                    self.slots.clear()
                    result['keep_available'] = False
                    result['recommendation'] = 'leave unchanged'
                    self.log['reason'] = result.get('reason', 'Not every protected passage improved.')
                    return self._finish('no_change')
                self._save()
            if 'audition' in self.slots:
                return self._finish('awaiting_decision')
            return self._finish('producer_choice' if len(self.proposals) > 1 else 'recommendation')
        except _NoBenefit as exc:
            self.log['reason'] = str(exc)
            return self._finish('no_change')
        except Exception as exc:
            self._failed(exc)
            raise

    def decline(self):
        _require(self.log['state'] == 'awaiting_decision', 'No pending decision.')
        self.slots.clear()
        self.log['producer_decision'] = 'decline'
        return self._finish('no_change')

    def keep(self, run_id, cancel):
        _require(self.log['state'] == 'awaiting_decision' and self._plan['id'] == run_id,
                 'No matching manual decision.')
        self.cancel = cancel
        try:
            self._check()
            p = self.proposals[0]
            token = self.slots['audition']['token']
            self.log.update(state='committing', producer_decision='keep')
            console_audition.handle('/keep', token, None, self.slots, lambda _: None, cancel, self._send)
            _require(self.receipt, 'Keep not confirmed.')
            self._check()
            _require(snapshot(self.host)[0] == p.stamp[:2]+(self.log['events'][-1]['updated_revision'],),
                     'Project changed before verification.')
            window = self._plan['windows'][0]
            scoped = song_scout.at(self._send, window, self.ctx)
            clip = listening.capture(scoped, None, False, None, lambda _: None, cancel,
                                     seconds=window['seconds'])
            self._check()
            meters = trial._measure(clip)
            self._check()
            self.log['verification'] = dict(sha256=clip['sha256'], measurements=meters,
                                            display=self._readback(True))
            if clip['sha256'] == self.variants[window['start']]:
                return self._finish('verified')
            stamp, _ = snapshot(self.host)
            _require(stamp[:2] == p.stamp[:2], 'Identity changed after Keep.')
            self._intent('rollback', 'rollbacks', receipt=self.receipt)
            self.host.rollback(self.receipt, stamp)
            restored = Session()
            restored.sync(self.host, listening.context(self.host))
            trial._baseline(self.host, restored, p)
            self._done(restored=p.setting.original)
            return self._finish('rolled_back')
        except Exception as exc:
            self._failed(exc)
            raise
