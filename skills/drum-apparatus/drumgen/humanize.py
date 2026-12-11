"""Humanize an existing flat/quantized drum take.

The groove renderer (groovekit.render) humanizes a beat it is generating from a
DSL, where it knows each hit's articulation (accent / ghost / flam). This module
solves the sibling problem: take a MIDI drum part that already exists -- typically
programmed dead-flat at velocity 127 and hard-quantized -- and give it dynamics
and micro-timing after the fact, with no articulation metadata to lean on.

It reads the same taste as the renderer -- the active style's "drums" section
(drumgen.taste): family bands, per-kit voice profiles, the closed-hat curve and
whether the no-repeat rule is enforced -- so a humanized take and a rendered one
share one voice. Under the metal style that is David's kick ceiling, the RS
Monarch rimshot band and the golden rule, exactly as before styles existed. What it cannot borrow -- which
hit is an accent vs a ghost -- it infers from metric position, the way a player
reads a chart.

Pure and deterministic: same (notes, params, seed) -> same edits. The caller
(reaperd humanize) reads the take, calls plan_humanize, and ships the edits
through the bridge's index-addressed `apply_note_edits`, which -- unlike the
(tick,pitch) write path -- can touch two notes stacked on one tick (flams,
double-triggers), so nothing gets skipped.
"""
import random
from fractions import Fraction

from . import goldenrule
from . import meter as _meter
from . import taste as _taste

try:  # reuse the renderer's taste constants when the package is importable
    from .groovekit import (KICK_VEL_MAX, KICK_VEL_MIN, KICK_RUN_BAND,
                            VOICE_PROFILE, HAT_CURVE, CYMBAL_SHELL_BOOST)
except Exception:  # pragma: no cover - standalone fallback keeps the module usable
    KICK_VEL_MAX = 114
    KICK_VEL_MIN = 96
    KICK_RUN_BAND = (105, 112)
    VOICE_PROFILE = {"RS Monarch": {"snare_role": "SNARE_RIM", "snare_vel": (92, 98),
                            "blast_snare_vel": (90, 98), "kick_vel": (101, 109),
                            "kick_run_band": (101, 109), "tom_vel": (101, 115),
                            "golden_min_gap": 2}}
    VOICE_PROFILE["RS_Monarch_live"] = VOICE_PROFILE["RS Monarch"]
    HAT_CURVE = {"HH_CLOSED_TIP": 0.8, "HH_CLOSED_EDGE": 0.8, "HH_PEDAL": 0.8,
                 "HH_OPEN_1": 1.0, "HH_OPEN_2": 1.0, "HH_OPEN_3": 1.0}
    CYMBAL_SHELL_BOOST = 1.12

# Role -> family. Families carry the humanize behaviour; the kit map resolves a
# MIDI pitch to a role, and this resolves the role to a family. Kept aligned with
# groovekit's LANE_ROLE / catalog role names.
ROLE_FAMILY = {
    "KICK_R": "kick", "KICK_L": "kick",
    "SNARE": "snare_center", "SNARE_RIM": "snare_rim",
    "SNARE_FLAM": "snare_flam", "SNARE_GHOST": "snare_ghost",
    "TOM_1": "tom", "TOM_2": "tom", "TOM_3": "tom", "TOM_4": "tom",
    "HH_PEDAL": "hat_pedal",
    "HH_CLOSED_TIP": "hat_closed", "HH_CLOSED_EDGE": "hat_closed",
    "HH_OPEN_1": "hat_open", "HH_OPEN_2": "hat_open", "HH_OPEN_3": "hat_open",
    "CRASH_L": "crash", "CRASH_R": "crash", "BIG_CRASH": "crash",
    "CHINA_L": "china", "CHINA_R": "china",
    "SPLASH_L": "splash", "SPLASH_R": "splash",
    "STACK": "stack",
    "BELL": "bell", "RIDE_BELL": "bell", "RIDE_CRASH": "bell",
    "RIDE_TIP": "ride",
    "CLAP": "clap", "SIDE_STICK": "side_stick", "TAMBOURINE": "tambourine",
    "SHAKER": "shaker", "COWBELL": "cowbell",
}

