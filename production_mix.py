"""Offline, read-only proposals. One planner owns one completed diagnosis."""
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import re
import time
import uuid

from console_audition import scan_gain
from console_listening import context, window
from production_review import parse_proposal


def _id():
    return uuid.uuid4().hex


def _db(label):
    if not isinstance(label, str) or not re.fullmatch(r'[+-]?[0-9]{1,4}(?:\.[0-9]{1,6})? *dB', label, re.I):
        raise ValueError('Unverified gain units.')
    return Decimal(label[:-2].strip())


@dataclass(frozen=True)
class Gain:
    """Trusted local mapping, never constructed from listener text."""
    track_guid: str
    track_name: str
    fx_guid: str
    fx_name: str
    fx_index: int
    parameter_index: int
    parameter_name: str
    fx_scope: str = 'track'

    def allowed(self):
        return (self.fx_scope == 'track' and
                all(isinstance(s, str) and s and s.isprintable() and s == s.strip() and '|' not in s
                    for s in (self.track_guid, self.track_name, self.fx_guid, self.fx_name)) and
                all(type(i) is int and i >= 0 for i in (self.fx_index, self.parameter_index)) and
                bool(re.fullmatch(r'Output Gain|Band [1-9][0-9]? Gain', self.parameter_name, re.I)))


@dataclass(frozen=True)
class Setting:
    target: Gain
    before: float
    original: str
    proposed_value: float
    proposed: str
    concern: str


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    run_id: str
    created_at: str
    expires: int
    stamp: tuple
    start_seconds: float
    duration_seconds: float
    goal: str
    max_db: float
    evidence_ids: tuple
    setting: Setting
    predicted_benefit: str
    schema_version: int = 1


def _read(send, cmd, **payload):
    reply = send(cmd, payload)
    if not reply.get('ok'):
        raise ValueError('Could not inspect control.')
    return reply['data']


def _identity(data, gain):
    tr = data['track']
    return tr['guid'] == gain.track_guid and tr['name'] == gain.track_name


def _settings(send, tracks, gain, limit):
    if not gain.allowed():
        return []
    rows = [t for t in tracks if t['guid'] == gain.track_guid or
            t['name'].casefold() == gain.track_name.casefold()]
    if len(rows) != 1 or rows[0]['muted'] is not False:
        return []
    row = rows[0]
    effects = [f for f in row['fx'] if f['scope'] == 'track' and
               (gain.fx_name.casefold() in f['name'].casefold() or f['guid'] == gain.fx_guid)]
    if len(effects) != 1:
        return []
    fx = effects[0]
    if (fx['enabled'] is not True or fx['offline'] is not False or
            not _identity({'track': row}, gain) or
            (fx['guid'], fx['name'], fx['index']) != (gain.fx_guid, gain.fx_name, gain.fx_index)):
        return []
    route = _read(send, 'get_track_routing', target_track_guid=gain.track_guid)
    if (route != row['routing'] or not _identity(route, gain) or
            route['automation_mode'] not in ('trim/read', 'read')):
        return []
    target, knob, probes = scan_gain(send, gain.track_name, gain.fx_name, gain.parameter_name)
    if target != asdict(gain):
        return []
    auto = _read(send, 'get_fx_param_automation', target_track_guid=gain.track_guid,
                 fx_guid=gain.fx_guid, param_index=gain.parameter_index)
    if (not _identity(auto, gain) or auto['envelope']['exists'] is not False or
            auto['automation_mode'] != route['automation_mode'] or
            any(auto['fx'][k] != fx[k] for k in ('guid', 'name', 'index', 'scope')) or
            any(auto['parameter'][k] != knob[k] for k in
                ('index', 'name', 'normalized_value', 'formatted_value'))):
        return []
    before, original = knob['normalized_value'], knob['formatted_value']
    if not isinstance(knob['labels'], list):
        return []
    if type(before) not in (int, float) or not 0 <= before <= 1:
        return []
    base = _db(original)
    labels = knob['labels']
    if len(labels) != len(probes):
        return []
    values = [_db(label) for label in labels]
    if any(b < a for a, b in zip(values, values[1:])):
        return []
    if any((v < before and db > base) or (v > before and db < base) or
           (v == before and db != base) for v, db in zip(probes, values)):
        return []
    options = []
    for direction, concern in [(-1, 'The instrument may lose definition.'),
                               (1, 'The increase may reduce headroom.')]:
        choices = [(abs(db-base), i) for i, db in enumerate(values)
                   if 0 < direction*(db-base) <= Decimal(str(limit)) and
                   values.count(db) == 1 and abs(probes[i]-before) >= 1e-6]
        if choices:
            _, i = min(choices)
            options.append(Setting(gain, before, original, probes[i], labels[i], concern))
    return options


