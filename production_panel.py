"""Serial, isolated listening perspectives. No synthesis turn or edit authority."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
import subprocess
from pathlib import Path
import tempfile
from uuid import uuid4
import wave

import console_listening as listening
import production_review as review

DEFAULT = ('producer', 'listener')
ROLES = {
    'producer': ('pacing and changes in energy', ('momentum', 'hook')),
    'engineer': ('performance timing and recording defects', ('timing', 'distortion')),
    'mixer': ('balance and separation', ('balance', 'clarity')),
    'mastering': ('audible delivery risks and likely translation, without certifying delivery',
                  ('distortion', 'balance', 'clarity')),
    'musician': ('motif, groove and phrasing', ('hook', 'timing', 'momentum')),
    'listener': ('what holds your attention and what you remember, in everyday words',
                 ('momentum', 'hook', 'clarity')),
}
QUESTIONS = {
    'momentum': 'Does the passage lose your attention when you replay it with the lead-in?',
    'hook': 'Can you hum the main idea after one play without the preceding phrase?',
    'timing': 'Does the offset recur at the same beat in the next phrase?',
    'distortion': 'Is the rough sound also audible on the isolated track at the same instant?',
    'balance': 'Does the same part dominate at a lower playback level?',
    'clarity': 'Can you still pick out the main part when the other sounds enter?',
}
HELP = """Use /panel qc to inspect the last file scan without sending audio.
Type /panel qc review 2 for producer and listener perspectives.
For other roles, give the exact turn count and names, such as /panel qc review 2 engineer mixer.
Choose producer, engineer, mixer, mastering, musician or listener. Each role gets one turn."""


@dataclass(frozen=True)
class Clip:
    wav: bytes
    start: float


def _encode(samples, rate, start):
    import numpy as np
    import soundfile as sf
    if (not len(samples) or len(samples) > rate*8 or samples.shape[1] != 2
            or not np.isfinite(samples).all() or np.max(abs(samples)) < 1e-6):
        raise ValueError('No usable stereo excerpt.')
    data, rate = listening.preview_samples(samples, rate, False)
    buffer = io.BytesIO()
    sf.write(buffer, data, rate, format='WAV', subtype='PCM_16')
    return Clip(buffer.getvalue(), start)


def focus_clips(path, digest):
    """P03 replay, using only the master. Measurements and track labels stay local."""
    from production_focus import replay
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Focus report changed.')
    report = json.loads(raw)
    return [_encode(replay(path, digest, i)[0], report['sample_rate'], span['project_start_s'])
            for i, span in enumerate(report['spans'])]


def _qc_clips(path, report):
    import soundfile as sf
    from timeline_audio import _hash
    if not path or not report.get('excerpts') or _hash(path) != report['sha256']:
        raise ValueError('Run /qc file again to get verified excerpts.')
    clips = []
    with sf.SoundFile(path) as source:
        rate = source.samplerate
        for row in report['excerpts']:
            start, end = round(row['start']*rate), round(row['end']*rate)
            if not 0 <= start < end <= len(source) or end-start > 4*rate:
                raise ValueError('Invalid QC excerpt.')
            source.seek(start)
            clips.append(_encode(source.read(end-start, always_2d=True), rate, start/rate))
    if _hash(path) != report['sha256']:
        raise ValueError('Master changed during staging.')
    return clips


def _budget(roles, turns):
    if (type(turns) is not int or not 1 <= turns <= 6 or turns != len(roles)
            or any(not isinstance(role, str) or role not in ROLES for role in roles) or len(set(roles)) != turns):
        raise ValueError('Give one turn per distinct role. '+HELP)


def _question(role, sources):
    task, issues = ROLES[role]
    return (f'Your role is {role}. Consider only {task}. Allowed topics are {", ".join(issues)}. '
            'Describe only what you hear. Use exactly topic|concern|evidence or topic|clear|evidence '
            'for each detail. Concern means a problem is audible. Clear means that aspect works '
            'in that passage. Use a concrete sound as evidence. If unsure, use high uncertainty. '
            'No instructions, edits, guesses about causes or claims about the whole song.'
            + review.instructions(sources))


def _claims(verdict, role, clips):
    accepted, unsupported = [], []
    for row in verdict.results:
        index = row['source_index']
        ref = dict(role=role, source_index=index)
        if not row['observations']:
            unsupported.append(dict(ref, reason='audio unavailable'))
        for obs in row['observations']:
            parts = [s.strip() for s in obs['detail'].split('|')]
            if (len(parts) != 3 or parts[0] not in ROLES[role][1]
                    or parts[1] not in ('concern', 'clear') or not parts[2]):
                unsupported.append(dict(ref, reason='outside role or invalid claim'))
                continue
            topic, stance, evidence = parts
            claim = dict(ref, topic=topic, stance=stance, evidence=evidence,
                         uncertainty=row['uncertainty'], start=clips[index].start+obs['start_s'],
                         end=clips[index].start+obs['end_s'])
            if row['uncertainty'] == 'high':
                unsupported.append(dict(claim, reason='high uncertainty'))
            else:
                accepted.append(claim)
    return accepted, unsupported


def reduce_claims(claims):
    """Compare only common half-open spans within one source and topic."""
    groups = dict(agreement=[], disagreement=[], single=[])
    for index, topic in sorted({(c['source_index'], c['topic']) for c in claims}):
        rows = [c for c in claims if (c['source_index'], c['topic']) == (index, topic)]
        edges = sorted({t for c in rows for t in (c['start'], c['end'])})
        for start, end in zip(edges, edges[1:]):
            active = [c for c in rows if c['start'] <= start and end <= c['end']]
            if not active:
                continue
            kind = 'single'
            if len({c['role'] for c in active}) > 1:
                kind = 'agreement' if len({c['stance'] for c in active}) == 1 else 'disagreement'
            groups[kind].append(dict(source_index=index, topic=topic, start=start, end=end, claims=active))
    ordered = groups['disagreement'] + groups['agreement'] + groups['single']
    target = next((g for g in ordered if any(c['stance'] == 'concern' for c in g['claims'])),
                  ordered[0] if ordered else None)
    groups['focus'] = target
    groups['follow_up'] = QUESTIONS[target['topic']] if target else None
    return groups


def _save(folder, report):
    with tempfile.NamedTemporaryFile(dir=folder, mode='w', encoding='utf8', delete=False) as file:
        json.dump(report, file, allow_nan=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    Path(file.name).replace(folder/'panel.json')


def _stage(folder, clips, sources):
    for path, clip, src in zip(review.directories(folder, len(clips)), clips, sources):
        path.mkdir(exist_ok=True)
        (path/'clip.wav').write_bytes(clip.wav)
        (path/'clip.json').write_text(json.dumps(dict(sha256=src['sha256'], pair=False)), encoding='utf8')
    review.declare(folder, len(clips))
    try:
        return review.prepare(folder, count=len(clips))
    except (wave.Error, EOFError) as exc:
        raise ValueError('Invalid WAV evidence.') from exc


def run(clips, roles, turns, listen, cancel, *, model='simulated'):
    clips, roles = tuple(clips), tuple(roles)
    _budget(roles, turns)
    if not callable(listen) or not 1 <= len(clips) <= 4:
        raise ValueError('Choose one to four verified excerpts and a listener.')
    sources = []
    for clip in clips:
        if (not isinstance(clip.wav, bytes) or len(clip.wav) > 2500000
                or not math.isfinite(clip.start) or clip.start < 0):
            raise ValueError('Invalid excerpt.')
        sources.append(dict(sha256=hashlib.sha256(clip.wav).hexdigest(), start=clip.start))
    run_id = uuid4().hex
    folder = listening.ROOT.parent/'production'/'runs'/run_id
    report = dict(schema_version=1, run_id=run_id, mode='panel', model=model,
                  created_at=datetime.now(timezone.utc).isoformat(), roles=list(roles), budget=turns,
                  attempts=0, state='reviewing', sources=sources, reviews=[], unsupported=[],
                  edits=0, captures=0, report=str(folder/'panel.json'),
                  caveat='These perspectives share a model. Agreement is correlated and grants no edit permission.')
    claims = []
    listening.ROOT.mkdir(parents=True, exist_ok=True)
    for role in roles:
        if cancel.is_set():
            break
        with tempfile.TemporaryDirectory(dir=listening.ROOT) as tmp:
            root = Path(tmp)
            staged = _stage(root, clips, sources)
            for src, item in zip(sources, staged):
                src['duration'] = item.duration
            if cancel.is_set():
                break
            question = _question(role, staged)
            turn = dict(role=role, turn_id=uuid4().hex, state='dispatched',
                        prompt_sha256=hashlib.sha256(question.encode()).hexdigest(),
                        tickets=[hashlib.sha256(s.ticket.encode()).hexdigest() for s in staged])
            report['reviews'].append(turn)
            report['attempts'] += 1
            folder.mkdir(parents=True, exist_ok=True)
            _save(folder, report)
            try:
                raw = listen(root, question, cancel)
                if cancel.is_set():
                    raise InterruptedError
                verdict = review.validate(raw, staged, allow_unavailable=True)
                accepted, rejected = _claims(verdict, role, clips)
                claims.extend(accepted)
                report['unsupported'].extend(rejected)
                turn.update(state='partial' if rejected else 'complete', claims=accepted,
                            verified_indices=list(range(len(staged))))
            except InterruptedError:
                turn['state'] = 'cancelled'
                break
            except (ValueError, OSError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError):
                turn['state'] = 'failed'
                report['unsupported'].append(dict(role=role, reason='turn or evidence verification failed'))
            _save(folder, report)
    if cancel.is_set() or any(r['state'] == 'cancelled' for r in report['reviews']):
        report['state'] = 'cancelled'
    elif report['unsupported']:
        report['state'] = 'partial' if claims else 'unavailable'
    else:
        report['state'] = 'complete'
    report.update(reduce_claims(claims))
    folder.mkdir(parents=True, exist_ok=True)
    _save(folder, report)
    return report


def summary(report):
    target = report['focus']
    covered = sum(bool(r.get('claims')) for r in report['reviews'])
    status = (f"Panel {report['state']} with evidence from {covered} of {report['budget']} roles "
              f"and {report['attempts']} turns used.")
    if not target:
        return [status, 'No supported observations. Use /panel results for details.']
    label = ('Disagreement' if target in report['disagreement'] else
             'Agreement' if target in report['agreement'] else 'One perspective')
    stances = ', '.join(dict.fromkeys(f"{c['role']} ({c['stance']})" for c in target['claims']))
    location = f"{target['start']:.3f} to {target['end']:.3f}s"
    return [status, f"{label} on {target['topic']} at {location} from {stances}.",
            report['follow_up'] + f"  [/qc play {target['source_index']+1} | /panel results]"]


def details(report):
    covered = [r['role'] for r in report['reviews'] if r.get('claims')]
    lines = [f"Panel {report['state']}. {report['attempts']} of {report['budget']} turns used. "
             f"Evidence from {', '.join(covered) or 'no reviewers'}.", report['caveat']]
    for key, label in [('disagreement','Disagreement'), ('agreement','Agreement'), ('single','One perspective')]:
        for group in report[key][:3]:
            claims = ' / '.join(f"{c['role']} ({c['stance']}) {c['evidence']}" for c in group['claims'])
            lines.append(f"{label} on {group['topic']} from {group['start']:.3f} to {group['end']:.3f}s. {claims}")
    for item in report['unsupported'][:6]:
        lines.append(f"Unsupported from {item['role']} ({item['reason']}).")
    if report['follow_up']:
        lines.append(report['follow_up'])
    lines.append(f"Full report saved in {report['report']}")
    return lines


def handle(arg, slots, say, cancel, listen):
    if arg in ('', 'help'):
        say(HELP)
        return
    words = arg.split()
    if 'audition' in slots:
        raise ValueError('Keep or Revert the current audition first.')
    if words == ['results']:
        if 'panel' not in slots:
            raise ValueError('Run a panel review first.')
        for line in details(slots['panel']):
            say(line)
        return
    if words == ['qc']:
        path, report = slots.get('qc') or (None, {})
        if not path or not report.get('excerpts'):
            raise ValueError('Run /qc file first. The scan needs playable excerpts.')
        ranges = ', '.join(f"{c['start']:.3f} to {c['end']:.3f}s" for c in report['excerpts'])
        seconds = sum(c['end']-c['start'] for c in report['excerpts'])
        say(f'{path.name} at {ranges}. Each reviewer would receive {seconds:g}s. '
            'No renders, edits or audio sent. '+HELP)
        return
    if len(words) < 3 or words[:2] != ['qc', 'review'] or words[2] not in '1 2 3 4 5 6'.split():
        raise ValueError(HELP)
    roles = tuple(words[3:]) or DEFAULT
    turns = int(words[2])
    _budget(roles, turns)
    slots.pop('panel', None)
    clips = _qc_clips(*(slots.get('qc') or (None, {})))
    from console_codex import MODEL
    say(f"Up to {turns} turns with {len(clips)} excerpts each for {', '.join(roles)}. "
        "These perspectives share one model. No edits.")
    result = run(clips, roles, turns, listen, cancel, model=MODEL)
    slots['panel'] = result
    for line in summary(result):
        say(line)
