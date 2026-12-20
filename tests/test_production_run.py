"""P14 generated controls only. No DAW, credentials or external listener."""
import json
from threading import Event

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('soundfile')
pytest.importorskip('scipy')

import console_audition
import console_listening as listening
import production_run as runs
from tools import listening_test
from tools.mix_check import ROWS, reviewer, setup
from tools.mix_run import Studio


class Cancel(Event):
    def wait(self, timeout=None):
        return self.is_set()


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(listening, 'ROOT', tmp_path/'audio')
    monkeypatch.setattr(listening_test, 'loudness', lambda x, rate: float(10*np.log10(np.mean(x*x))))
    monkeypatch.setattr(console_audition.secrets, 'randbelow', lambda n: 1)
    host = Studio()
    planner, key = setup(tmp_path, host)
    def plan(**opts):
        return runs.Run(planner, key, ROWS, host, tmp_path/'journal', **opts)
    return host, plan


def win(folder, question, cancel):
    return reviewer(folder, question, cancel, choices=('first',)*3)


def test_dry_plan_and_tie(scene):
    host, plan = scene
    run = plan()
    dry = run.plan()
    assert dry['goal'] and dry['control']['parameter_index'] == 3
    assert dry['limits']['previews'] == 12 and dry['limits']['turns'] == dry['required_turns'] == 6
    assert dry['limits']['keeps'] == 0 and not host.captures
    report = run.start(dry, Cancel(), lambda *args: reviewer(*args, choices=('first','first','tie')))
    assert report['state'] == 'no_change'
    assert report['counts']['previews'] == 6 and report['counts']['turns'] == 3
    assert not host.history and host.knob['normalized_value'] == .5
    with pytest.raises(ValueError):
        run.keep(dry['id'], Cancel())


def test_two_winners_never_ranked(scene):
    host, plan = scene
    run = plan()
    result = run.start(run.plan(), Cancel(), win)
    assert result['state'] == 'producer_choice'
    assert len(result['results']) == 2 and len(host.captures) == 12
    assert result['counts']['turns'] == 6
    assert [event['stage'] for event in result['events'] if event['action'] == 'review'] == [
        'detect', 'evaluate', 'prefer'] * 2
    assert [r['windows'][0]['proposed'] for r in result['results']] == ['-0.5 dB','0.5 dB']
    assert not host.history
    assert json.loads(run.path.read_text())['state'] == 'producer_choice'


@pytest.mark.parametrize('opts', [dict(previews=11),dict(turns=1),dict(turns=5),dict(seconds=0),
                                  dict(candidates=3),dict(candidates=True),dict(auto_keep=True),
                                  dict(manual=True, candidates=1, verification=0)])
def test_reject_underfunded_or_automatic(scene, opts):
    host, plan = scene
    with pytest.raises(ValueError):
        plan(**opts)
    assert not host.captures and not host.history


@pytest.mark.parametrize('regress', [True,False])
def test_manual_keep_and_final_verification(scene, regress):
    host, plan = scene
    run = plan(candidates=1, manual=True)
    dry = run.plan()
    result = run.start(dry, Cancel(), win)
    assert result['state'] == 'awaiting_decision' and not host.history
    with pytest.raises(ValueError):
        run.keep('wrong', Cancel())
    host.regression = regress
    result = run.keep(dry['id'], Cancel())
    assert result['state'] == ('rolled_back' if regress else 'verified')
    assert host.knob['normalized_value'] == (.5 if regress else .4875)
    assert len(host.history) == (0 if regress else 1)
    assert result['counts']['verification'] == 1
    assert result['counts']['keeps'] == 1
    assert result['counts']['rollbacks'] == int(regress)
    assert not result['pending']
    with pytest.raises(ValueError):
        run.keep(dry['id'], Cancel())


def test_stale_approval_and_session(scene):
    host, plan = scene
    run = plan()
    dry = run.plan()
    dry['windows'][0]['start'] = 99
    with pytest.raises(ValueError):
        run.start(dry, Cancel(), win)
    host.revision += 1
    with pytest.raises(ValueError):
        run.start(run.plan(), Cancel(), win)
    assert not host.captures


def test_cancel_after_first_review(scene):
    host, plan = scene
    run = plan()
    def stop(folder, question, cancel):
        answer = win(folder, question, cancel)
        cancel.set()
        return answer
    with pytest.raises(ValueError):
        run.start(run.plan(), Cancel(), stop)
    assert not host.history and len(host.captures) == 6
    assert json.loads(run.path.read_text())['state'] == 'cancelled'


