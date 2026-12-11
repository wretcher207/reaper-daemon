import pytest

from drumgen import goldenrule
from drumgen.catalog import load_maps
from drumgen.stamp import StampError, format_plan, plan_stamp

PPQ = 960
BAR = PPQ * 4
STEP = PPQ // 4
GM = load_maps()["GM Standard"]
KICK, SNARE, HAT, CHINA = GM["KICK_R"], GM["SNARE"], GM["HH_CLOSED_TIP"], GM["CHINA_R"]


def grid(first, bars, num=4, denom=4):
    out, pos = [], (first - 1) * BAR
    for i in range(bars):
        length = BAR * num // denom
        out.append({"bar": first + i, "ppq": pos, "end_ppq": pos + length,
                    "num": num, "denom": denom})
        pos += length
    return out


def take(spec):
    """spec: [(bar (1-based), step, pitch, velocity)] -> get_midi_notes rows."""
    rows = sorted(((b - 1) * BAR + s * STEP, p, v) for b, s, p, v in spec)
    return [{"index": i, "ppq": t, "end_ppq": t + 120, "pitch": p, "velocity": v,
             "channel": 9} for i, (t, p, v) in enumerate(rows)]


def base_take():
    spec = []
    for bar in (1, 2, 3, 4):
        for s, v in ((0, 104), (8, 101), (10, 107)):
            spec.append((bar, s, KICK, v + bar))
        for s, v in ((4, 110), (12, 113)):
            spec.append((bar, s, SNARE, v + bar))
        for s in range(0, 16, 2):
            spec.append((bar, s, HAT, 80 + s + bar))
    return take(spec)


def apply(notes, plan):
    """What the take holds after the bridge runs the plan."""
    gone = set(plan["delete"])
    rows = [dict(n) for n in notes if n["index"] not in gone]
    rows += [dict(n, index=-1) for n in plan["insert"]]
    rows.sort(key=lambda n: (n["ppq"], n["pitch"]))
    for i, n in enumerate(rows):
        n["index"] = i
    return rows


def key(n):
    return (n["ppq"], n["pitch"], n["velocity"], n["end_ppq"])


PHRASE = "x..x..x....x...." * 2          # 3+3+5+5 over bars 2-3


def stamp(mode, notes=None, lanes=None, **kw):
    notes = base_take() if notes is None else notes
    return notes, plan_stamp(notes, PPQ, grid(2, 2), lanes or {"kick": PHRASE},
                             mode, kit_map=GM, **kw)


def kick_steps(rows, bar):
    lo = (bar - 1) * BAR
    return sorted(round((n["ppq"] - lo) / STEP) for n in rows
                  if n["pitch"] in (KICK, GM["KICK_L"]) and lo - 60 <= n["ppq"] < lo + BAR - 60)


# ---- Y: replace -------------------------------------------------------------

def test_replace_writes_exactly_the_phrase_and_leaves_the_rest():
    notes, plan = stamp("replace")
    after = apply(notes, plan)
    assert kick_steps(after, 2) == [0, 3, 6, 11] and kick_steps(after, 3) == [0, 3, 6, 11]
    assert kick_steps(after, 1) == [0, 8, 10] and kick_steps(after, 4) == [0, 8, 10]
    untouched = [n for n in notes if n["index"] not in plan["delete"]]
    assert {key(n) for n in untouched} <= {key(n) for n in after}
    assert all(n["pitch"] == KICK for n in notes if n["index"] in plan["delete"])
    assert plan["counts"]["kick"] == {"removed": 6, "added": 8, "kept": 0}
    assert plan["before"]["kick"] == "x.......x.x....." * 2
    assert plan["after"]["kick"] == PHRASE


# ---- Z: merge ---------------------------------------------------------------

def test_merge_keeps_every_original_and_skips_occupied_steps():
    notes, plan = stamp("merge")
    assert plan["delete"] == []
    after = apply(notes, plan)
    assert {key(n) for n in notes} <= {key(n) for n in after}
    assert kick_steps(after, 2) == [0, 3, 6, 8, 10, 11]
    assert plan["counts"]["kick"] == {"removed": 0, "added": 6, "kept": 6}   # step 0 was taken


# ---- AA: gate ---------------------------------------------------------------

def test_gate_adds_nothing_and_removes_only_off_phrase_kicks():
    notes, plan = stamp("gate")
    assert plan["insert"] == []
    after = apply(notes, plan)
    assert kick_steps(after, 2) == [0] and kick_steps(after, 3) == [0]
    removed = [n for n in notes if n["index"] in plan["delete"]]
    assert len(removed) == 4 and all(n["pitch"] == KICK for n in removed)
    assert all(BAR <= n["ppq"] < 3 * BAR for n in removed)


# ---- AB: golden rule, originals untouched -----------------------------------

@pytest.mark.parametrize("mode", ["replace", "merge"])
def test_written_notes_never_repeat_a_neighbour_and_originals_do_not_move(mode):
    notes, plan = stamp(mode)
    assert plan["violations"] == []
    after = apply(notes, plan)
    vel = {n["index"]: n["velocity"] for n in after}
    written = {key(n) for n in plan["insert"]}
    for bad in goldenrule.violations(after, vel):
        pair = [n for n in after if n["index"] in (bad["index"], bad["prev_index"])]
        assert not any(key(n) in written for n in pair)
    kept = [n for n in notes if n["index"] not in plan["delete"]]
    assert {key(n) for n in kept} <= {key(n) for n in after}
    assert all(1 <= n["velocity"] <= 127 for n in plan["insert"])


