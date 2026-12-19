"""Offline planning from synthetic P07 summaries. No song history, MIDI or model."""
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

import console_codex
import console_listening
import console_sidecar
import creative_candidates as creative
import drum_workshop as workshop
import songplan

ARG = 'Demo.rpp | Verse | 4 | drums=monarch-drums | build | hit | rest'


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(creative, 'OUTPUT', tmp_path/'private')
    monkeypatch.setattr(creative.history, 'required', lambda: False)
    forbidden = Mock(side_effect=AssertionError)
    for module, attr in [(creative.history, 'recent'), (creative.history, 'append_song'),
                         (workshop.groovekit, 'build'), (workshop.smf, 'write_smf'),
                         (songplan, 'draft'), (console_codex, 'exchange')]:
        monkeypatch.setattr(module, attr, forbidden)
    load = songplan.inst.load_library
    monkeypatch.setattr(songplan.inst, 'load_library', lambda root: load(root, include_user=False))
    snapshot = dict(project='Demo.rpp', regions=[dict(name='Verse', start=2, end=5)],
                    tempo=dict(count=0, markers=[], at_start=dict(bpm=160, numerator=4, denominator=4)),
                    items=[dict(muted=False, notes=[dict(start=s, midi=61) for s in (1, 2, 2, 3, 4, 5)])])
    yield dict(structure=snapshot)
    forbidden.assert_not_called()


def invoke(scene, arg=ARG):
    output = []
    console_listening.handle('/directions '+arg, scene, output.append, Event(), Mock(side_effect=AssertionError))
    return output[0]


@pytest.mark.parametrize('entry,exit_beat', [('rest','rest'), ('hit','rest'), ('rest','hit'), ('hit','hit')])
@pytest.mark.parametrize('goal', ['build', 'hold', 'thin'])
def test_directions(scene, entry, exit_beat, goal):
    text = invoke(scene, ARG.replace('build | hit | rest', f'{goal} | {entry} | {exit_beat}'))
    result = scene['directions']
    folder = Path(result['workspace'])
    assert result['brief']['onsets_per_bar'] == 1.5
    report = workshop.read_json(folder/result['report'])
    assert report['score_only'] and report['ok'] and not report['audition_candidates']
    assert len(report['comparisons']) == 3 and not report['review_flags']
    assert not list(folder.rglob('*.mid'))
    assert not list(folder.rglob('*.wav'))
    assert len({p['fingerprint'] for p in result['plans'].values()}) == 3
    for role, name in creative.ROLES.items():
        request = workshop.read_json(folder/name/'request.json')
        assert not request['reference_access'] and 'references' not in request
        assert 'Verse' not in str(request) and 'notes' not in request['brief']
        sheet = workshop.read_json(folder/name/'sheet.json')
        assert sheet['tempo'] == 160 and sheet['meter'] == '4/4'
        assert sheet['parts'] == {'drums': 'monarch-drums'} and 'approval' not in sheet
        assert songplan.fingerprint(sheet) == result['plans'][role]['fingerprint']
        assert role.title() in text and songplan.fingerprint(sheet)[:10] in text
        lanes = [s['drums']['lanes'] for s in sheet['sections']]
        assert len(lanes) == 4
        for lane in ('kick', 'snare', 'hat_c'):
            assert lanes[0][lane][:4] == ('X...' if lane == 'kick' and entry == 'hit' else '....')
            assert lanes[-1][lane][-4:] == ('X...' if lane == 'kick' and exit_beat == 'hit' else '....')
        assert [bar['hat_c'].count('X') for bar in lanes[1:3]] == {
            'build': [4,8], 'hold': [4,4], 'thin': [8,4]}[goal]
        if role == 'continuation':
            assert lanes[0]['snare'] == '....X.......X...'
        elif role == 'contrast':
            assert all(bar['snare'] == '........X.......' for bar in lanes)
        else:
            kicks = ''.join(bar['kick'] for bar in lanes)
            assert [i for i in range(4, 60) if kicks[i] == 'X'] == list(range(4, 60, 3))


