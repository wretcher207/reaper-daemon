"""Read-only project structure. Native project time is required for note evidence."""
from bisect import bisect_left
from collections import defaultdict
import json
import math
from pathlib import Path


def bindings(tracks, arg):
    """Resolve only explicitly supplied roles. Never infer an instrument from a track label."""
    root = Path(__file__).parent/'instruments'/'maps'
    maps = {p.stem: p for d in (root, root/'user') for p in d.glob('*.json')}
    result = {}
    for field in arg.split('|') if arg else ():
        name, _, key = field.strip().rpartition('=')
        matches = [t['guid'] for t in tracks if name.strip() in (t['guid'], t['name'])]
        key = key.strip()
        if len(matches) != 1 or matches[0] in result or key not in (*maps, 'drums'):
            raise ValueError('Use a unique track and a known map, such as Bass=umansky | Kit=drums.')
        result[matches[0]] = (dict(role='drums') if key == 'drums' else
                              json.loads(maps[key].read_text(encoding='utf-8-sig')))
    return result


def verified_take(send, item):
    reply = send('get_midi_notes', dict(target_track_guid=item['track_guid'], item_index=item['index'],
                 max_notes=4000, include_note_names=False, include_bars=True, project_time=True))
    if not reply.get('ok'):
        raise ValueError('MIDI read failed')
    data = reply['data']
    take = data['item']
    if (not item['guid'] or take.get('guid') != item['guid'] or
            data['track'].get('guid') != item['track_guid'] or
            take['start_seconds'] != item['position'] or take['length_seconds'] != item['length']):
        raise ValueError('Item identity or timing unavailable. Check the bridge version')
    if not math.isfinite(take['take_offset']) or type(take['loop_source']) is not bool:
        raise ValueError('Take mapping unavailable')
    if data['truncated'] or len(data['notes']) != data['note_count']:
        raise ValueError('Incomplete take')
    item.update(take_offset=take['take_offset'], loop_source=take['loop_source'])
    if take['loop_source'] and not take.get('single_pass'):
        raise ValueError('Loop iterations unresolved')
    return data['notes']


def _notes(send, item, mapping):
    raw = verified_take(send, item)
    switches = set(mapping.get('keyswitches', {}).values())
    switches.update((mapping.get('force_string') or {}).get('keys', {}).values())
    lo, hi = mapping.get('range', (0, 127))
    offset = None if mapping.get('pitch_offset_unverified') else mapping.get('pitch_offset')
    notes = []
    for n in raw:
        pitch = n['pitch']
        if n['muted'] or pitch in switches or not lo <= pitch <= hi:
            continue
        start, end = n['start_seconds'], n['end_seconds']
        qn, stop = n['start_qn'], n['end_qn']
        if not all(map(math.isfinite, (start, end, qn, stop))) or start >= end or qn >= stop:
            raise ValueError('Invalid project timing')
        left, right = item['position'], item['position']+item['length']
        if end <= left or start >= right:
            continue
        if start < left-1e-7 or end > right+1e-7:
            raise ValueError('Note crosses a trimmed item edge')
        notes.append(dict(index=n['index'], start=start, end=end, bar=n['bar'], qn=qn,
                          duration_qn=stop-qn, midi=pitch, channel=n['channel'],
                          sounding=pitch+offset if offset is not None else None))
    return notes


def _patterns(items):
    drums = {i['track_guid'] for i in items if i['role'] == 'drums'}
    bars = defaultdict(list)
    for item in items:
        for note in item.get('notes', ()):
            bars[item['track_guid'], note['bar']].append(note)
    seen, motifs, profiles = {}, [], []
    for (track, bar), notes in sorted(bars.items()):
        notes.sort(key=lambda n: (n['qn'], n['midi']))
        first = notes[0]
        intervals = [b['midi']-a['midi'] for a, b in zip(notes, notes[1:])]
        times = [round(n['qn']-first['qn'], 5) for n in notes]
        lengths = [round(n['duration_qn'], 5) for n in notes]
        profiles.append(dict(track_guid=track, bar=bar, start=first['start'], intervals=intervals,
                             onset_qn=times, duration_qn=lengths,
                             pitch_classes=[n['sounding'] % 12 if n['sounding'] is not None else None
                                            for n in notes]))
        if len(set(times)) < 3:
            continue
        # Drum note numbers select pieces. A shifted kit pattern is a different part.
        key = (track, first['midi'] if track in drums else None, tuple(intervals), tuple(times), tuple(lengths), tuple(n['channel'] for n in notes))
        if key in seen:
            prior = seen[key]
            motifs.append(dict(track_guid=track, bars=[prior['bar'], bar],
                               starts=[prior['start'], first['start']], notes=len(notes),
                               transpose=first['midi']-prior['midi']))
        else:
            seen[key] = first
    return profiles, motifs