def test_a_repeat_david_played_is_left_alone():
    notes = take([(1, 0, KICK, 104), (1, 8, KICK, 104), (2, 8, KICK, 104), (3, 0, KICK, 104)])
    plan = plan_stamp(notes, PPQ, grid(2, 1), {"kick": "x..x............"},
                      "merge", kit_map=GM)
    after = apply(notes, plan)
    assert [n["velocity"] for n in after if key(n) in {key(m) for m in notes}] == [104] * 4
    assert plan["violations"] == []
    assert all(n["velocity"] != 104 for n in plan["insert"])


# ---- AC: bar lengths --------------------------------------------------------

def test_seven_eight_is_fourteen_steps():
    g = grid(1, 2, num=7, denom=8)
    notes = take([(1, 0, KICK, 104), (1, 0, SNARE, 110)])
    plan = plan_stamp(notes, PPQ, g, {"kick": "x......x......" * 2}, "replace", kit_map=GM)
    assert plan["steps_per_bar"] == 14
    width = (g[0]["end_ppq"] - g[0]["ppq"]) / 14
    ticks = sorted(n["ppq"] for n in plan["insert"])
    assert abs(ticks[1] - 7 * width) <= 60 and abs(ticks[2] - g[1]["ppq"]) <= 60


def test_mixed_bar_lengths_are_refused_with_the_bar_named():
    g = grid(1, 1) + [{"bar": 2, "ppq": BAR, "end_ppq": BAR + BAR * 7 // 8,
                       "num": 7, "denom": 8}]
    with pytest.raises(StampError, match="bar 2 is 7/8"):
        plan_stamp(base_take(), PPQ, g, {"kick": "x" * 30}, "replace", kit_map=GM)


# ---- other drums, lanes, pitches --------------------------------------------

def test_a_china_lane_touches_only_the_china():
    notes = base_take() + [{"index": 999, "ppq": BAR, "end_ppq": BAR + 120,
                            "pitch": CHINA, "velocity": 115, "channel": 9}]
    lanes = {"kick": PHRASE, "china": "X.......x......." * 2}
    plan = plan_stamp(notes, PPQ, grid(2, 2), lanes, "replace", kit_map=GM)
    assert {n["pitch"] for n in plan["insert"]} == {KICK, CHINA}
    assert plan["counts"]["china"] == {"removed": 1, "added": 4, "kept": 0}
    chinas = sorted((n["ppq"], n["velocity"]) for n in plan["insert"] if n["pitch"] == CHINA)
    assert chinas[1][1] < chinas[0][1]               # plain x sits under the accent
    snares = [n for n in notes if n["pitch"] == SNARE]
    assert not set(plan["delete"]) & {n["index"] for n in snares}


def test_snare_cells_pick_ghost_and_flam_notes():
    plan = plan_stamp(base_take(), PPQ, grid(2, 1), {"snare": "....x..o....f..."},
                      "replace", kit_map=GM)
    by_step = {round((n["ppq"] - BAR) / STEP): n["pitch"] for n in plan["insert"]}
    assert by_step == {4: GM["SNARE"], 7: GM["SNARE_GHOST"], 12: GM["SNARE_FLAM"]}


def test_left_foot_only_joins_a_real_run():
    sparse = plan_stamp(base_take(), PPQ, grid(2, 1), {"kick": "x..x..x....x...."},
                        "replace", kit_map=GM)
    assert {n["pitch"] for n in sparse["insert"]} == {GM["KICK_R"]}
    run = plan_stamp(base_take(), PPQ, grid(2, 1), {"kick": "xxxxxxxx........"},
                     "replace", kit_map=GM)
    feet = [n["pitch"] for n in sorted(run["insert"], key=lambda n: n["ppq"])]
    assert feet == [GM["KICK_R"], GM["KICK_L"]] * 4


def test_without_a_map_the_take_s_own_note_names_are_used():
    names = {str(KICK): "Kick", str(SNARE): "Snare", str(HAT): "Closed Hat"}
    plan = plan_stamp(base_take(), PPQ, grid(2, 2), {"kick": PHRASE}, "replace",
                      note_names=names)
    assert {n["pitch"] for n in plan["insert"]} == {KICK}
    with pytest.raises(StampError, match="Pass a kit map"):
        plan_stamp(base_take(), PPQ, grid(2, 2), {"china": PHRASE}, "replace",
                   note_names=names)


def test_a_hit_humanized_ahead_of_the_downbeat_belongs_to_the_range():
    notes = base_take()
    early = next(n for n in notes if n["pitch"] == KICK and n["ppq"] == BAR)
    early["ppq"] -= 9
    plan = plan_stamp(notes, PPQ, grid(2, 2), {"kick": PHRASE}, "gate", kit_map=GM)
    assert early["index"] not in plan["delete"]


@pytest.mark.parametrize("lanes, mode, needle", [
    ({"kick": "x..."}, "replace", "4 cells"),
    ({"didgeridoo": PHRASE}, "replace", "unknown lane"),
    ({"kick": PHRASE}, "smash", "mode must be"),
    ({}, "replace", "no lanes"),
    ({"crash": PHRASE, "crash_r": PHRASE}, "replace", "same note"),
])
def test_bad_requests_are_refused(lanes, mode, needle):
    with pytest.raises(StampError, match=needle):
        plan_stamp(base_take(), PPQ, grid(2, 2), lanes, mode, kit_map=GM)


def test_same_input_same_plan_and_a_readable_report():
    _, a = stamp("replace")
    _, b = stamp("replace")
    assert a == b
    text = "\n".join(format_plan(a, grid(2, 2)))
    assert "kick: 6 removed, 8 added, 0 kept" in text
    assert "bar   2  before  x... .... x.x. ...." in text
    assert "after   x..x ..x. ...x ...." in text