# family -> (center, lo, hi). The METAL style's bands (styles/metal.json keeps
# the same numbers; plan_humanize reads the active style). Bands hold David's approved tone from the first
# Monarch pass: kick under his ceiling, rimshot in its band, closed hats pulled
# under the open ones, cymbals loud. `kick` and `snare_rim` hi are overridden
# per-kit from VOICE_PROFILE where present.
# Centers sit with headroom below the ceiling so the jitter + metric lift spread
# hits ACROSS the band instead of piling them against the top (a pile at the
# ceiling reads as "flat" -- consecutive hits clamp to the same value).
FAMILY_BAND = {
    "kick":         (102, KICK_VEL_MIN, KICK_VEL_MAX),   # 96-114
    "snare_center": (100, 86, 116),
    "snare_rim":    (100, 90, 110),
    "snare_flam":   (100, 90, 112),
    "snare_ghost":  (48, 30, 70),
    "tom":          (102, 70, 120),
    "hat_pedal":    (66, 45, 90),
    "hat_closed":   (98, 55, 112),    # HAT_CURVE x0.8 applied on top
    "hat_open":     (106, 80, 122),
    "crash":        (112, 96, 126),
    "china":        (112, 96, 126),
    "splash":       (104, 86, 122),
    "stack":        (106, 86, 122),
    "bell":         (108, 90, 124),
    "ride":         (92, 66, 114),
    "other":        (100, 60, 120),
}

SHELL_FAMILIES = {"kick", "snare_center", "snare_rim", "snare_flam",
                  "snare_ghost", "tom"}
CYMBAL_FAMILIES = {"crash", "china", "splash", "stack", "bell", "ride"}
# Families whose timing is left exactly as authored. Flams are a deliberate
# two-note gesture a blind micro-nudge would smear or collide.
NO_MOVE_FAMILIES = {"snare_flam"}

# note-name keyword -> family, for pitches the kit map does not cover.
# Hand percussion comes first so "Cowbell" is not read as a ride bell and
# "Side Stick" not as a snare.
NAME_KEYWORDS = [
    ("clap", "clap"), ("side stick", "side_stick"), ("sidestick", "side_stick"),
    ("cross stick", "side_stick"), ("tambourine", "tambourine"),
    ("shaker", "shaker"), ("maraca", "shaker"), ("cowbell", "cowbell"),
    ("kick", "kick"), ("flam", "snare_flam"), ("ghost", "snare_ghost"),
    ("rim", "snare_rim"), ("snare", "snare_center"),
    ("floor", "tom"), ("rack", "tom"), ("tom", "tom"),
    ("pedal", "hat_pedal"), ("closed", "hat_closed"),
    ("open", "hat_open"), ("hat", "hat_closed"),
    ("china", "china"), ("splash", "splash"), ("crash", "crash"),
    ("bell", "bell"), ("ride", "ride"), ("stack", "stack"),
]


def pitch_families(kit_map=None, note_names=None):
    """Build {pitch: family}. Kit map wins; note-name keywords fill the gaps.

    kit_map: {role: pitch} (a maps.json entry). note_names: {pitch: name}.
    A pitch the map assigns to several roles takes the first family seen; that
    only differs for kits that double-map, and any of those families is a fine
    read for a shared pitch.
    """
    fam = {}
    if kit_map:
        for role, pitch in kit_map.items():
            f = ROLE_FAMILY.get(role)
            if f is not None:
                fam.setdefault(int(pitch), f)
    if note_names:
        for pitch, name in note_names.items():
            p = int(pitch)
            if p in fam or not name:
                continue
            low = str(name).lower()
            for kw, f in NAME_KEYWORDS:
                if kw in low:
                    fam[p] = f
                    break
    return fam


def match_map(note_names, maps):
    """Name the catalog map a take's own note names belong to, or None.

    A take read without --map is classified by note-name keywords alone, which
    loses the kit's velocity rules (VOICE_PROFILE is keyed by map name). If the
    named pitches line up with one known map, say which, so those rules apply.
    Needs a kick match, at least 6 named drums and 80% of them agreeing.
    """
    named = pitch_families(None, note_names)
    if len(named) < 6:
        return None
    best, best_score = None, 0
    for name, kit in maps.items():
        fam = pitch_families(kit)
        if not any(f == "kick" and fam.get(p) == "kick" for p, f in named.items()):
            continue
        score = sum(1 for p, f in named.items() if fam.get(p) == f)
        if score > best_score:
            best, best_score = name, score
    return best if best_score >= 0.8 * len(named) else None


