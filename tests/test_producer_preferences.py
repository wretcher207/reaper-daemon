"""Generated local profiles and recordings only."""
import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

import console_codex
import console_sidecar
import producer_preferences as taste


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(taste, 'DATABASE', tmp_path/'private'/'store.sqlite3')

    def command(text, **slots):
        return taste.execute(text, slots, Event())
    return command


def exported(run, owner='alex'):
    path = Path(run('export '+owner).removeprefix('Exported to '))
    return json.loads(path.read_text(encoding='utf8'))


def test_no_default_or_implicit_learning(run):
    baseline = taste.plan(target={'style': 'neutral'}, defaults={'feel': 'steady'})
    assert baseline == {'guidance': {'feel': 'steady'}, 'conflicts': []}
    assert run('plan alex') == 'No guidance.'
    assert 'No profile' in run('prefer alex feel | loose')
    assert not taste.DATABASE.exists()
    run('enable Wretcher')
    run('prefer Wretcher feel | loose')
    run('enable alex')
    for owner in (None, 'alex', 'other'):
        assert taste.plan(owner, defaults={'feel': 'steady'}) == baseline
    assert 'prefer loose' in run('plan Wretcher')
    run('disable Wretcher')
    assert taste.plan('Wretcher', defaults={'feel': 'steady'}) == baseline
    with pytest.raises(ValueError):
        run('prefer Wretcher feel | tight')
    assert 'loose' in run('show Wretcher')
    run('enable Wretcher')
    assert 'loose' in run('plan Wretcher')


def test_scoped_rejection_and_priority(run):
    run('enable alex')
    run('prefer alex tone | warm')
    scope = 'project=a style=metal instrument=bass task=mix context=verse'
    run(f'reject alex tone {scope} | woolly lows')
    assert run('plan alex '+scope) == 'tone = reject woolly lows'
    assert run('plan alex '+scope+' | {"tone":"bright"}') == 'tone = bright'
    for word in scope.split():
        assert run('plan alex '+scope.replace(word,'')) == 'tone = prefer warm'
    assert run('plan alex '+scope.replace('project=a','project=b')) == 'tone = prefer warm'
    for arg in ('proj=a', 'project=a project=b', 'project='):
        with pytest.raises(ValueError):
            run(f'prefer alex tone {arg} | bad')
    assert len(exported(run)['feedback']) == 2


def test_history_exceptions_withdrawal_and_owned_removal(run):
    run('enable alex')
    run('enable lee')
    run('prefer alex fill | sparse | {"alternatives":["busy"],"exceptions":[{"context":"end"}],"confidence":0.9}')
    old = exported(run)['feedback'][0]
    ident = old['decision_id']
    run(f'correct alex {ident} | very sparse')
    prior, new = exported(run)['feedback']
    assert prior['superseded_by'] == new['decision_id']
    for field in ('exceptions', 'confidence', 'alternatives', 'scope', 'consent_scope'):
        assert new[field] == old[field]
    assert run('plan alex context=mid') == 'fill = prefer very sparse'
    assert run('plan alex context=end') == run('plan alex') == 'No guidance.'
    ident = new['decision_id']
    for action in ('withdraw', 'remove', 'correct'):
        with pytest.raises(ValueError):
            run(f'{action} lee {ident}' + (' | edit' if action == 'correct' else ''))
    assert not exported(run, 'lee')['feedback']
    run(f'withdraw alex {ident}')
    assert run('plan alex context=mid') == 'No guidance.'
    run(f'remove alex {ident}')
    assert run('plan alex context=mid') == 'No guidance.'
    run('disable alex')
    run('erase alex confirm')
    assert 'No profile' in run('show alex')
    run('enable alex')
    assert not exported(run)['feedback']
    assert 'enabled' in run('show lee')


def test_conflicts_do_not_become_votes(run):
    run('enable alex')
    for action in ('prefer','reject','prefer'):
        run(f'{action} alex fills | dense')
    assert taste.plan('alex', defaults={'fills':'busy'}) == dict(guidance={}, conflicts=['fills'])
    assert run('plan alex | {"fills":"none"}') == 'fills = none'
    run('prefer alex fills project=b | sparse')
    assert run('plan alex project=b') == 'fills = prefer sparse'


