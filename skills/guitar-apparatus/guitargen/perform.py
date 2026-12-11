"""Turn a riff spec into a humanized guitar/bass performance (notes + CC).

Same taste philosophy as the drum apparatus' humanize: a deterministic musical
contour carries the dynamics, and randomness is only garnish that keeps the part
off the grid. What a drummer's metric accents are, a guitarist's are too —
downbeats and the syncopated pushes land harder; ghosted chugs sit back; a
let-ring opens up. On top of that, two things specific to a virtual guitar:

  * **Articulation keyswitches.** A keyswitched map (Argent) picks sustain /
    mute / rake / pinch / power-chord from its instrument file. Mute depth is
    the played note's velocity (pm1–pm5). A plain map sends no keyswitches. The
    mod wheel is only for maps that set `modwheel_mute`.
  * **Double-tracking width.** argent-l and argent-r play the *same* riff with
    *different* seeds. Two independently-humanized takes is exactly how a real
    double-tracked rhythm gets its width — not a stereo copy, two performances.

A riff spec is a plain dict (see riffs.py). Pure and deterministic:
same (spec, map, seed, style) -> same events. Taste (velocity bands of the
open articulations, the default chug depth, the 12 ms / 3 ms rules) comes from
the active style's "guitar" section; the tables below are the metal values.
"""
import random
import sys
from dataclasses import dataclass

from .maps import get_map, MODWHEEL
from . import harmony
from composer import artic


@dataclass
class _Planned:
    """One planned hit, carried between the velocity/no-repeat/emit passes.
    Named fields (not a positional tuple) so a reorder can't silently scramble
    the golden-velocity pass. `tick` is the pre-humanize base tick; `vel` is
    mutated in place by the no-repeat pass."""
    hit: dict
    tick: int
    pitch: int
    vel: int
    art: str
    depth: object      # int mod-wheel value, or None
    dur: int
    ks_slot: object    # articulation-slot name, or None (bass)
    slide: bool = False   # authored `~`: slide INTO this note
    slurred: bool = False  # the previous note is held through this attack
    opens_legato: bool = False  # this note is held across the next attack
    extra: tuple = ()  # the other notes of a voiced chord, low to high