class Planner:
    def __init__(self, session, report, mappings):
        """Bind a trusted local diagnosis at completion, before the session can advance."""
        if not session.state or report['restored'] is not True or not report['sources']:
            raise ValueError('A completed diagnosis is required.')
        self._session = deepcopy(session)
        self._report = deepcopy(report)
        self._mappings = tuple(dict.fromkeys(mappings))
        self.run_id = report.get('run_id') or _id()
        self._sources = {s.get('source_id') or _id(): s for s in self._report['sources']}
        if len(self._sources) != len(report['sources']):
            raise ValueError('Duplicate evidence.')
        self._pending = None

    def _check(self, send):
        ctx = context(send)
        session = deepcopy(self._session)  # sync updates its anchor even on rejection
        stamp, tracks = session.sync(send, ctx, continuing=True)
        if any(t['solo'] != 0 for t in tracks):
            raise ValueError('Clear solos before planning.')
        r = self._report
        for i, src in enumerate(self._sources.values()):
            spec = window(ctx, None, src['guid'] if i else False)
            if (spec['project'] != r['project'] or spec['start_seconds'] != r['start_seconds'] or
                    not 1 <= r['duration_seconds'] <= spec['duration_seconds']):
                raise ValueError('Diagnosis window changed.')
            spec['duration_seconds'] = r['duration_seconds']
            clip = session.get(spec)
            if (not clip or clip['sha256'] != src['sha256'] or clip['guid'] != src['guid'] or
                    (i and (not src['guid'] or spec['guid'] != src['guid'])) or
                    spec['name'] != src['name'] or
                    clip['scope'] != ('isolated_track' if i else 'master_output')):
                raise ValueError('Missing or changed evidence.')
        return stamp, tracks

    def plan(self, send, run_id, goal, max_db, nominate, *, cancel=None):
        """Return one immutable proposal or None. nominate receives only a JSON copy."""
        def check_cancel():
            if cancel is not None and cancel.is_set():
                raise ValueError('Planning cancelled.')

        self._pending = None
        check_cancel()
        if (run_id != self.run_id or not isinstance(goal, str) or not goal.strip() or
                not goal.isprintable() or len(goal) > 300 or type(max_db) not in (int, float)
                or not 0 < max_db <= 1.5):
            raise ValueError('Invalid diagnosis, goal or gain limit.')
        stamp, tracks = self._check(send)
        candidates, menu = {}, []
        for ref, src in list(self._sources.items())[1:]:
            for gain in self._mappings:
                if gain.track_guid != src['guid'] or len(menu) >= 8:
                    continue
                check_cancel()
                try:
                    choices = _settings(send, tracks, gain, max_db)
                except (KeyError, IndexError, ValueError, TypeError, AttributeError):
                    continue  # Incomplete or ambiguous scan is never a candidate.
                for setting in choices[:8-len(menu)]:
                    key = _id()
                    candidates[key] = setting, ref
                    menu.append(dict(candidate_id=key, evidence_id=ref, plugin=gain.fx_name,
                                     control=gain.parameter_name, original=setting.original,
                                     proposed=setting.proposed, concern=setting.concern))
        if not menu:
            return None
        evidence = {k: {field: s[field] for field in ('name', 'rms_dbfs', 'band_rms_dbfs',
                                                       'sample_peak_dbfs')} for k, s in self._sources.items()}
        r = self._report
        request = dict(schema_version=1, goal=goal, candidates=menu, evidence=evidence,
                       start_seconds=r['start_seconds'], duration_seconds=r['duration_seconds'])
        self._check(send)
        check_cancel()
        now = time.time()
        answer = parse_proposal(nominate(json.dumps(request, allow_nan=False)), candidates, evidence)
        check_cancel()
        if answer['candidate_id'] is None:
            return None
        setting, ref = candidates[answer['candidate_id']]
        if ref not in answer['evidence_ids']:
            raise ValueError('Missing evidence for the proposed track.')
        if self._pending is not None:
            raise ValueError('Another proposal is pending.')
        proposal = Proposal(_id(), run_id, datetime.fromtimestamp(now, timezone.utc).isoformat(),
                            int(now)+1800, stamp, r['start_seconds'], r['duration_seconds'],
                            goal, max_db, tuple(answer['evidence_ids']), setting, answer['reason'])
        self._pending = proposal
        try:
            validated = self.validate_proposal(send, proposal.proposal_id)
            check_cancel()
            return validated
        except Exception:
            self._pending = None
            raise

    def validate_proposal(self, send, proposal_id):
        p = self._pending
        if not p or p.proposal_id != proposal_id or time.time() >= p.expires:
            raise ValueError('Unknown or expired proposal.')
        stamp, tracks = self._check(send)
        try:
            current = _settings(send, tracks, p.setting.target, p.max_db)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ValueError('Incomplete parameter scan.') from exc
        if stamp != p.stamp or p.setting not in current:
            raise ValueError('The proposed control changed.')
        self._check(send)
        if time.time() >= p.expires:
            raise ValueError('Expired proposal.')
        return p

    def take_preview(self, send, proposal_id):
        """Consume a validated proposal once. Render revisions stay in a separate session."""
        proposal = self.validate_proposal(send, proposal_id)
        self._pending = None
        session = deepcopy(self._session)
        session.clips.clear()
        return proposal, session