@pytest.mark.parametrize('stage', ['before_write','during_preview','after_readback','before_ack','after_keep'])
def test_interruptions_block_restart(scene, stage):
    host, plan = scene
    run = plan(candidates=1, manual=True)
    host.interrupt = stage
    dry = run.plan()
    with pytest.raises(ValueError if stage == 'after_keep' else TimeoutError) as error:
        run.start(dry, Cancel(), win)
        run.keep(dry['id'], Cancel())
    if stage == 'after_keep':
        assert 'Keep timed out' in str(error.value) and len(host.history) == 1
    log = json.loads(run.path.read_text())
    assert log['state'] == 'recovery_required' and log['pending']
    assert runs.reconcile(run.root, host)['state'] == 'recovery_required'
    assert host.calls.count('audition_change') <= 3
    assert host.calls.count('keep_audition') <= 1
    assert not log['counts']['rollbacks']
    with pytest.raises(ValueError, match='recovery'):
        plan()


def test_no_effect_stops_before_review(scene):
    host, plan = scene
    samples = host.samples
    host.samples = lambda start, change: samples(start, False)
    run = plan()
    report = run.start(run.plan(), Cancel(), win)
    assert report['state'] == 'no_change' and report['counts']['turns'] == 0
    assert len(host.captures) == 2 and not host.history


def test_wall_clock_and_no_retry(scene, monkeypatch):
    host, plan = scene
    run = plan(seconds=1)
    now = [100.]
    monkeypatch.setattr(runs.time, 'monotonic', lambda: now[0])
    def expire(*args):
        answer = win(*args)
        now[0] += 2
        return answer
    with pytest.raises(ValueError, match='expired'):
        run.start(run.plan(), Cancel(), expire)
    assert len(host.captures) == 6 and not host.history


def test_lost_protected_window(scene):
    host, plan = scene
    run = plan()
    result = run.start(run.plan(), Cancel(),
                       lambda *a: reviewer(*a, choices=('first','second','first')))
    assert result['state'] == 'no_change' and result['results'][0]['losses'] == 1
    assert not host.history and len(host.captures) == 6


def test_decline(scene):
    host, plan = scene
    run = plan(candidates=1, manual=True)
    run.start(run.plan(), Cancel(), win)
    assert run.decline()['state'] == 'no_change'
    assert runs.reconcile(run.root, host)['state'] == 'idle'
    assert not host.history


def test_alien_undo_is_never_used(scene):
    host, plan = scene
    run = plan(candidates=1, manual=True)
    run.start(run.plan(), Cancel(), win)
    host.regression = True
    original = host.rollback
    def conflict(receipt, stamp):
        host.history.append(('unrelated', {}))
        original(receipt, stamp)
    host.rollback = conflict
    with pytest.raises(ValueError, match='exact change'):
        run.keep(run.plan()['id'], Cancel())
    assert host.history[-1][0] == 'unrelated'
    assert runs.reconcile(run.root, host)['state'] == 'recovery_required'


def test_changed_baseline_blocks_second_comparison(scene):
    host, plan = scene
    run = plan()
    def drift(*args):
        answer = win(*args)
        host.drums *= .98
        return answer
    with pytest.raises(ValueError, match='baseline changed'):
        run.start(run.plan(), Cancel(), drift)
    assert len(host.captures) == 7 and not host.history


def test_two_dry_plans_cannot_bypass_pending_keep(scene):
    host, plan = scene
    first, other = plan(candidates=1, manual=True), plan()
    first.start(first.plan(), Cancel(), win)
    with pytest.raises(FileExistsError):
        other.start(other.plan(), Cancel(), win)
    first.decline()
    assert not host.history


def test_interrupted_process_leaves_durable_intent(tmp_path):
    import subprocess
    import sys
    from tools.mix_run import Studio
    # Terminate only the isolated fixture child before Python can run cleanup.
    script = """
from tools.mix_run import *
import os, sys
from tools import listening_test
listening_test.loudness = lambda x, rate: -20
folder = Path(sys.argv[1])
listening.ROOT = folder/'audio'
class Child(Studio):
    def __call__(self, cmd, payload, **kwargs):
        if cmd == 'audition_change':
            os._exit(23)
        return super().__call__(cmd, payload, **kwargs)
host = Child()
run = Run(*setup(folder, host), ROWS, host, folder/'journal')
run.start(run.plan(), threading.Event(), reviewer)
"""
    child = subprocess.run([sys.executable, '-c', script, str(tmp_path)], timeout=40)
    assert child.returncode == 23
    current = runs.reconcile(tmp_path/'journal', Studio())
    assert current['state'] == 'recovery_required'
    assert current['pending']['action'] == 'audition_change'
    assert current['identity_matches']
