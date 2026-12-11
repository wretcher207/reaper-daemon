"""stamp: write a phrase onto a bar range of a drum take that already exists.

Pure planning only. `plan_stamp` takes the take's notes (get_midi_notes rows),
the bar grid of the range and the lanes to stamp, and returns which notes to
delete and which to insert. The caller (reaperd.stamp_take) reads and writes.

Each lane only ever touches its own drum's notes, and only inside the range.
Three modes:
    replace  remove the lane's notes in range, write the phrase's hits
    merge    keep them, add the phrase's hits on steps that have none
    gate     keep only the ones that land on a phrase hit; add nothing

New notes take their velocity and micro-timing from the shared humanize model
(drumgen.humanize.plan_humanize, run over the take as it will be), then the
golden rule is settled by moving ONLY the new notes. Notes already in the take
are never re-velocitied or moved: a repeat between two of David's own hits is
his call, not a defect to correct. The golden-rule settling only runs when the
active style enforces the no-repeat rule (metal does; neutral does not).

The range's time signature comes from the bar grid: a 7/8 range is 14 steps a
bar and the humanize accents follow 7/8.
"""

from collections import Counter

from . import goldenrule
from . import taste as _taste
from .groovekit import CELL_REST, LANE_ROLE
from .humanize import ROLE_FAMILY, pitch_families, plan_humanize

MODES = ("replace", "merge", "gate")

# Every role a lane owns. A lane not listed owns the one role LANE_ROLE gives it.
LANE_ROLES = {
    "kick": ["KICK_R", "KICK_L"],
    "snare": ["SNARE", "SNARE_RIM", "SNARE_FLAM", "SNARE_GHOST"],
    "hat_c": ["HH_CLOSED_TIP", "HH_CLOSED_EDGE"],
    "hat_o": ["HH_OPEN_1", "HH_OPEN_2", "HH_OPEN_3"],
}
RUN_MIN = 6            # consecutive 16ths before the left foot joins (groovekit)
SOFT_DROP = 8          # a plain `x` under an accented `X` on the same lane
NOTE_QN = 0.12         # new-note length when the take has none to copy


class StampError(ValueError):
    pass


def steps_in_bar(bar):
    steps = bar["num"] * 16 / bar["denom"]
    if steps != int(steps) or steps < 1:
        raise StampError(
            f"bar {bar['bar']} is in {bar['num']}/{bar['denom']}, which does "
            "not divide into 16th steps")
    return int(steps)


def check_grid(bar_grid):
    """All bars in the range must be the same length. Returns steps per bar."""
    if not bar_grid:
        raise StampError("the bar range is empty")
    steps = steps_in_bar(bar_grid[0])
    for bar in bar_grid[1:]:
        if steps_in_bar(bar) != steps:
            raise StampError(
                f"the range mixes bar lengths: bar {bar_grid[0]['bar']} is "
                f"{bar_grid[0]['num']}/{bar_grid[0]['denom']} but bar {bar['bar']} "
                f"is {bar['num']}/{bar['denom']}. Stamp each stretch on its own.")
    return steps


def _lane_roles(lane):
    if lane not in LANE_ROLE:
        raise StampError(f"unknown lane '{lane}'")
    return LANE_ROLES.get(lane, [LANE_ROLE[lane][0]])


def _resolve(lane, notes, kit_map, fam, map_name, style=None):
    """-> (target pitches, {cell kind: pitch to write}). Kinds: main, left,
    ghost, flam."""
    roles = _lane_roles(lane)
    if kit_map:
        have = {r: int(kit_map[r]) for r in roles if r in kit_map}
        if not have:
            raise StampError(f"the kit map has no note for the '{lane}' lane")
        main_role = roles[0]
        if lane == "snare":
            profiles = _taste.drums(style)["voice_profiles"]
            main_role = profiles.get(map_name or "", {}).get("snare_role", "SNARE")
        main = have.get(main_role, next(iter(have.values())))
        write = {"main": main, "left": have.get("KICK_L", main),
                 "ghost": have.get("SNARE_GHOST", main),
                 "flam": have.get("SNARE_FLAM", main)}
        return set(have.values()), write
    fams = {ROLE_FAMILY[r] for r in roles if r in ROLE_FAMILY}
    used = Counter(n["pitch"] for n in notes if fam.get(n["pitch"]) in fams)
    if not used:
        raise StampError(
            f"cannot tell which note is the '{lane}' on this take (it has none "
            "yet, or the kit has no note names). Pass a kit map.")

    def of(family):
        hits = [p for p, _ in used.most_common() if fam.get(p) == family]
        return hits[0] if hits else None

    main = (of("snare_rim") or of("snare_center")) if lane == "snare" else None
    main = main or used.most_common(1)[0][0]
    return set(used), {"main": main, "left": main,
                       "ghost": of("snare_ghost") or main,
                       "flam": of("snare_flam") or main}