def test_structure_observations(run):
    run('enable alex')
    report = dict(project='Test A', regions=[dict(name='A', start=0)], warnings=[dict(track_guid='raw')],
                  items=[dict(track_guid=g, role=r) for g,r in
                         [('mapped','guitar'), ('kit','drums'), ('raw','bass')]],
                  midi_bars=[dict(track_guid=g, intervals=[2,-1], onset_qn=[0,0,1])
                             for g in ('mapped','kit','raw')])
    with pytest.raises(ValueError):
        run('my-structure alex a | Other', structure=report)
    for song in ('a','a','b'):
        run(f'my-structure alex {song} | Test A | Drop D', structure=report)
    result = run('catalog alex')
    assert 'Drop D (2 songs) a, b' in result and '4 intervals' in result
    assert '2.0 onsets' in result and 'form A' in result
    assert run('plan alex') == 'No guidance.'
    data = exported(run)
    assert not data['feedback'] and len(data['catalog']) == 2
    run('remove alex '+data['catalog'][0]['id'])
    assert 'Drop D (1 song) b' in run('catalog alex')


def test_selected_indexed_recording(run, tmp_path, monkeypatch):
    np = pytest.importorskip('numpy')
    sf = pytest.importorskip('soundfile')
    import reference_library as lib
    monkeypatch.setattr(lib, 'DATABASE', tmp_path/'index.sqlite3')
    path = tmp_path/'generated.wav'
    x = np.sin(2*np.pi*440*np.arange(64000)/32000)*.2
    sf.write(path, np.column_stack((x,x)), 32000)
    lib.index([path], Event())
    run('enable alex')
    run(f'my-audio alex a | {path}')
    with pytest.raises(ValueError):
        run(f'my-audio alex b | {path}')
    assert '300-800 Hz' in run('catalog alex')
    data = exported(run)
    assert data['catalog'][0]['frames'] == 20
    assert 'generated.wav' not in str(data)
    path.write_bytes(b'changed')
    with pytest.raises(ValueError):
        run(f'my-audio alex a | {path}')
    assert run('plan alex') == 'No guidance.'


def test_console_stays_local(run, monkeypatch):
    history, lines = [], []
    import reaper_mcp
    external = Mock(side_effect=AssertionError)
    monkeypatch.setattr(reaper_mcp, '_send', external)
    monkeypatch.setattr(console_codex, 'exchange', external)
    monkeypatch.setattr(console_codex, 'answer', lines.append)
    monkeypatch.setattr(console_codex, 'emit', Mock())
    slots = {'audition': {'token': 'keep'}}
    for prompt in ('/taste', '/taste enable alex', '/taste prefer alex feel | loose', '/taste plan alex'):
        console_codex.turn([], prompt, history, Event(), slots)
    console_codex.turn([], '/taste show alex', history, Event())
    assert 'loose' in lines[-1] and 'feel = prefer loose' in lines
    assert not history and slots == {'audition': {'token': 'keep'}}
    sidecar = Mock(config={'provider':'claude'})
    assert not console_sidecar.ConsoleSidecar.send_now(sidecar, ' /TASTE show alex')['ok']
    sidecar._write_stdin.assert_not_called()
    external.assert_not_called()


def test_cancelled_and_malformed_operations(run):
    stop = Event()
    stop.set()
    with pytest.raises(InterruptedError):
        taste.execute('enable alex', {}, stop)
    with pytest.raises(ValueError):
        run('enable alex extra')
    assert not taste.DATABASE.exists()
    run('enable alex')
    for extra in ('{"confidence":true}', '{"exceptions":[{}]}', '{"exceptions":[{"typo":"end"}]}'):
        with pytest.raises(ValueError):
            run('prefer alex fill | loose | '+extra)
    with pytest.raises(InterruptedError):
        taste.execute('prefer alex feel | busy', {}, stop)
    assert not exported(run)['feedback']