def _clamp(v, lo, hi):
    return int(round(max(lo, min(hi, v))))


# The voices a fill is played on -- the hands moving around the kit. A fill is a
# dense run across these; the gap threshold keeps steady-groove backbeats (a
# half-note apart) out.
FILL_VOICES = {"tom", "snare_center", "snare_rim"}


def detect_fills(ordered, fam, sixteenth, min_hits=3, min_toms=1):
    """Find fills: dense runs across the tom/snare voices, in time order.

    A run breaks when the gap to the next hit exceeds an eighth note. A run
    qualifies as a fill only if it has >= min_hits hits and includes >= min_toms
    tom hits -- toms are the signature of a fill, and the tom gate keeps a
    cluster of snare ghosts in a groove from being read as one.

    Returns a list of runs; each run is a list of note dicts in time order.
    """
    stream = sorted((n for n in ordered if fam.get(n["pitch"]) in FILL_VOICES),
                    key=lambda n: n["ppq"])
    gap = sixteenth * 2
    runs, cur = [], []

    def flush():
        if len(cur) >= min_hits:
            toms = sum(1 for n in cur if fam.get(n["pitch"]) == "tom")
            if toms >= min_toms:
                runs.append(list(cur))

    for n in stream:
        if cur and (n["ppq"] - cur[-1]["ppq"]) > gap:
            flush()
            cur = []
        cur.append(n)
    flush()
    return runs



def detect_blasts(ordered, fam, sixteenth, min_hits=8):
    """Find blast regions: fast alternating kick/snare runs.

    A blast is a dense stream of kick+snare hits with gaps at most one 16th
    (straight and tight). Returns list of runs (note dicts in time order).
    Used to (a) pull snare into the blast band and (b) apply a mild fatigue
    sag so intensity wanes slightly over a long blast.
    """
    stream = sorted(
        (n for n in ordered if fam.get(n["pitch"]) in
         {"kick", "snare_center", "snare_rim", "snare_flam"}),
        key=lambda n: n["ppq"],
    )
    gap = sixteenth + 1
    runs, cur = [], []

    def flush():
        if len(cur) < min_hits:
            return
        kinds = {fam.get(n["pitch"]) for n in cur}
        has_kick = "kick" in kinds
        has_snare = bool(kinds & {"snare_center", "snare_rim", "snare_flam"})
        if has_kick and has_snare:
            runs.append(list(cur))

    for n in stream:
        if cur and (n["ppq"] - cur[-1]["ppq"]) > gap:
            flush()
            cur = []
        cur.append(n)
    flush()
    return runs


# Fill crescendo shape: a gentle linear rise from a touch under the groove to a
# moderate lift at the resolve. Kept gentle on purpose -- a fill builds, it does
# not leap on the last hit (David: the final step should be subtle). The
# monotonic guarantee in plan_humanize is what actually holds the shape; this
# just sets the contour and the start/end levels.
FILL_RAMP_LO = -6.0
FILL_RAMP_HI = 9.0


def _fill_ramp(runs):
    """Map each fill note's index -> a velocity offset shaping a crescendo."""
    ramp, in_fill = {}, set()
    for run in runs:
        L = len(run)
        for i, n in enumerate(run):
            p = (i / (L - 1)) if L > 1 else 1.0
            ramp[n["index"]] = FILL_RAMP_LO + (FILL_RAMP_HI - FILL_RAMP_LO) * p
            in_fill.add(n["index"])
    return ramp, in_fill


def _metric(meter, bar_ticks, sixteenth):
    """Accent positions for one bar, in 16th steps: (pulses, backbeats).
    None for 4/4, which keeps its original arithmetic in plan_humanize."""
    if meter is None or (tuple(meter[:2]) == (4, 4) and not (len(meter) > 2 and meter[2])):
        return None
    pulses, _ = _meter.accents(meter)
    back = _meter.backbeats(meter)
    to16 = lambda qn: int(round(qn * 4))
    return {to16(p) for p in pulses}, {to16(p) for p in back}


