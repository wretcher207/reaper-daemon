"""Local drum directions from a named region of the last /structure snapshot."""
import math
from pathlib import Path
import re
import sys
from uuid import uuid4

import drum_workshop as workshop
import songplan

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT/'console'/'production'/'directions'
sys.path.insert(0, str(ROOT/'skills'/'composing-workflow'))
from composer import history  # noqa: E402

ROLES = {'continuation': 'fresh', 'contrast': 'contrast', 'wildcard': 'wildcard'}
HELP = """Run /structure first. Choose a named region and a drum instrument.
/directions Demo.rpp | Verse | 4 | drums=monarch-drums | build | hit | rest
Use 2 to 16 bars in steady 4/4. Choose build, hold or thin.
Choose hit or rest for the first and last beat.
/directions feedback wildcard revise new | Give the ending more room"""


def _brief(arg, snapshot):
    fields = [s.strip() for s in arg.split('|')]
    if len(fields) != 7:
        raise ValueError(HELP)
    project, region, length, part, goal, entry, exit_beat = fields
    if not snapshot or not project or snapshot['project'] != project:
        raise ValueError('Run /structure and use the exact cached project name.')
    regions = [r for r in snapshot['regions'] if r['name'] == region and region]
    if len(regions) != 1:
        raise ValueError('Choose one uniquely named region from /structure.')
    start, end = regions[0]['start'], regions[0]['end']
    tempo = snapshot['tempo']
    base = tempo.get('at_start') or {}
    markers = tempo.get('markers', [])
    if ((base.get('numerator'), base.get('denominator')) != (4, 4)
            or tempo.get('count') != len(markers) or len(markers) > 1
            or markers and markers[0].get('time') != 0):
        raise ValueError('Directions currently support steady 4/4 with no tempo or meter changes.')
    bpm = base.get('bpm')
    if type(bpm) not in (float, int) or not 40 <= bpm <= 320 or bpm != int(bpm):
        raise ValueError('Choose a whole tempo from 40 to 320 BPM.')
    if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end:
        raise ValueError('Check the region boundaries.')
    if not length.isdecimal() or not 2 <= int(length) <= 16:
        raise ValueError('Choose 2 to 16 bars.')
    if goal not in ('build', 'thin', 'hold') or {entry, exit_beat} - {'hit', 'rest'}:
        raise ValueError(HELP)
    instrument = part.removeprefix('drums=')
    library = songplan.inst.load_library(str(ROOT))
    kit = songplan.drum_map_for({'parts': {'drums': instrument}}, library)
    if not part.startswith('drums=') or not kit:
        raise ValueError('Choose one mapped drum instrument, such as drums=monarch-drums.')
    # Count occupied sixteenths, collapsing voices and chord stacks. No raw patterns leave here.
    occupied = {int((n['start']-start)*bpm/15 + 1e-7)
                for item in snapshot['items'] if not item['muted']
                for n in item.get('notes', []) if start <= n['start'] < end}
    if not occupied:
        raise ValueError('Choose a region with readable MIDI onsets in /structure.')
    density = len(occupied)/((end-start)*bpm/240)
    offbeat = sum(step % 4 != 0 for step in occupied) > len(occupied)/2
    return dict(project=project, region=region, start=start, end=end, bars=int(length),
                tempo=int(bpm), instrument=instrument, kit=kit, goal=goal, entry=entry,
                exit=exit_beat, offbeat=offbeat, onsets_per_bar=round(density, 2)), library