def _relations(items):
    drums, bass, pitched = [], [], []
    for item in items:
        for n in item.get('notes', ()):
            if item['role'] == 'drums':
                drums.append(n['start'])
            if item['role'] == 'bass':
                bass.append(n['start'])
            if n['sounding'] is not None:
                pitched.append((n['start'], item['track_guid'], n['sounding'], n['end']))
    drums = sorted(set(drums))
    offsets, clashes = [], []
    for t in sorted(set(bass)):
        i = bisect_left(drums, t)
        near = drums[max(0, i-1):i+1]
        if near:
            delta = t-min(near, key=lambda d: abs(t-d))
            if abs(delta) <= .125:
                offsets.append(dict(bass_start=t, bass_minus_nearest_drum_ms=round(delta*1000, 2)))
    active = {}
    for t, track, pitch, end in sorted(pitched):
        for other in (pitch-1, pitch+1):
            prior = active.get(other)
            if prior and prior[0] != track and min(end, prior[1])-t >= .08:
                clashes.append(dict(start=t, tracks=[prior[0], track], pitches=[other, pitch]))
        active[pitch] = track, end
    return offsets, clashes


def structure(send, ctx, tracks_items, tempo, arg, cancel):
    maps = bindings(ctx['tracks'], arg)
    items, warnings, spans = [], [], []
    for track, row in tracks_items:
        if cancel.is_set():
            raise ValueError('Cancelled.')
        guid = track['guid']
        mapping = maps.get(guid, {})
        item = dict(track_guid=guid, track_name=track['name'], guid=row.get('guid'), index=row['index'],
                    position=row['position'], length=row['length'], role=mapping.get('role'),
                    source=row.get('source_state'), muted=row['muted'] or track.get('muted', False))
        items.append(item)
        if item['muted'] or item['length'] <= 0:
            continue
        spans.append((item['position'], item['position']+item['length']))
        if item['source'] != 'midi':
            continue
        try:
            item['notes'] = _notes(send, item, mapping)
            if not mapping or mapping.get('pitch_offset_unverified'):
                warnings.append(dict(track_guid=guid, index=item['index'], reason='Raw MIDI only'))
        except (ValueError, KeyError, TypeError) as exc:
            warnings.append(dict(track_guid=guid, index=item['index'], reason=str(exc)))
    bars, motifs = _patterns(items)
    offsets, clashes = _relations(items)
    gaps, cursor = [], 0
    for start, end in sorted(spans):
        if start > cursor:
            gaps.append([cursor, start])
        cursor = max(cursor, end)
    edges = {v for span in spans for v in span}
    for cue in ctx['markers']+ctx['regions']:
        edges.add(cue['start'])
        if 'end' in cue:
            edges.add(cue['end'])
    return dict(schema_version=1, project=ctx['project_name'], items=items, tempo=tempo,
                markers=ctx['markers'], regions=ctx['regions'], boundaries=sorted(edges),
                item_gaps=gaps, midi_bars=bars, motifs=motifs, possible_semitone_overlaps=clashes,
                midi_offsets=offsets, warnings=warnings, captures=0, seconds_heard=0)


def summary(report):
    text = [f"Found {len(report['items'])} items and {len(report['regions'])} regions."]
    if report['motifs']:
        motif = report['motifs'][0]
        a, b = motif['bars']
        name = next(i['track_name'] for i in report['items'] if i['track_guid'] == motif['track_guid'])
        text.append(f"{name} repeats a {motif['notes']}-note MIDI pattern in bars {a} and {b}"
                    + (f" shifted by {motif['transpose']:+d} semitones." if motif['transpose'] else '.'))
    elif report['item_gaps']:
        a, b = report['item_gaps'][0]
        text.append(f"No active items from {a:g} to {b:g} seconds.")
    elif report['boundaries']:
        text.append('Item or cue boundaries in seconds include ' +
                    ', '.join(f'{x:g}' for x in report['boundaries'][:6])+'.')
    if report['warnings']:
        text.append(f"{len(report['warnings'])} MIDI items have limited data, including "
                    f"{report['warnings'][0]['reason'].lower()}.")
    text.append('No audio played.')
    return ' '.join(text)