def _runs(steps):
    """Steps that sit inside a run of RUN_MIN or more consecutive steps,
    mapped to their position in the run."""
    out, run = {}, []
    for s in sorted(steps) + [None]:
        if run and s is not None and s == run[-1] + 1:
            run.append(s)
            continue
        if len(run) >= RUN_MIN:
            out.update({step: i for i, step in enumerate(run)})
        run = [s]
    return out


def plan_stamp(notes, ppq, bar_grid, lanes, mode, *, kit_map=None,
               note_names=None, map_name=None, seed=20260827, style=None):
    """Plan one stamp. Returns
        {"delete": [take index], "insert": [{ppq, end_ppq, pitch, velocity,
         channel}], "steps_per_bar", "before": {lane: cells},
         "after": {lane: cells}, "counts": {lane: {removed, added, kept}},
         "violations": [...]}
    `before` / `after` show each lane across the range as x and . cells.
    `violations` lists golden-rule repeats that still involve a written note
    (a band too narrow to separate them); empty in the normal case.
    """
    if mode not in MODES:
        raise StampError(f"mode must be one of {', '.join(MODES)}")
    if not lanes:
        raise StampError("no lanes to stamp")
    steps = check_grid(bar_grid)
    total = steps * len(bar_grid)
    fam = pitch_families(kit_map, note_names)
    start, end = bar_grid[0]["ppq"], bar_grid[-1]["end_ppq"]

    def step_ppq(step):
        bar = bar_grid[step // steps]
        return bar["ppq"] + (bar["end_ppq"] - bar["ppq"]) * (step % steps) / steps

    def step_of(tick):
        """Nearest step, or None outside the range. A hit humanized a few
        ticks ahead of the first downbeat still belongs to the range."""
        for i, bar in enumerate(bar_grid):
            width = (bar["end_ppq"] - bar["ppq"]) / steps
            if bar["ppq"] - width / 2 <= tick < bar["end_ppq"] - width / 2:
                return i * steps + int(round((tick - bar["ppq"]) / width))
        return None

    channel = Counter(n.get("channel", 0) for n in notes).most_common(1)
    channel = channel[0][0] if channel else 0
    delete, new, before, after, counts = [], [], {}, {}, {}
    claimed = {}
    for lane, cells in lanes.items():
        if len(cells) != total:
            raise StampError(
                f"lane '{lane}' has {len(cells)} cells; the range is "
                f"{len(bar_grid)} bars of {steps} steps ({total})")
        targets, write = _resolve(lane, notes, kit_map, fam, map_name, style)
        for pitch in targets:
            if claimed.setdefault(pitch, lane) != lane:
                raise StampError(
                    f"lanes '{claimed[pitch]}' and '{lane}' are the same note "
                    f"({pitch}) on this kit; stamp one of them")
        there = {}                                   # step -> [existing notes]
        for n in notes:
            if n["pitch"] in targets:
                s = step_of(n["ppq"])
                if s is not None:
                    there.setdefault(s, []).append(n)
        hits = {i: c for i, c in enumerate(cells) if c != CELL_REST}
        if mode == "replace":
            gone, add = set(there), set(hits)
        elif mode == "merge":
            gone, add = set(), set(hits) - set(there)
        else:
            gone, add = set(there) - set(hits), set()
        kept = set(there) - gone
        delete += [n["index"] for s in gone for n in there[s]]

        lengths = [n["end_ppq"] - n["ppq"] for n in notes if n["pitch"] in targets]
        length = sorted(lengths)[len(lengths) // 2] if lengths else int(ppq * NOTE_QN)
        run_pos = _runs(kept | add) if lane == "kick" else {}
        accented = "X" in hits.values() and "x" in hits.values()
        for s in sorted(add):
            cell = hits[s]
            kind = {"o": "ghost", "f": "flam"}.get(cell, "main") if lane == "snare" else "main"
            if lane == "kick" and run_pos.get(s, 0) % 2 == 1:
                kind = "left"
            tick = int(round(step_ppq(s)))
            new.append({"ppq": tick, "end_ppq": tick + max(1, length),
                        "pitch": write[kind], "channel": channel,
                        "soft": accented and cell == "x"})
        before[lane] = "".join("x" if s in there else CELL_REST for s in range(total))
        after[lane] = "".join("x" if s in kept or s in add else CELL_REST
                              for s in range(total))
        counts[lane] = {"removed": sum(len(there[s]) for s in gone),
                        "added": len(add), "kept": sum(len(there[s]) for s in kept)}

    violations = _voice(notes, set(delete), new, ppq, bar_grid, kit_map,
                        note_names, map_name, seed, style) if new else []
    for n in new:
        del n["soft"]
    return {"delete": sorted(delete), "insert": new, "steps_per_bar": steps,
            "before": before, "after": after, "counts": counts,
            "violations": violations, "range_ppq": (start, end)}


def _voice(notes, deleted, new, ppq, bar_grid, kit_map, note_names, map_name, seed,
           style=None):
    """Give the new notes velocity and micro-timing, in place."""
    rows = [dict(n, _new=None) for n in notes if n["index"] not in deleted]
    rows += [{"ppq": n["ppq"], "end_ppq": n["end_ppq"], "pitch": n["pitch"],
              "velocity": 100, "_new": n} for n in new]
    rows.sort(key=lambda r: (r["ppq"], r["pitch"]))
    for i, r in enumerate(rows):
        r["index"] = i                               # time order, as in a real take
    first = bar_grid[0]
    meter = (first["num"], first["denom"])
    plan = plan_humanize(rows, ppq, kit_map=kit_map, note_names=note_names,
                         map_name=map_name, seed=seed, style=style,
                         bar_ticks=first["end_ppq"] - first["ppq"],
                         meter=None if meter == (4, 4) else meter)
    edits = {e["index"]: e for e in plan["edits"]}
    mine = {r["index"] for r in rows if r["_new"] is not None}

    planned = {}                                     # pitch -> model velocities
    for r in rows:
        v = edits.get(r["index"], {}).get("velocity")
        if v is not None:
            planned.setdefault(r["pitch"], []).append(v)
    bands = {}
    for pitch, vs in planned.items():
        lo, hi = min(vs), max(vs)
        if hi - lo < 6:
            lo, hi = lo - 3, hi + 3
        bands[pitch] = (max(1, lo), min(127, hi))

    vel = {r["index"]: r["velocity"] for r in rows}
    sixteenth = ppq / 4.0
    for r in rows:
        if r["index"] not in mine:
            continue
        e = edits.get(r["index"], {})
        v = e.get("velocity", r["velocity"])
        lo, hi = bands.get(r["pitch"], (1, 127))
        if r["_new"]["soft"]:
            v = max(lo, v - SOFT_DROP)
        vel[r["index"]] = v
        if "new_ppq" in e and abs(e["new_ppq"] - r["ppq"]) <= sixteenth / 4:
            r["_new"]["ppq"] = max(0, e["new_ppq"])
            r["_new"]["end_ppq"] = max(r["_new"]["ppq"] + 1, e["new_end_ppq"])

    existing = {r["index"] for r in rows} - mine
    if not _taste.drums(style)["no_repeat"]:
        for r in rows:
            if r["index"] in mine:
                r["_new"]["velocity"] = int(max(1, min(127, vel[r["index"]])))
        return []
    vel = goldenrule.enforce(rows, vel, bands, skip=existing)
    # enforce() separates a note from the hit BEFORE it. A new note can also
    # collide with one of David's hits AFTER it, and his does not move, so
    # settle each new note against both neighbours.
    for pitch, stream in goldenrule.by_pitch(rows).items():
        lo, hi = bands.get(pitch, (1, 127))
        for i, r in enumerate(stream):
            if r["index"] not in mine:
                continue
            near = [vel[stream[j]["index"]] for j in (i - 1, i + 1)
                    if 0 <= j < len(stream)]
            v = vel[r["index"]]
            for d in (0, 1, -1, 2, -2, 3, -3, 4, -4):
                if lo <= v + d <= hi and v + d not in near:
                    vel[r["index"]] = v + d
                    break
    for r in rows:
        if r["index"] in mine:
            r["_new"]["velocity"] = int(max(1, min(127, vel[r["index"]])))
    return [b for b in goldenrule.violations(rows, vel)
            if b["index"] in mine or b["prev_index"] in mine]


def format_plan(plan, bar_grid):
    """The before/after grid a person reads before saying apply."""
    steps = plan["steps_per_bar"]
    lines = []
    for lane in plan["before"]:
        c = plan["counts"][lane]
        lines.append(f"{lane}: {c['removed']} removed, {c['added']} added, "
                     f"{c['kept']} kept")
        for i, bar in enumerate(bar_grid):
            def show(cells):
                bar_cells = cells[i * steps:(i + 1) * steps]
                return " ".join(bar_cells[j:j + 4] for j in range(0, steps, 4))
            lines.append(f"  bar {bar['bar']:>3}  before  {show(plan['before'][lane])}")
            lines.append(f"           after   {show(plan['after'][lane])}")
    return lines