def _candidate(role, brief, cycle):
    dense = brief['onsets_per_bar'] >= 6
    count = brief['bars']
    goal = brief['goal']
    if role == 'continuation':
        premise = ('Keep the busy pulse moving with paired kicks.' if dense else
                   'Leave space around the riff with a kick on beat three.')
        if brief['offbeat']:
            premise = ('Use paired kicks to anticipate beat three.' if dense else
                       'Answer the offbeat pulse with a kick just before beat three.')
        hook = 'Check the snare on beats two and four of the first bar.'
    elif role == 'contrast':
        premise = ('Give the busy phrase some space with a half-time backbeat.' if dense else
                   'Push against the open phrase with offbeat kicks under a half-time snare.')
        hook = 'Check for exactly one snare on beat three in each bar.'
    else:
        premise = 'Let the kick drift across the bar line while the hats mark the beat.'
        hook = f'Check for kicks every {cycle} sixteenths from beat two until the last beat.'
    development = {'build': 'Double the hat rate halfway through.',
                   'thin': 'Halve the hat rate halfway through.',
                   'hold': 'Keep quarter-note hats throughout.'}[goal]
    intent = dict(premise=premise, development=development, exploration=hook)
    sections = []
    for i in range(count):
        if role == 'continuation':
            kick = {0, 8, 10 if i % 2 else 6} if dense else {0, 8}
            if brief['offbeat']:
                kick.discard(8)
                kick.add(7)
            snare = {4, 12}
        elif role == 'contrast':
            kick = {0, 10 if i % 2 else 6} if dense else {0, 2, 6, 10, 14 if i % 2 else 15}
            snare = {8}
        else:
            kick = {j for j in range(16) if (16*i+j-4) % cycle == 0}
            snare = {6, 14}
        fast = (goal == 'build' and i >= count//2) or (goal == 'thin' and i < count//2)
        hats = set(range(0, 16, 2 if fast else 4))
        lanes = {'kick': kick, 'snare': snare, 'hat_c': hats}
        for step, boundary in ((0, brief['entry'] if i == 0 else None),
                               (12, brief['exit'] if i == count-1 else None)):
            if boundary:
                for lane in lanes.values():
                    lane.difference_update(range(step, step+4))
                if boundary == 'hit':
                    kick.add(step)
        grid = {name: ''.join('X' if step in hits else '.' for step in range(16))
                for name, hits in lanes.items()}
        sections.append(dict(name=f'Bar {i+1}', bars=1, drums=dict(lanes=grid)))
    return dict(title=role.title(), tempo=brief['tempo'], meter='4/4',
                parts={'drums': brief['instrument']}, sections=sections), intent


def _check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError


def prepare(arg, snapshot, cancel):
    brief, library = _brief(arg, snapshot)
    _check_cancel(cancel)
    # Vary the wildcard if a recent song explicitly describes the same grouping.
    recent = history.recent() if history.required() else ''
    cycle = next((n for n in (3, 5, 7, 9) if not re.search(
        rf'\b{n}[- ](?:step|sixteenth)', recent, re.I)), 3)
    run = uuid4().hex
    folder = OUTPUT/run
    instruction = (f"{brief['goal']} with a {brief['entry']} on the first beat "
                   f"and a {brief['exit']} on the last beat.")
    workshop.prepare(dict(request_id=run, project_id=brief['project'], description=instruction,
                          tempo=brief['tempo'], bars=brief['bars'], map=brief['kit']), folder)
    plans = {}
    for role, name in ROLES.items():
        _check_cancel(cancel)
        sheet, intent = _candidate(role, brief, cycle)
        problems = songplan.check(sheet, str(ROOT), library)
        if problems:
            raise ValueError(' '.join(problems))
        source = f"@map {brief['kit']}\n"+songplan.drum_dsl(sheet)
        (folder/name/'candidate.dsl').write_text(source, encoding='utf8')
        workshop.write_json(folder/name/'intent.json', intent)
        workshop.write_json(folder/name/'sheet.json', sheet)
        preview = [' '.join(sec['drums']['lanes'][lane] for sec in sheet['sections'][:2])
                   for lane in ('kick', 'snare')]
        plans[role] = dict(preview=preview, fingerprint=songplan.fingerprint(sheet), intent=intent,
                           dsl_sha256=workshop.digest(source))
    report = workshop.evaluate(folder, score_only=True)
    _check_cancel(cancel)
    if not report['ok']:
        raise ValueError(' '.join(row['error'] for row in report['candidates'] if not row['valid']))
    evaluated = {row['candidate_id']: row['dsl_sha256'] for row in report['candidates']}
    for role, name in ROLES.items():
        if evaluated.get(name) != plans[role]['dsl_sha256']:
            raise ValueError('A score changed during evaluation.')
    for pair in report['comparisons']:
        if pair['same_backbone'] or pair['backbone_similarity'] >= .85:
            raise ValueError('Two directions have nearly identical kick and snare patterns.')
    result = dict(brief=brief, plans=plans, report=str(Path(report['report']).relative_to(folder)),
                  workspace=str(folder))
    workshop.write_json(folder/'directions.json', result)
    return result


def _feedback(arg, result):
    header, _, reason = arg.partition('|')
    words = header.split()
    if not result or len(words) != 4 or words[1] not in ROLES:
        raise ValueError('Generate directions first and choose continuation, contrast or wildcard.')
    _, role, usefulness, novelty = words
    folder = Path(result['workspace'])
    name = ROLES[role]
    report = workshop.read_json(workshop.local_file(folder, result['report']))
    row = next(r for r in report['candidates'] if r['candidate_id'] == name)
    if row['dsl_sha256'] != result['plans'][role]['dsl_sha256']:
        raise ValueError('The evaluated score changed. Generate directions again.')
    workshop.feedback(folder, dict(candidate_id=name, usefulness=usefulness, novelty=novelty,
                                   reason=reason.strip(), report=result['report']))
    return f'Saved feedback for the {role} plan. No song or preference changed.'


def execute(arg, slots, cancel):
    _check_cancel(cancel)
    snapshot = slots.get('structure')
    if not arg:
        if not snapshot:
            return HELP
        names = ', '.join(r['name'] for r in snapshot['regions'][:8] if r['name'])
        return HELP + f"\nCached project {snapshot['project']}. Regions include {names or 'no named regions'}."
    if 'audition' in slots:
        raise ValueError('Keep or Revert the current audition first.')
    if arg.startswith('feedback '):
        return _feedback(arg, slots.get('directions'))
    slots.pop('directions', None)
    result = prepare(arg, snapshot, cancel)
    slots['directions'] = result
    b = result['brief']
    lines = [f"{b['region']} at {b['tempo']} BPM in 4/4. {b['bars']} bars on {b['instrument']}. "
             f"First beat {b['entry']}, last beat {b['exit']}.",
             result['plans']['continuation']['intent']['development'],
             'First two bars below. Each X marks a hit on the sixteenth-note grid.']
    for role, plan in result['plans'].items():
        intent = plan['intent']
        lines.append(f"{role.title()} ({plan['fingerprint'][:10]}) {intent['premise']} {intent['exploration']}")
        lines.extend(['Kick  '+plan['preview'][0], 'Snare '+plan['preview'][1]])
    lines.append('Score plans only. No MIDI or audio created.')
    return '\n'.join(lines)