def test_dense_history_and_isolation(scene, monkeypatch):
    scene['structure']['items'][0]['notes'] = [dict(start=2+i*.1) for i in range(28)]
    monkeypatch.setattr(creative.history, 'required', lambda: True)
    recent = Mock(return_value='PRIVATE | riff=3-step motif')
    monkeypatch.setattr(creative.history, 'recent', recent)
    text = invoke(scene, ARG.replace('4 |', '2 |'))
    recent.assert_called_once_with()
    assert 'paired kicks' in text and 'every 5 sixteenths' in text
    kick, snare = scene['directions']['plans']['continuation']['preview']
    assert kick[7:9] == 'X.' and kick in text and snare in text
    for path in creative.OUTPUT.rglob('*.json'):
        assert 'PRIVATE' not in path.read_text(encoding='utf8')


@pytest.mark.parametrize('change', ['project', 'region', 'meter', 'tempo', 'markers', 'empty', 'kit', 'length', 'goal'])
def test_reject_early(scene, change):
    snap = scene['structure']
    tempo = snap['tempo']
    if change == 'project':
        snap['project'] = 'Other'
    if change == 'region':
        snap['regions'] *= 2
    if change == 'meter':
        tempo['at_start']['numerator'] = 7
    if change == 'tempo':
        tempo['at_start']['bpm'] = 132.5
    if change == 'markers':
        tempo.update(count=1, markers=[dict(time=2)])
    if change == 'empty':
        snap['items'][0]['muted'] = True
    arg = {'kit': ARG.replace('drums=monarch-drums','bass=nolly-bass'),
           'length': ARG.replace('4 |','17 |'), 'goal': ARG.replace('build','unknown')}.get(change, ARG)
    with pytest.raises(ValueError):
        invoke(scene, arg)
    assert not creative.OUTPUT.exists()


def test_duplicate_backbone_blocked(scene, monkeypatch):
    candidate = creative._candidate

    def duplicate(role, brief, cycle):
        sheet, intent = candidate('continuation', brief, cycle)
        sheet['title'] = role
        return sheet, intent

    monkeypatch.setattr(creative, '_candidate', duplicate)
    with pytest.raises(ValueError, match='identical'):
        invoke(scene)
    assert 'directions' not in scene and not list(creative.OUTPUT.rglob('directions.json'))


def test_feedback(scene):
    invoke(scene)
    feedback = 'feedback wildcard revise new | Keep more space'
    invoke(scene, feedback)
    output, = creative.OUTPUT.rglob('feedback-*.json')
    record = workshop.read_json(output)
    result = scene['directions']
    assert record['dsl_sha256'] == result['plans']['wildcard']['dsl_sha256']
    assert record['scope'] == 'request' and record['preference_promotion'].startswith('none')
    with pytest.raises(ValueError):
        invoke(scene, 'bad brief')
    with pytest.raises(ValueError):
        invoke(scene, feedback)


def test_console_local_cancel_and_audition(scene, monkeypatch):
    lines, history = [], []
    monkeypatch.setattr(console_codex, 'answer', lines.append)
    monkeypatch.setattr(console_codex, 'emit', Mock())
    console_codex.turn([], '/directions', history, Event())
    assert 'Run /structure' in lines[-1] and not creative.OUTPUT.exists()
    console_codex.turn([], '/directions '+ARG, history, Event(), scene)
    assert 'Wildcard' in lines[-1] and not history
    sidecar = Mock(config={'provider':'claude'})
    assert not console_sidecar.ConsoleSidecar.send_now(sidecar, '/directions '+ARG)['ok']
    sidecar._write_stdin.assert_not_called()
    scene['audition'] = {'token':'active'}
    with pytest.raises(ValueError, match='Revert'):
        invoke(scene)
    assert scene['audition']['token'] == 'active'
    stop = Event()
    stop.set()
    with pytest.raises(InterruptedError):
        creative.execute(ARG, scene, stop)