def _pm(depth):
    """(center, lo, hi) for one Argent palm-mute layer. Splits are UNVERIFIED."""
    lo, hi = artic.PM_DEPTH[depth]
    return ((lo + hi) // 2, lo, hi)


# articulation -> (velocity center, lo, hi). Chugs live loud but with headroom so
# the contour + jitter spread them across a band instead of piling at the top.
# Palm-mute arts use artic.PM_DEPTH (the played note's velocity IS the mute
# layer). The default chug is pm5, the half-muted top band: the layer splits
# are UNVERIFIED, and the previous floor of 96 was chosen to stay out of the
# scrape zone (pm1). pm5 (106-122) sits entirely above that floor.
ART_VEL = {
    "mute":     _pm(5),
    "pm1":      _pm(1),
    "pm2":      _pm(2),
    "pm3":      _pm(3),
    "pm4":      _pm(4),
    "pm5":      _pm(5),
    "accent":   (116, 104, 127),
    "sustain":  (104, 90, 122),
    "let_ring": (108, 94, 124),
    "ghost":    _pm(1),
    "mute_ring": _pm(5),
    "chord":    (112, 100, 127),
    "pinch":    (108, 100, 118),
    "rake":     (106, 100, 114),
    "staccato": (108, 96, 120),
    "tremolo":  (108, 96, 120),
    "choke":    (108, 96, 120),
    "nat_harm": (100, 90, 112),
    "art_harm": (100, 90, 112),
    "tapping":  (96, 85, 110),
    "chart_chord": (112, 100, 127),
}

# Which keyswitch SLOT the instrument should be in for a given hit. Argent mutes
# via keyswitch (not mod wheel): a chug is the Mute keyswitch, a ring is Sustain.
# When the map allows power chords, a ROOT accent becomes a palm-muted power chord
# and a ROOT hold a ringing power chord (Argent auto-voices root+5th+octave from
# the single root note); fast root chugs stay single-note, and melodic notes
# (non-root) always stay single so a lead line reads as a line, not chords.
# Arts that are a keyswitch of their own, not a mute/sustain choice.
_DIRECT_KS = {
    "pinch": "pinch_harmonic",
    "rake": "rake",
    "staccato": "staccato",
    "tremolo": "tremolo",
    "choke": "choke",
    "nat_harm": "nat_harmonic",
    "art_harm": "art_harmonic",
    "tapping": "tapping",
}
# Palm-mute layers. Ghost is pm1 (very muted); the default chug is pm5.
_PM_ARTS = {"mute", "ghost", "mute_ring", "pm1", "pm2", "pm3", "pm4", "pm5"}
# These hold to MUTE_HOLD_MS before the next pick. Everything else that is not
# a deliberate slur is only clamped to NONLEGATO_CLAMP_MS.
_MUTE_HOLD_ARTS = _PM_ARTS | {"accent"}


def engine_for(gm, is_bass):
    """keyswitch (guitar), keyswitch_bass, or plain."""
    engine = gm.get("engine")
    if engine:
        return engine
    if is_bass:
        return "plain"
    return "keyswitch" if gm.get("ks_notes") else "plain"


# Riff arts -> Umansky keyswitch slot. Finger (0) is the default and is re-sent
# after a ghost. A `~` slide is handled separately (force string + slide KS).
_UMANSKY_ART = {
    "ghost": "ghost", "mute": "finger", "accent": "finger", "sustain": "finger",
    "let_ring": "finger", "chord": "finger", "mute_ring": "finger",
    "staccato": "finger", "pinch": "harmonic", "nat_harm": "harmonic",
    "art_harm": "harmonic", "tapping": "hammer_pull",
}


def _umansky_slot(art):
    return _UMANSKY_ART.get(art, "finger")


def ks_slot_for(art, is_root, power_chords):
    if art in _DIRECT_KS:
        return _DIRECT_KS[art]
    ring = art in ("sustain", "let_ring")
    # A CHORD token asks for a power chord at whatever degree it names — Argent
    # voices root+5th+octave off any single note, so the old "only the open root
    # can be a chord" rule was our limit, not the instrument's. That rule is what
    # kept a part from moving harmonically at all.
    if art == "chord":
        return "pwr_sustain" if power_chords else "sustain"
    if power_chords and is_root:
        if art == "accent":
            return "pwr_mute"
        if ring:
            return "pwr_sustain"
    if art in _PM_ARTS or art == "accent":
        return "mute"
    return "sustain" if ring else "mute"   # else: mute, ghost, melodic/chug

# articulation -> mod-wheel palm-mute depth center, used ONLY on maps that mute
# via the mod wheel (map flag modwheel_mute). Off for the Hydra.
ART_MUTE = {
    "mute": 116, "accent": 96, "sustain": 10, "let_ring": 4, "ghost": 122,
}

# articulation -> note length as a fraction of its authored step length. A chug
# holds almost all the way to the next attack: under the palm the string keeps
# sounding between picks, and that continuous body is what carries one chug into
# the next. 0.55 (the old value) cut every chug to ~44ms at 188 and left silence
# behind it — all attack, no note, which is the "stabby / pick-scrapey" sound
# David called out (2026-08-27). The legato pass still trims to one tick before
# the next attack, so a same-pitch chug re-picks cleanly instead of flamming.
# A ghost stays a dead click.
ART_LEN = {
    # Fractions are the authored body BEFORE the 12 ms / 3 ms rules. A contiguous
    # mute is then shortened to end MUTE_HOLD_MS before the next onset; a
    # non-slur is never allowed closer than NONLEGATO_CLAMP_MS. Ghosts and
    # staccato stay short (a ghost is a click; staccato is ~55% of its slot).
    "mute": 0.95, "accent": 0.95, "sustain": 1.0, "let_ring": 1.0, "ghost": 0.4,
    "mute_ring": 1.0, "chord": 1.0,
    "pm1": 0.95, "pm2": 0.95, "pm3": 0.95, "pm4": 0.95, "pm5": 0.95,
    "pinch": 1.0, "rake": 1.0, "tremolo": 1.0, "nat_harm": 1.0, "art_harm": 1.0,
    "staccato": 0.55, "choke": 0.45, "tapping": 1.0, "chart_chord": 1.0,
}

NO_REPEAT_GAP = 4        # successive same-pitch chugs differ by at least this
KS_TICKS = 16            # keyswitch note length
KS_LEAD = 8              # place a keyswitch/CC this many ticks before its note

# --- legato: the difference between a LINE and a row of stabs ---------------
# A ringing note's written length ends exactly ON the next onset, and the SMF
# writer emits note-off before note-on at the same tick. So Shreddage sees two
# separate notes and PICKS both — every note in the part gets a fresh attack, no
# matter how good the dynamics are. That is the "stabby, nothing leads into the
# next" sound. Holding the note past the next attack instead makes the engine
# slur (hammer-on / pull-off), which is how a phrase actually connects.
LEGATO_OVERLAP = 30      # ticks the outgoing note hangs past the next attack
LEGATO_MAX_GAP = 8       # steps: further apart than this and it is a new phrase
_LEGATO_ARTS = {"sustain", "let_ring", "mute_ring"}
# a slurred note is not re-picked, so it should not land at full pick velocity
SLUR_VEL_DROP = 8


def _clamp(v, lo, hi):
    return int(round(max(lo, min(hi, v))))


def _clamp_art(art, vel, table=None):
    """Keep a velocity inside that articulation's band.

    A slur or a dyad drops the velocity. On a palm-mute layer the drop must
    not cross into the next pm band.
    """
    table = table or ART_VEL
    _center, lo, hi = table.get(art, table["mute"])
    return _clamp(vel, lo, hi)


def _style():
    """The active style's guitar section ({} when styles.py is missing)."""
    try:
        if str(artic.REPO) not in sys.path:
            sys.path.insert(0, str(artic.REPO))
        import styles
    except ImportError:
        return {}
    return styles.section("guitar")


def art_vel(gm, style=None):
    """ART_VEL for one map under one style.

    Palm-mute layers come from the map's own bands (Argent's when the map has
    none, as before). ghost = the most muted layer, mute_ring = the least, the
    default chug (`x`) = the style's default_chug. Style art_vel entries
    replace the open-articulation bands.
    """
    style = _style() if style is None else style
    table = dict(ART_VEL)
    bands = artic.instrument_spec(gm["instrument"])["pm"] or artic.PM_DEPTH

    def pm(depth):
        lo, hi = bands[depth]
        return ((lo + hi) // 2, lo, hi)
    for d in bands:
        table[f"pm{d}"] = pm(d)
    table["ghost"] = pm(min(bands))
    table["mute_ring"] = pm(max(bands))
    chug = str(style.get("default_chug", f"pm{max(bands)}"))
    depth = int(chug[2:]) if chug.startswith("pm") and chug[2:].isdigit() else max(bands)
    table["mute"] = pm(min(max(bands), max(min(bands), depth)))
    for art, band in (style.get("art_vel") or {}).items():
        table[art] = tuple(int(x) for x in band)
    return table


def _occupied_steps(hits):
    return {h["step"] for h in hits}


def perform(spec, map_name, *, seed=0x5152, is_bass=False):
    """Render one performance of a riff spec. Returns (events, info).

    events: smf event dicts (notes + cc). info: counts for the summary line.
    """
    gm = get_map(map_name)
    style = _style()
    vel_table = art_vel(gm, style)
    ppq = int(spec.get("ppq", 480))
    steps_per_bar = int(spec.get("steps_per_bar", 16))
    num, den = spec.get("meter", (4, 4))              # bar = num/den of a whole note
    bar_ticks = ppq * 4 * num // den
    step_ticks = bar_ticks // steps_per_bar          # 16th grid -> ppq/4
    low = int(spec.get("low_string_override", gm["low_string"]))
    hits = sorted(spec["hits"], key=lambda h: h["step"])
    occupied = _occupied_steps(hits)

    vrng = random.Random(seed)
    trng = random.Random(seed ^ 0x9E3779B9)
    mrng = random.Random(seed ^ 0x2545F491)

    tsigma = spec.get("timing_sigma", 0.06) * step_ticks  # micro-timing spread
    tcap = 2.0 * tsigma
    tbias = spec.get("timing_bias", 0.0) * step_ticks      # +behind, -ahead

    events = []
    ks_notes = gm.get("ks_notes") or {}
    modwheel_mute = bool(gm.get("modwheel_mute"))
    power_chords = bool(gm.get("power_chords"))
    engine = engine_for(gm, is_bass)
    guitar_voicing = not is_bass and gm.get("role", "guitar") == "guitar"
    prev_voicing = None

    # ---- pass 1: per-hit velocity from the deterministic contour -------------
    phrase_steps = steps_per_bar * max(1, int(spec.get("phrase_bars", 4)))
    planned = []
    for h in hits:
        step = int(h["step"])
        art = h.get("art", "mute")
        interval = int(h.get("interval", 0))
        pitch = low + interval
        base_tick = step * step_ticks
        extra = ()
        pc5 = False

        # A chart chord (`*`) plays the chord sounding at this step: a real
        # voicing, or the library's own power chord for a 5 chord.
        if art == "chart_chord" and guitar_voicing:
            chord = harmony.chord_at(spec.get("chords"), step)
            if chord is None:
                raise ValueError("a `*` cell plays the chord chart, but the riff has "
                                 "no chords (pass --chords or an @chords line)")
            pc5 = chord["quality"] == "5" and power_chords
            if pc5:
                pitch = harmony.fold((chord["root_pc"] - gm["pitch_offset"]) % 12, low)
            else:
                voicing = harmony.voice(chord, dict(gm, low_string=low), prev_voicing)
                prev_voicing = voicing
                pitch, extra = voicing[0], tuple(voicing[1:])
        elif art == "chord" and guitar_voicing and not power_chords:
            # No power-chord keyswitch: write the fifth and octave out.
            extra = tuple(p for p in (pitch + 7, pitch + 12) if p <= gm.get("top", 127))

        c, lo, hi = vel_table.get(art, vel_table["mute"])
        v = float(c)
        pos = step % steps_per_bar
        downbeat = (pos == 0)
        quarter = (pos % 4 == 0)
        eighth_off = (pos % 4 == 2)
        # a "push": an onset on an off-16th with a rest right before it, driving
        # into the next beat — a guitarist leans on those.
        push = (pos % 2 == 1) and ((step - 1) not in occupied)

        if art == "accent":
            v += 4
        if downbeat:
            v += 6
        elif quarter:
            v += 4
        elif eighth_off:
            v += 2
        if push:
            v += 5
        if art == "ghost":
            v -= 4

        # phrase arc: a player builds ACROSS bars, not inside each one. Without
        # this the contour resets every bar and eight bars read as eight
        # unrelated loops instead of one four-bar phrase going somewhere.
        ppos = (step % phrase_steps) / phrase_steps
        v += 6.0 * ppos - 2.0
        if step % phrase_steps == 0:
            v += 4                       # top of the phrase lands hardest

        v += vrng.gauss(0, 5.0)          # garnish only
        vel = _clamp(v, lo, hi)

        # mod-wheel palm-mute depth (only used when the map mutes via mod wheel)
        if is_bass or not modwheel_mute:
            depth = None
        else:
            depth = _clamp(ART_MUTE.get(art, 100) + mrng.randint(-4, 4), 0, 127)

        if engine == "keyswitch_bass":
            ks_slot = _umansky_slot(art)
        elif is_bass or not gm.get("keyswitches", bool(ks_notes)):
            ks_slot = None
        elif art == "chart_chord":
            ks_slot = "pwr_sustain" if pc5 else "sustain"
        else:
            ks_slot = ks_slot_for(art, interval == 0, power_chords)

        # a TIED note is held for its full written value even when it is a mute —
        # a chug that rings out for a dotted 8th is a note value, not a blip.
        frac = 1.0 if h.get("hold") else ART_LEN.get(art, 0.55)
        dur = max(1, int(round(int(h.get("len_steps", 1)) * step_ticks * frac)))
        planned.append(_Planned(h, base_tick, pitch, vel, art, depth, dur,
                                ks_slot, slide=bool(h.get("slide")), extra=extra))

    # ---- golden no-repeat: never the same velocity twice in a row on one pitch
    by_pitch = {}
    for p in planned:
        by_pitch.setdefault(p.pitch, []).append(p)
    for pitch, lst in by_pitch.items():
        lst.sort(key=lambda p: p.tick)
        prev = None
        for p in lst:
            # Each note stays inside ITS articulation's band. Using the first
            # hit's band pulled a later ghost up into a chug, or a chug down
            # into the scrape layer, whenever the two shared a pitch.
            _, lo, hi = vel_table.get(p.art, vel_table["mute"])
            v = _clamp(p.vel, lo, hi)
            if prev is not None and abs(v - prev) < NO_REPEAT_GAP:
                mag = NO_REPEAT_GAP + (p.tick * 2654435761 + pitch) % 5   # 4..8
                v = _clamp(prev + mag if v >= prev else prev - mag, lo, hi)
                if abs(v - prev) < NO_REPEAT_GAP:
                    v = _clamp(prev - mag if prev >= hi - NO_REPEAT_GAP
                               else prev + mag, lo, hi)
                p.vel = v
            else:
                p.vel = v
            prev = p.vel

    # ---- pass 2: emit CC (mod wheel) + notes with micro-timing --------------
    # one timing offset per tick so a dyad's two notes stay locked together.
    toff = {}

    def tick_offset(t):
        if t not in toff:
            o = 0.0 if trng.random() < 0.12 else trng.gauss(0, tsigma)
            toff[t] = max(-tcap, min(tcap, o))
        return toff[t]

    # Resolve every final tick BEFORE deciding durations: whether one note reaches
    # the next depends on where the next one actually lands after micro-timing,
    # not where it was written. Doing this in one pass used to leave the overlap
    # up to the RNG, so legato happened by accident or not at all.
    for p in planned:
        p.tick = max(0, p.tick + int(round(tick_offset(p.tick) + tbias)))

    # ---- legato pass: hold ringing notes THROUGH the next attack ------------
    # Lengths: a mute ends mute_hold_ms before the next pick, and every
    # non-slur ends at least nonlegato_clamp_ms before the next onset (12 / 3
    # by default, from the style). Both are absolute time, so they need the
    # tempo the SMF will be played at.
    bpm = float(spec.get("tempo") or 120)
    hold_ms, clamp_ms = artic.length_rules()
    hold_ticks = artic.ms_to_ticks(hold_ms, bpm, ppq)
    clamp_ticks = artic.ms_to_ticks(clamp_ms, bpm, ppq)
    strum_ticks = max(1, int(round(artic.ms_to_ticks(harmony.STRUM_MS, bpm, ppq))))
    legato = bool(gm.get("legato")) and not is_bass
    for i, p in enumerate(planned):
        nxt = planned[i + 1] if i + 1 < len(planned) else None
        if nxt is None:
            continue
        # Bass never slurs, including a Nolly line that inherited a guitar
        # slide flag. Umansky slides are a keyswitch plus force-string, not
        # an overlapping hammer.
        slur = (not is_bass) and nxt.pitch != p.pitch and (nxt.slide or (
            legato and p.art in _LEGATO_ARTS and nxt.art in _LEGATO_ARTS
            and (nxt.tick - p.tick) <= LEGATO_MAX_GAP * step_ticks))
        if slur:
            p.dur = max(1, nxt.tick - p.tick + LEGATO_OVERLAP)
            p.opens_legato = True
            nxt.slurred = True
            # a slurred note is fretted, not picked — it must not land like an attack
            nxt.vel = _clamp_art(nxt.art, nxt.vel - SLUR_VEL_DROP, vel_table)
        else:
            # Mutes hold until 12 ms before the next pick, but a chug before a
            # rest keeps its authored length (MUTE_CARRY) instead of filling
            # the gap. Then every non-slur is clamped to end 3 ms early so a
            # same-pitch chug re-picks instead of flamming.
            if p.art in _MUTE_HOLD_ARTS:
                target = nxt.tick - p.tick - hold_ticks
                p.dur = max(1, min(p.dur, int(round(target))))
            lim = nxt.tick - p.tick - clamp_ticks
            if p.dur > lim:
                p.dur = max(1, int(round(lim)))

    last_sig = None
    last_depth = None
    legato_on = None
    legato_keys = "legato_on" in ks_notes and "legato_off" in ks_notes
    slide_mode = gm.get("slide_mode")
    for p in planned:
        tick = p.tick

        # Legato on (Argent 114) before a slur, legato off (115) on the next
        # picked note. A phrase with no slurs leaves the library default alone.
        if legato_keys and (p.opens_legato or p.slurred) and legato_on is not True:
            ks_pitch, ks_vel = ks_notes["legato_on"]
            events.append({"type": "note", "tick": max(0, tick - KS_LEAD - 4),
                           "pitch": ks_pitch, "vel": ks_vel,
                           "dur": KS_TICKS, "chan": 0})
            legato_on = True
        elif legato_keys and legato_on is True and not (p.opens_legato or p.slurred):
            ks_pitch, ks_vel = ks_notes["legato_off"]
            events.append({"type": "note", "tick": max(0, tick - KS_LEAD - 4),
                           "pitch": ks_pitch, "vel": ks_vel,
                           "dur": KS_TICKS, "chan": 0})
            legato_on = False

        # slide INTO this note. An into-next slide (Argent): the slide KS just
        # ahead of the attack. A force-string slide (Umansky): force-string
        # key, then the slide articulation. Both land before the note they
        # govern.
        force_slide = p.slide and slide_mode == "force_string"
        if p.slide and slide_mode == "into_next" and "slide" in ks_notes:
            sl_pitch, sl_vel = ks_notes["slide"]
            events.append({"type": "note", "tick": max(0, tick - KS_LEAD - 2),
                           "pitch": sl_pitch, "vel": sl_vel,
                           "dur": KS_TICKS, "chan": 0})
        elif force_slide:
            events.append({"type": "note", "tick": max(0, tick - KS_LEAD - 2),
                           "pitch": artic.force_string_for(p.pitch, gm["instrument"]),
                           "vel": gm.get("force_vel", 100),
                           "dur": KS_TICKS, "chan": 0})
            if "slide" in ks_notes:
                sl_pitch, sl_vel = ks_notes["slide"]
                events.append({"type": "note", "tick": max(0, tick - KS_LEAD),
                               "pitch": sl_pitch, "vel": sl_vel,
                               "dur": KS_TICKS, "chan": 0})
                last_sig = (sl_pitch, sl_vel)

        # articulation keyswitch. Resend when the pitch OR the velocity changes,
        # so sustain -> rake -> pinch (all MIDI 0) actually switches, and so
        # Umansky re-sends finger (0) after a ghost. A KS sits a few ticks
        # before the note it governs. A momentary key is held for the note.
        if p.ks_slot is not None and p.ks_slot in ks_notes and not force_slide:
            ks_pitch, ks_vel = ks_notes[p.ks_slot]
            sig = (ks_pitch, ks_vel)
            momentary = gm.get("keyswitch_mode") == "momentary"
            if sig != last_sig or momentary:
                events.append({"type": "note", "tick": max(0, tick - KS_LEAD),
                               "pitch": ks_pitch, "vel": ks_vel,
                               "dur": p.dur + KS_LEAD if momentary else KS_TICKS,
                               "chan": 0})
                last_sig = sig

        # mod-wheel ride only on maps that mute that way
        if p.depth is not None and p.depth != last_depth:
            events.append({"type": "cc", "tick": max(0, tick - KS_LEAD),
                           "cc": MODWHEEL, "val": p.depth, "chan": 0})
            last_depth = p.depth

        events.append({"type": "note", "tick": tick, "pitch": p.pitch,
                       "vel": p.vel, "dur": p.dur, "chan": 0})

        # the rest of a voiced chord: strummed low to high, a little softer
        for k, xp in enumerate(p.extra, 1):
            off = k * strum_ticks
            events.append({"type": "note", "tick": tick + off, "pitch": xp,
                           "vel": _clamp_art(p.art, p.vel - 2 * k, vel_table),
                           "dur": max(1, p.dur - off), "chan": 0})

        dyad = p.hit.get("dyad")
        if dyad is not None:
            events.append({"type": "note", "tick": tick, "pitch": p.pitch + int(dyad),
                           "vel": _clamp_art(p.art, p.vel - 6, vel_table),
                           "dur": p.dur, "chan": 0})

    n_cc = sum(1 for e in events if e["type"] == "cc")
    info = {
        "notes": len(events) - n_cc,
        "ccs": n_cc,
        "bars": int(spec.get("bars", 0)),
        "seed": seed,
        "map": map_name,
        "low_string": low,
    }
    return events, info
