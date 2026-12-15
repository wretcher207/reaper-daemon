"""Revision-guarded capture and reuse for a single live client."""
import hashlib
from pathlib import Path


def snapshot(send):
    """Return a consistent project and routing snapshot without transient meters."""
    tracks = []
    stamp = None
    while True:
        result = send('get_mix_snapshot', {'offset': len(tracks), 'limit': 64})
        if not result.get('ok'):
            raise ValueError(f"Snapshot unavailable. {result.get('error')}")
        data = result['data']
        current = (data.get('listening_session'), data.get('listening_project'),
                   data.get('project_state_change_count'))
        if None in current:
            raise ValueError('Reload the 3.27 bridge before listening.')
        if stamp and stamp != current:
            raise ValueError('The project changed during inspection.')
        stamp = current
        if any(data['transport'].get(k) for k in ('playing', 'paused', 'recording')):
            raise ValueError('Stop REAPER before listening.')
        for row in data['tracks']:
            tracks.append({k: v for k, v in row.items() if k != 'meters'})
        if not data['paging']['has_more']:
            break
        if not data['tracks']:
            raise ValueError('Incomplete routing snapshot.')
    return stamp, tracks


def media_stamp(send, ctx):
    """Detect changes to external audio even without a project edit."""
    media = []
    for track in ctx['tracks']:
        if not track['item_count']:
            continue
        reply = send('get_items', {'target_track_guid': track['guid']})
        if not reply.get('ok'):
            raise ValueError(f"Cannot inspect media on {track['name']}.")
        for item in reply['data']['items']:
            path = item.get('source_file')
            if path and item.get('source_state') != 'midi':
                stat = Path(path).stat()
                media.append((path, stat.st_size, stat.st_mtime_ns))
    return tuple(media)


class Session:
    def __init__(self):
        self.clips = {}
        self.state = None

    def sync(self, send, ctx, *, continuing=False):
        current = (snapshot(send), media_stamp(send, ctx))
        if current != self.state:
            self.clips.clear()
            self.state = current
            if continuing:
                raise ValueError('The project changed between captures. Start diagnosis again.')
        return current[0]

    def get(self, spec):
        key = (spec['guid'], spec['start_seconds'], spec['duration_seconds'])
        clip = self.clips.get(key)
        if clip and clip['spec'] == spec and clip['path'].is_file():
            if hashlib.sha256(clip['path'].read_bytes()).hexdigest() == clip['sha256']:
                return dict(clip, cached=True)
        return None

    def save(self, clip):
        spec = clip['spec']
        if len(self.clips) >= 16:
            self.clips.pop(next(iter(self.clips)))
        self.clips[(spec['guid'], spec['start_seconds'], spec['duration_seconds'])] = clip

    def render(self, send, command, payload, **kwargs):
        (stamp, tracks), media = self.state
        payload = dict(payload, listening=True, expected_revision=stamp[2], expected_project=stamp[1])
        reply = send(command, payload, **kwargs)
        after, observed = snapshot(send)
        if after[:2] != stamp[:2] or tracks != observed:
            self.clips.clear()
            raise ValueError('Project or routing changed during capture. Check selection, solos and FX.')
        if reply.get('ok'):
            data = reply['data']
            if not data.get('restored') or data.get('revision_after') != after[2]:
                raise ValueError('Could not confirm project restoration. Do not retry blindly.')
            if data['listening_media']['still_offline'] != 0:
                raise ValueError('Offline media. Discarding capture.')
            self.state = ((after, observed), media)
        return reply
