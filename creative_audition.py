"""P12 offline controller. Requires a simulated studio, never a live bridge sender."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import secrets
from uuid import uuid4

from creative_candidates import ROOT, ROLES
import drum_workshop as workshop
import songplan

RATE = 32000
TAIL = RATE // 2
SEED = 101


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check(cancel):
    if cancel.is_set():
        raise InterruptedError


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(sheet, brief, library):
    require(sheet.get('meter') == '4/4' and sheet.get('tempo') == brief['tempo']
            and sheet.get('parts') == {'drums': brief['instrument']}
            and set(sheet) == {'title', 'tempo', 'meter', 'parts', 'sections'}
            and len(sheet['sections']) == brief['bars'], 'Incompatible drum sheet.')
    for i, section in enumerate(sheet['sections']):
        require(set(section) == {'name', 'bars', 'drums'} and section['bars'] == 1
                and set(section['drums']) == {'lanes'}, 'Expected one drum grid per bar.')
        lanes = section['drums']['lanes']
        require(set(lanes) == {'kick', 'snare', 'hat_c'}, 'Unsupported articulation.')
        for lane, cells in lanes.items():
            require(len(cells) == 16 and not set(cells) - {'.', 'X'}, 'Invalid sixteenth grid.')
            for at_edge, edge, beat in ((i == 0, brief['entry'], cells[:4]),
                                        (i == brief['bars']-1, brief['exit'], cells[-4:])):
                if at_edge:
                    want = 'X...' if edge == 'hit' and lane == 'kick' else '....'
                    require(beat == want, 'The entry or exit changed.')
    problems = songplan.check(sheet, str(ROOT), library)
    require(not problems, ' '.join(problems))
    source = f"@map {brief['kit']}\n"+songplan.drum_dsl(sheet)
    parsed = workshop.parse(source)
    require(not workshop.groovekit.unmapped_lanes(parsed), 'The kit lacks an articulation.')
    return source, parsed


def verify_rows(rows, ppq, bars, kit):
    pitches = set(workshop.groovekit.load_maps()[kit].values())
    notes = []
    for i, row in enumerate(rows):
        require(all(type(row.get(k)) is int for k in ('tick','dur','vel','pitch'))
                and 0 <= row['tick'] < row['tick']+row['dur'] <= bars*4*ppq
                and row['pitch'] in pitches and 1 <= row['vel'] <= 127, 'Invalid drum note.')
        notes.append(dict(index=i, pitch=row['pitch'], ppq=row['tick'], velocity=row['vel']))
    require(notes and not workshop.violations(notes, {}), 'Drum velocity check failed.')


def matched(folder, clips, cancel):
    import numpy as np
    import soundfile as sf
    from tools.listening_test import loudness
    folder.mkdir()
    levels = []
    for samples in clips:
        check(cancel)
        levels.append(loudness(samples, RATE))
    target = min(min(levels), *(level-1-20*np.log10(np.abs(x).max())
                                for x, level in zip(clips, levels)))
    files, measured = [], []
    for i, (samples, level) in enumerate(zip(clips, levels), 1):
        check(cancel)
        path = folder/f'{i}.wav'
        sf.write(path, samples * 10**((target-level)/20), RATE, subtype='PCM_24')
        signal, rate = sf.read(path)
        require(signal.shape == samples.shape and rate == RATE, 'Preview dimensions changed.')
        measured.append(loudness(signal, RATE))
        files.append(path)
    require(max(measured)-min(measured) <= .1, 'Previews differ by more than 0.1 LU.')
    return files, levels, measured


class Comparison:
    """One approved three-way trial and at most one separately approved revision."""

    def __init__(self, result, host, *, source, template, routing):
        require(getattr(host, 'simulated', False) is True, 'Live candidate drafting is disabled.')
        self.host = host
        self.current = deepcopy(host.snapshot())
        require(source and self.current['active'] == source and self.current['stopped']
                and source in self.current['tabs'] and template and routing, 'Wrong source or transport.')
        self.source = source
        self.template, self.routing = template, routing
        self.result = deepcopy(result)
        self.brief = self.result['brief']
        require(self.brief.get('meter', '4/4') == '4/4', 'Only 4/4 is supported.')
        self.workspace = Path(result['workspace'])
        require(workshop.read_json(self.workspace/'directions.json') == self.result,
                'The completed directions changed.')
        self.folder = self.workspace/('trial-'+uuid4().hex)
        require(self.current['project'] == self.brief['project'], 'Wrong source project.')
        self.revision = None
        self.sheets = self._load()
        self.order = list(ROLES)
        secrets.SystemRandom().shuffle(self.order)
        self.captures = self.reviews = 0
        self.tracks, self.samples, self.presentations = {}, {}, []
        self.state = 'planned'
        self.folder.mkdir()
        self._save()

    def _load(self):
        library = songplan.inst.load_library(str(ROOT))
        entry = library.get(self.brief['instrument'], {})
        require(entry.get('role') == 'drums' and entry.get('chain') == self.template
                and not entry.get('rig') and 'needs-rig' not in entry.get('tags', [])
                and entry.get('maps', {}).get('drums') == self.brief['kit'],
                'A matching saved drum chain and map are required.')
        sheets, parsed = {}, []
        for role, name in ROLES.items():
            sheet = workshop.read_json(workshop.local_file(self.workspace, name+'/sheet.json'))
            plan = self.result['plans'][role]
            require(songplan.fingerprint(sheet) == plan['fingerprint'], 'Sheet fingerprint changed.')
            text, pattern = validate(sheet, self.brief, library)
            require(workshop.digest(text) == plan['dsl_sha256'], 'Evaluated score changed.')
            if self.revision and self.revision['role'] == role:
                sheet = self.revision['sheet']
                _, pattern = validate(sheet, self.brief, library)
            for other in parsed:
                require(workshop.compare(other, pattern)['backbone_similarity'] < .85,
                        'Directions overlap too closely.')
            parsed.append(pattern)
            sheets[role] = sheet
        return sheets

    def _save(self):
        path = self.folder/'trial.json'
        temp = self.folder/('trial-'+uuid4().hex+'.tmp')
        data = dict(schema_version=1, run_id=self.folder.name, mode='offline', state=self.state,
                    updated_at=datetime.now(timezone.utc).isoformat(), source=self.source,
                    template=self.template, routing=self.routing, captures=self.captures,
                    reviews=self.reviews, targets=self.tracks, presentations=self.presentations,
                    revision=self.revision, decision=getattr(self, 'decision', None),
                    approval=getattr(self, 'approval', None), pending=getattr(self, 'pending', None))
        workshop.write_json(temp, data)
        temp.replace(path)

    def _stable(self):
        require(self.host.snapshot() == self.current, 'Active tab or project state changed.')

    def request(self):
        require(self.state in ('planned', 'revision_planned'), 'No pending audition.')
        roles = [self.revision['role']] if self.revision else list(ROLES)
        return dict(run=self.folder.name, snapshot=deepcopy(self.current), template=self.template,
                    routing=self.routing, destination='new empty tab per sheet',
                    fingerprints=[songplan.fingerprint(self.sheets[r]) for r in roles],
                    captures=len(roles), reviews=1, rate=RATE, tail_frames=TAIL)

    def _after(self, opening=False):
        previous = self.current
        now = deepcopy(self.host.snapshot())
        require(now['stopped'] and now['source'] == previous['source']
                and now['session'] == previous['session'], 'Source or session changed.')
        if opening:
            require(now['active'] not in previous['tabs']
                    and now['tabs'] == previous['tabs']+[now['active']]
                    and self.host.empty(now['active']), 'No isolated empty tab.')
        else:
            require(now['active'] == previous['active'] != self.source
                    and now['tabs'] == previous['tabs'], 'Wrong draft tab.')
        self.current = now

    def _sound(self, tab):
        require(self.host.sound(tab) == (self.template, self.routing), 'Sound or routing mismatch.')

    def _draft(self, role, cancel):
        sheet = deepcopy(self.sheets[role])
        text = f"@map {self.brief['kit']}\n"+songplan.drum_dsl(sheet)
        expected, info = workshop.drum_notes(text, SEED)
        verify_rows(expected, info['ppq'], self.brief['bars'], self.brief['kit'])
        tab = None

        def send(command, payload, **kwargs):
            nonlocal tab
            check(cancel)
            self._stable()
            opening = command == 'new_project_tab'
            require((opening and tab is None) or (not opening and tab == self.current['active']
                    and command in {'set_tempo', 'set_tempo_marker', 'add_track',
                                    'add_fx_chain', 'add_region'}), 'Unexpected draft command.')
            self.pending = dict(role=role, action=command, tab=tab)
            self._save()
            reply = self.host.dispatch(deepcopy(self.current), command, payload)
            self._after(opening)
            require(reply.get('ok') is True, 'Partial draft. Inspect the isolated tab.')
            tab = self.current['active']
            return reply

        class Render:
            def render_groove(_, root, **kwargs):
                check(cancel)
                self._stable()
                require(tab == self.current['active'] != self.source, 'Missing draft tab.')
                self._sound(tab)
                self.pending = dict(role=role, action='drums', tab=tab)
                self._save()
                outcome = self.host.render_groove(root, expected=deepcopy(self.current), **kwargs)
                self._after()
                return outcome

        report = songplan.draft(songplan.approve(sheet), str(ROOT), send, seed=SEED, render=Render())
        require(report['ok'], 'Incomplete draft.')
        self._stable()
        self._sound(tab)
        ppq, rows = self.host.readback(tab)
        require(ppq == info['ppq'] and rows == expected, 'Drum readback changed.')
        verify_rows(rows, ppq, self.brief['bars'], self.brief['kit'])
        self.tracks[role] = dict(tab=tab, fingerprint=songplan.fingerprint(sheet),
                                 revision=self.current['revision'], ppq=ppq, rows=deepcopy(rows))
        self.pending = None
        self._save()

    def _capture(self, role, cancel):
        import numpy as np
        tab = self.tracks[role]['tab']
        self._stable()
        self._sound(tab)
        check(cancel)
        frames = round(self.brief['bars']*240*RATE/self.brief['tempo'])+TAIL
        self.captures += 1
        self.pending = dict(role=role, action='capture', tab=tab)
        self._save()
        signal = self.host.capture(deepcopy(self.current), frames, RATE)
        self._stable()
        self._sound(tab)
        check(cancel)
        require(signal.shape == (frames, 2) and np.isfinite(signal).all()
                and np.max(np.abs(signal[:-TAIL])) > 1e-5, 'Silent or invalid preview.')
        require(not any(np.array_equal(signal, other) for other in self.samples.values()),
                'Repeated capture. Check the active tab and routing.')
        self.samples[role] = signal.copy()
        self.tracks[role]['signal_sha256'] = hashlib.sha256(signal.tobytes()).hexdigest()
        self.pending = None
        self._save()

    def hear(self, approval, cancel):
        check(cancel)
        require(json.dumps(approval, sort_keys=True) == json.dumps(self.request(), sort_keys=True),
                'Approval or budget changed.')
        self._stable()
        if self.revision:
            require(workshop.read_json(self.folder/'revision.json') == self.revision['sheet'],
                    'Revision changed after planning.')
            self._verify_targets()
        require(self.sheets == self._load(), 'Stale plans.')
        roles = [self.revision['role']] if self.revision else list(ROLES)
        self.approval = deepcopy(approval)
        self.state = 'drafting'
        try:
            for role in roles:
                self._verify_targets()
                self._draft(role, cancel)
                self._capture(role, cancel)
            for role, samples in self.samples.items():
                require(hashlib.sha256(samples.tobytes()).hexdigest() == self.tracks[role]['signal_sha256'],
                        'Stored signal changed.')
            folder = self.folder/uuid4().hex
            files, original, measured = matched(folder, [self.samples[r] for r in self.order], cancel)
            check(cancel)
            self._verify_targets()
            self.presentations.append(dict(folder=folder.name, order=self.order[:], original=original,
                                           matched=measured, hashes=[digest(p) for p in files],
                                           tabs=[self.tracks[r]['tab'] for r in self.order],
                                           fingerprints=[self.tracks[r]['fingerprint'] for r in self.order]))
            self.state = 'ready'
            self._save()
            return files
        except Exception:
            self.state = 'recovery_required'
            self._save()
            raise

    def _verify_targets(self):
        self._stable()
        for target in self.tracks.values():
            tab = target['tab']
            self._sound(tab)
            require(self.host.readback(tab) == (target['ppq'], target['rows']), 'Drum part changed.')
        self._stable()

    def _files(self):
        require(self.state == 'ready', 'Comparison unavailable.')
        self._verify_targets()
        last = self.presentations[-1]
        paths = [self.folder/last['folder']/f'{i}.wav' for i in (1,2,3)]
        require([digest(p) for p in paths] == last['hashes'], 'Preview changed.')
        return paths

    def review(self, listener, cancel):
        files = self._files()
        check(cancel)
        require(not self.presentations[-1].get('review_dispatched'), 'Review already spent.')
        self.presentations[-1]['review_dispatched'] = True
        self.reviews += 1
        self._save()
        result = listener(files)
        check(cancel)
        self._files()
        self.presentations[-1]['review_completed'] = True
        self._save()
        return result

    def _role(self, index):
        require(type(index) is int and 1 <= index <= 3, 'Choose 1, 2 or 3.')
        return self.order[index-1]

    def revise(self, index, goal):
        self._files()
        role = self._role(index)
        require(not self.revision and goal in ('thin', 'build', 'hold'), 'One revision only.')
        sheet = deepcopy(self.sheets[role])
        bars = sheet['sections']
        for i, bar in enumerate(bars):
            fast = (goal == 'thin' and i < len(bars)//2) or (goal == 'build' and i >= len(bars)//2)
            cells = list('X.'*8 if fast else 'X...'*4)
            if i == 0:
                cells[:4] = '....'
            if i == len(bars)-1:
                cells[-4:] = '....'
            bar['drums']['lanes']['hat_c'] = ''.join(cells)
        require(sheet != self.sheets[role], 'Revision must change the score.')
        self.revision = dict(role=role, goal=goal, sheet=sheet, original=self.tracks[role])
        self.sheets[role] = sheet
        self.state = 'revision_planned'
        workshop.write_json(self.folder/'revision.json', sheet)
        self._save()
        return self.request()

    def select(self, index, reason):
        self._files()
        role = self._role(index)
        target = self.tracks[role]
        tab = target['tab']
        self._stable()
        self.decision = dict(tab=tab, fingerprint=target['fingerprint'], index=index,
                             reason=workshop.text_value(reason, 'reason'), scope='isolated tab')
        self.state = 'selected'
        self._save()
        return deepcopy(self.decision)