def plan_humanize(notes, ppq, *, kit_map=None, note_names=None, map_name=None,
                  amount=25, seed=20260827, bar_ticks=None, meter=None,
                  style=None):
    """Plan a humanize pass over an existing take.

    notes: get_midi_notes rows (index, ppq, end_ppq, pitch, velocity).
    ppq:   ticks per quarter note.
    amount: 0-100. Scales the random velocity wobble and the timing spread; the
            dynamic contour (accents, per-role balance) is always applied, since
            a flat-127 part needs the contour even at a light amount.
    meter: the take's time signature, "7/8", "7/8 2+2+3" or (num, den[, groups]).
            Sets the bar length (unless bar_ticks is given) and where the metric
            accents fall. None reads the take as 4/4.
    style: taste preset name (styles/<name>.json); None = the active style.
    Returns {"edits": [...], "summary": {...}}. Each edit is
    {index, velocity[, new_ppq, new_end_ppq]}: velocity for every classified
    note, position only for notes actually moved.
    """
    amount = max(0, min(100, amount))
    sixteenth = ppq / 4.0
    if isinstance(meter, str):
        meter = _meter.parse_meter(meter)
    if bar_ticks is None:
        bar_ticks = ppq * 4 if meter is None else ppq * _meter.bar_qn(meter)
    steps_per_beat = 4               # 16th grid
    metric = _metric(meter, bar_ticks, sixteenth)
    fam = pitch_families(kit_map, note_names)

    # per-kit band overrides from the style's voice profile (Monarch etc.)
    taste = _taste.drums(style)
    band = dict(taste["family_band"])
    band.setdefault("other", FAMILY_BAND["other"])
    profile = taste["voice_profiles"].get(map_name or "", {})
    def _apply_band(family, key, fallback_key=None):
        pair = profile.get(key) or (profile.get(fallback_key) if fallback_key else None)
        if not pair:
            return
        lo, hi = pair
        band[family] = ((lo + hi) // 2, lo, hi)
    if profile.get("snare_vel"):
        lo, hi = profile["snare_vel"]
        c = (lo + hi) // 2
        role = profile.get("snare_role", "SNARE")
        f = ROLE_FAMILY.get(role, "snare_rim")
        band[f] = (c, lo, hi)
        # Non-blast center snare shares the same Monarch band unless overridden.
        if "snare_center" not in (k for k in profile if k.startswith("snare_center")):
            band["snare_center"] = (c, lo, hi)
    _apply_band("snare_center", "snare_center_vel", "snare_vel")
    _apply_band("kick", "kick_vel")
    _apply_band("tom", "tom_vel")
    _apply_band("crash", "crash_vel")
    _apply_band("china", "china_vel")
    _apply_band("splash", "splash_vel")
    _apply_band("stack", "stack_vel")
    _apply_band("hat_closed", "hat_closed_vel")
    _apply_band("hat_open", "hat_open_vel")
    _apply_band("hat_pedal", "hat_pedal_vel")
    _apply_band("ride", "ride_vel")
    _apply_band("bell", "bell_vel")
    blast_snare_band = profile.get("blast_snare_vel")  # (lo, hi) or None
    weak_drop = profile.get("kick_weakfoot_drop", (7, 9))
    golden_gap = int(profile.get("golden_min_gap", taste["no_repeat_gap"]))
    no_repeat = taste["no_repeat"]
    hat_curve = taste["role_curve"]

    ordered = sorted(notes, key=lambda n: n["index"])
    tick_index = {}
    for n in ordered:
        tick_index.setdefault(n["ppq"], []).append(n)

    def family_of(n):
        return fam.get(n["pitch"], "other")

    # ---- fast-kick weak foot: alternate hits in a run drop 7-9 -----
    vrng = random.Random(seed)
    weakfoot = set()
    # Kicks inside a genuine double-bass run take the run band (David: 105-112),
    # not the general kick center — a foot on a beater does not ride the
    # section's dynamic the way a hand on a shell does.
    run_kicks = set()
    run_band = profile.get("kick_run_band", taste["kick_run_band"])
    kicks = [n for n in ordered if family_of(n) == "kick"]
    kicks.sort(key=lambda n: n["ppq"])
    i = 0
    while i < len(kicks):
        j = i
        while j + 1 < len(kicks) and (kicks[j + 1]["ppq"] - kicks[j]["ppq"]) <= sixteenth + 1:
            j += 1
        run = kicks[i:j + 1]
        if len(run) >= 2:
            for k, n in enumerate(run):
                run_kicks.add(n["index"])
                if k % 2 == 1:
                    weakfoot.add(n["index"])
        i = j + 1

    # ---- fills: shape each detected fill as a crescendo (musical logic, not
    # random). Applied as structure -- like the metric contour, it does not
    # scale with amount; amount only scales the random garnish on top.
    fills = detect_fills(ordered, fam, sixteenth)
    fill_ramp, fill_notes = _fill_ramp(fills)

    # ---- blasts: alternating kick/snare at 16th-or-faster. Snare uses the
    # blast band; a mild fatigue curve sags intensity over long runs.
    blasts = detect_blasts(ordered, fam, sixteenth)
    blast_notes = {}  # index -> (progress 0..1 within its run)
    for run in blasts:
        L = max(1, len(run) - 1)
        for i, n in enumerate(run):
            blast_notes[n["index"]] = i / L

    # ---- velocity pass -----
    # Randomness is the garnish, not the driver: the deterministic contour
    # (metric accents, backbeats, fill crescendos, weak foot) carries the
    # dynamics; jitter just keeps it off the grid. Cymbals get a bit more since
    # a drummer genuinely varies crash force more than a kick.
    jit = amount / 100.0 * 15.0
    new_vel = {}
    for n in ordered:
        f = family_of(n)
        c, lo, hi = band.get(f, band["other"])
        if n["index"] in run_kicks and run_band is not None:
            c, lo = run_band[1], max(lo, run_band[0])
        v = float(c)
        off = n["ppq"] % bar_ticks
        step = round(off / sixteenth)
        downbeat = (step == 0)
        if metric is None:
            onbeat = (step % steps_per_beat == 0)
            backbeat = step in (steps_per_beat, steps_per_beat * 3)  # beats 2 & 4
        else:
            onbeat = step in metric[0]
            backbeat = step in metric[1]
        in_fill = n["index"] in fill_notes

        if in_fill:
            # The phrase crescendo replaces the per-hit metric lift: inside a
            # fill the shape IS the dynamic, not the bar position of each hit.
            v += fill_ramp[n["index"]]
        # Metric contour. Cymbals are ACCENTS in their own right -- stacking a
        # downbeat lift on top only drove them into the ceiling and flattened
        # them there, so they take no metric lift.
        elif f in ("snare_rim", "snare_center", "snare_flam", "clap", "side_stick"):
            if backbeat:
                v += 8
            elif onbeat:
                v += 3
        elif f == "kick":
            if downbeat:
                v += 5
            elif onbeat:
                v += 3
        elif f == "tom":
            if downbeat:
                v += 4
        elif f in ("hat_closed", "hat_open", "hat_pedal", "ride"):
            if downbeat:
                v += 6
            elif onbeat:
                v += 4
        # snare_ghost and the cymbal families: no metric lift

        if n["index"] in weakfoot:
            v -= vrng.randint(int(weak_drop[0]), int(weak_drop[1]))
        # Blast snare: lighter overall band + mild fatigue sag over the run.
        if n["index"] in blast_notes and f in ("snare_center", "snare_rim", "snare_flam"):
            if blast_snare_band:
                lo, hi = blast_snare_band
                c = (lo + hi) // 2
                v = float(c)
            progress = blast_notes[n["index"]]
            v -= 4.0 * progress   # wane slightly as the blast goes on
        elif n["index"] in blast_notes and f == "kick":
            progress = blast_notes[n["index"]]
            v -= 3.0 * progress   # kick fatigue matches the snare sag
        if f == "hat_closed":
            v *= hat_curve.get("HH_CLOSED_TIP", 0.8)
            if metric is None:
                eighth = round(off / (sixteenth * 2))
                v += 7 if eighth % 2 == 0 else -5
            else:
                v += 7 if onbeat else -5
        if f in ("hat_closed", "hat_open", "hat_pedal", "ride"):
            # Harder when coinciding with kick/snare; lighter between accents.
            shelled = any(family_of(m) in {"kick", "snare_center", "snare_rim", "snare_flam"}
                          for m in tick_index.get(n["ppq"], []))
            if shelled:
                v += 8
            else:
                v -= 6
        if f in CYMBAL_FAMILIES and f != "ride":
            shelled = any(family_of(m) in SHELL_FAMILIES for m in tick_index.get(n["ppq"], []))
            if shelled:
                v += 3   # additive, not x1.12 -- the multiply overshot the ceiling
        this_jit = jit * (1.5 if f in CYMBAL_FAMILIES else 1.0)
        if in_fill:
            # Only a whisper inside a fill, and capped, so the random garnish can
            # never swamp the ramp and leave the peak softer than its neighbour.
            this_jit *= 0.2
            g = vrng.gauss(0, this_jit)
            v += max(-1.5, min(1.5, g))
        else:
            v += vrng.gauss(0, this_jit)
        # Re-resolve lo/hi after blast snare band swap.
        if n["index"] in blast_notes and f in ("snare_center", "snare_rim", "snare_flam") and blast_snare_band:
            lo, hi = blast_snare_band
        new_vel[n["index"]] = _clamp(v, lo, hi)

    # ---- fill crescendo guarantee. A fill builds: velocity climbs to its peak
    # at the resolving hit, which must never read softer than the ones before it
    # (the "backwards fill" bug). The crescendo is a RUN-order property across
    # every voice in the fill, so it is enforced here in one run-aware pass --
    # and fill notes are then held OUT of the per-pitch golden rule below, which
    # would otherwise scramble the shape by nudging individual drums up to
    # separate their own repeats. This pass does that separation itself: no hit
    # dips below the running peak (crescendo), and successive hits on the SAME
    # drum keep a >=2 gap (no repeat), pushing up so the build is preserved.
    for run in fills:
        peak = None
        last_by_pitch = {}
        raw = {}
        for n in run:
            v = new_vel[n["index"]]
            if peak is not None and v < peak:
                v = peak                       # non-decreasing: the crescendo
            lp = last_by_pitch.get(n["pitch"]) if no_repeat else None
            if lp is not None and v - lp < 2:
                v = lp + 2                     # same drum: not the same value twice
            raw[n["index"]] = v
            peak = max(peak, v) if peak is not None else v
            last_by_pitch[n["pitch"]] = v
        # A long fill climbs past the top of a narrow band (Monarch toms are
        # 101-115). Clamping it there flattened the end into a plateau, and the
        # no-repeat backstop then knocked the last hit DOWN. Instead, squeeze
        # the climb to fit the band, so it still rises all the way to the end.
        by_band = {}
        for n in run:
            _, lo, hi = band.get(family_of(n), band["other"])
            by_band.setdefault((lo, hi), []).append(n["index"])
        for (lo, hi), idxs in by_band.items():
            base = min(raw[i] for i in idxs)
            top = max(raw[i] for i in idxs)
            scale = (hi - base) / (top - base) if top > hi > base else 1.0
            for i in idxs:
                new_vel[i] = _clamp(base + (raw[i] - base) * scale, lo, hi)

    # ---- golden rule: no drummer hits the same drum at the same velocity twice
    # in a row. Enforce a real gap between consecutive hits on the SAME pitch,
    # in time order. This is the rule the whole system is built on, so it is a
    # hard backstop that runs at every amount, not a random flourish.
    by_pitch = {}
    for n in ordered:
        by_pitch.setdefault(n["pitch"], []).append(n)
    MIN_GAP = max(2, golden_gap)
    for pitch, lst in (by_pitch.items() if no_repeat else ()):
        lst.sort(key=lambda n: n["ppq"])
        f = family_of(lst[0])
        _, lo, hi = band.get(f, band["other"])
        if hi - lo < MIN_GAP:
            continue   # band too narrow to separate; leave as-is
        prev = None
        for n in lst:
            v = new_vel[n["index"]]
            # Fill notes are shaped by the crescendo pass above; leave them be,
            # but carry the value forward as `prev` so a groove hit right after a
            # fill is still separated from the fill's last hit on this drum.
            if n["index"] in fill_notes:
                prev = v
                continue
            if prev is not None and abs(v - prev) < MIN_GAP:
                # a varied (deterministic) magnitude, so forced separations do
                # not settle into a mechanical two-value sawtooth.
                mag = MIN_GAP + (n["index"] * 2654435761 + pitch) % 5   # 3..7
                v = _clamp(prev + mag if v >= prev else prev - mag, lo, hi)
                if abs(v - prev) < MIN_GAP:
                    # clamping collapsed the gap (both at a bound) -> push the
                    # other way, still inside the band. This is the step the
                    # first cut was missing, which left crashes stacked at 125.
                    v = _clamp(prev - mag if prev >= hi - MIN_GAP else prev + mag, lo, hi)
                new_vel[n["index"]] = v
            prev = v

    # ---- final no-repeat guarantee, through the SHARED implementation in
    # drumgen.goldenrule -- the one place the rule lives, so a hand-rolled pass
    # can import the same backstop instead of reimplementing (and missing) it.
    # The >=3 pass above leaves fill notes to the crescendo; this hard floor
    # catches the single exact repeat that can survive where two fills meet on
    # one drum. A 1-unit nudge is inaudible and cannot invert a crescendo.
    pitch_bands = {}
    for pitch, lst in by_pitch.items():
        _, lo, hi = band.get(family_of(lst[0]), band["other"])
        pitch_bands[pitch] = (lo, hi)
    if no_repeat:
        new_vel = goldenrule.enforce(ordered, new_vel, pitch_bands,
                                     min_gap=goldenrule.HARD_FLOOR_GAP)

    # ---- timing pass: one offset per tick (unison lock), preserve duration ---
    trng = random.Random(seed + 1)
    tsigma = amount / 100.0 * 0.28 * sixteenth   # amount 25 -> ~0.07 x 16th
    cap = 2.0 * tsigma                            # clamp the tail to ~2 sigma
    offset_by_tick = {}

    def tick_offset(tick):
        if tick not in offset_by_tick:
            if amount == 0 or trng.random() < 0.15:
                o = 0.0
            else:
                o = trng.gauss(-0.04 * tsigma, tsigma)
                o = max(-cap, min(cap, o))
            offset_by_tick[tick] = o
        return offset_by_tick[tick]

    moved = {}
    for n in ordered:
        f = family_of(n)
        if f in NO_MOVE_FAMILIES:
            continue
        o = int(round(tick_offset(n["ppq"])))
        if o == 0:
            continue
        ns = n["ppq"] + o
        if ns < 0:
            ns = 0
        ne = n["end_ppq"] + o
        if ne <= ns:
            ne = ns + max(1, n["end_ppq"] - n["ppq"])
        moved[n["index"]] = (ns, ne)

    # ---- assemble edits + summary -----
    edits = []
    for n in ordered:
        e = {"index": n["index"], "velocity": new_vel[n["index"]]}
        if n["index"] in moved:
            e["new_ppq"], e["new_end_ppq"] = moved[n["index"]]
        edits.append(e)

    fam_counts = {}
    for n in ordered:
        fam_counts[family_of(n)] = fam_counts.get(family_of(n), 0) + 1
    moves = [abs(moved[n["index"]][0] - n["ppq"]) for n in ordered
             if n["index"] in moved]
    summary = {
        "notes": len(ordered),
        "velocity_edits": len(edits),
        "position_edits": len(moved),
        "amount": amount,
        "seed": seed,
        "families": fam_counts,
        "fills": len(fills),
        "fill_notes": len(fill_notes),
        "blasts": len(blasts),
        "blast_notes": len(blast_notes),
        "unclassified": fam_counts.get("other", 0),
        "style": _taste.name(style),
        "meter": _meter.label(meter) if meter else "4/4",
        "max_move_ticks": max(moves) if moves else 0,
        "mean_move_ticks": round(sum(moves) / len(moves), 2) if moves else 0,
    }
    return {"edits": edits, "summary": summary}
