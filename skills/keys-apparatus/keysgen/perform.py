"""Chart + options -> a humanized keys performance (SMF event dicts).

    events, info = perform({"chords": "Am | F | C | G", "pattern": "pad"}, seed=7)

Pure and deterministic: the same spec and seed give the same events. Spec keys
(all optional except chords):

  chords        chart text (see chart.py)
  key, mode     for Roman numerals ("C", "A minor", "E phrygian")
  meter         "4/4" (default), "6/8", "7/8", ... ; groups "2+2+3"
  bars          loop or cut the chart to this many bars
  pattern       pad | block | arp | broken | stabs | strings | organ | ballad
  voicing       close | open | drop2 | spread | shell | rootless | power
  range         (lo, hi) or "C2-C6"; voices (default 4); bass (bool); center
  tempo, ppq    120, 480
  dynamic       ppp .. fff (default mf); phrase arc|cresc|decresc|flat;
                phrase_bars (default 4)
  feel          human (default) | quantized (no timing jitter, lean or roll)
  swing         0..1 (0 straight, 1 triplet); swing_unit 8 | 16
  roll          bool: spread each chord's attack upward over roll_ms
  pedal         bool: sustain pedal (CC64) changed at every chord
  style         style name for the taste values (default: the active style)
  pattern options: grid, rate, order, octaves, figure, swell, legato, tie,
                articulation, keyswitches
"""
import random

from . import feel
from .chart import parse_chart
from .patterns import PATTERNS, SECTIONS, Ctx
from .theory import ChartError, parse_key, parse_meter, parse_range
from .voicing import Voicer

DEFAULT_RANGE = {"spread": (36, 84), "shell": (36, 76), "power": (40, 76)}
NO_ROLL = {"organ", "strings", "stabs", "arp", "broken"}
PEDAL_DEFAULT = {"ballad"}


def _range(spec, voicing):
    r = spec.get("range")
    if r is None:
        return DEFAULT_RANGE.get(voicing, (36, 84) if spec.get("bass") else (48, 84))
    if isinstance(r, str):
        return parse_range(r)
    lo, hi = int(r[0]), int(r[1])
    if not 0 <= lo < hi <= 127 or hi - lo < 12:
        raise ChartError(f"range {lo}-{hi}: need 0 <= lo < hi <= 127, at least an octave")
    return lo, hi


def plan(spec, seed=0):
    """Parse, voice and pattern the chart. Returns the pattern Ctx, the raw
    notes and fixed events (before humanize)."""
    if not spec.get("chords"):
        raise ChartError("no chords given")
    meter = parse_meter(spec.get("meter") or "4/4", spec.get("groups"))
    ppq = int(spec.get("ppq") or 480)
    tonic, mode = (parse_key(spec["key"], spec.get("mode")) if spec.get("key")
                   else (None, "major"))
    spans, bars = parse_chart(spec["chords"], meter, tonic=tonic, mode=mode,
                              bars=spec.get("bars"), ppq=ppq)
    pattern = spec.get("pattern") or "pad"
    if pattern not in PATTERNS:
        raise ChartError(f"unknown pattern {pattern!r} (use {', '.join(PATTERNS)})")
    kind = spec.get("voicing") or ("spread" if pattern == "ballad" else "close")
    lo, hi = _range(spec, kind)
    taste = feel.taste(spec.get("style"))
    ctx = Ctx(spans, [], meter, ppq, float(spec.get("tempo") or 120), bars,
              dict(spec), taste, seed, lo, hi)
    if pattern == "strings":
        ctx.voiced = [None] * len(spans)
    else:
        v = Voicer(kind, lo, hi, int(spec.get("voices") or 4), bool(spec.get("bass")),
                   spec.get("center"))
        for s in spans:
            if s.chord is None:
                ctx.voiced.append(None)
                continue
            out = v.voice(s.chord)
            if out.revoiced:
                ctx.report.append({"bar": s.bar + 1, "chord": s.chord.symbol,
                                   "why": out.revoiced})
            ctx.voiced.append(out)
    notes, fixed = PATTERNS[pattern](ctx)
    return ctx, notes, fixed


def perform(spec, seed=0):
    """Render one performance. Returns (events, info)."""
    if spec.get("feel", "human") not in ("human", "quantized"):
        raise ChartError(f"feel {spec.get('feel')!r}: use human or quantized")
    if spec.get("phrase", "arc") not in feel.PHRASE_SHAPES:
        raise ChartError(f"phrase {spec.get('phrase')!r}: use {', '.join(feel.PHRASE_SHAPES)}")
    ctx, notes, fixed = plan(spec, seed)
    t, meter, ppq = ctx.taste, ctx.meter, ctx.ppq
    pattern = spec.get("pattern") or "pad"
    human = spec.get("feel", "human") == "human"
    center = feel.dynamic_center(t, spec.get("dynamic") or "mf")
    spread = t["vel_spread"]
    phrase_ticks = ctx.bar_ticks * int(spec.get("phrase_bars") or 4)
    shape = spec.get("phrase") or "arc"
    swing = float(spec.get("swing") or 0)
    if not 0 <= swing <= 1:
        raise ChartError("swing must be between 0 and 1")
    unit = ppq // (2 if str(spec.get("swing_unit") or "8") == "8" else 4)
    flat = pattern == "organ"
    piano = pattern not in ("organ", "strings")
    roll = bool(spec.get("roll")) and human and pattern not in NO_ROLL
    roll_ticks = ctx.ms(float(spec.get("roll_ms") or t["roll_ms"]))
    jitter = ctx.ms(t["jitter_ms"]) if human else 0
    lean = ctx.ms(t["lh_lag_ms"]) if human else 0

    vrng = random.Random(seed)
    trng = random.Random(seed ^ 0x9E3779B9)
    sigma = t["vel_sigma"] * (1.0 if human else 0.5)

    groups = {}
    for n in notes:
        groups.setdefault(n.group, []).append(n)
    tops = {gid: max(g, key=lambda n: n.pitch).pitch for gid, g in groups.items()
            if len(g) > 1}
    shift = {}
    for gid in sorted(groups):
        o = trng.gauss(0, jitter) if jitter else 0.0
        shift[gid] = max(-2 * jitter, min(2 * jitter, o))

    events = []
    for n in sorted(notes, key=lambda n: (n.tick, n.group, n.pitch)):
        if flat:
            vel = center
        else:
            v = center + feel.metric_weight(t, meter, n.tick % ctx.bar_ticks, ppq)
            v += feel.phrase_weight(t, shape, n.tick, phrase_ticks)
            if n.accent:
                v += t["accent"]
            if piano and tops.get(n.group) == n.pitch:
                v += t["top_voice"]
            if n.hand == "L":
                v -= 3
            v += vrng.gauss(0, sigma)
            vel = feel.clamp(v, max(1, center - spread), min(127, center + spread))
        tick = n.tick + feel.swing_offset(n.tick, unit, swing)
        tick += shift.get(n.group, 0)
        if n.hand == "L":
            tick += lean
        if roll:
            g = sorted(p.pitch for p in groups[n.group])
            if len(g) > 1:
                tick += roll_ticks * g.index(n.pitch) / (len(g) - 1)
        tick = max(0, int(round(tick)))
        end = max(tick + 1, n.tick + n.dur + int(round(shift.get(n.group, 0))))
        events.append({"type": "note", "tick": tick, "pitch": n.pitch, "vel": vel,
                       "dur": end - tick, "chan": n.chan})
    _no_overlap(events)
    played = list(events)
    events += [dict(e, chan=e.get("chan", 0)) for e in fixed]
    if spec.get("pedal", pattern in PEDAL_DEFAULT):
        events += _pedal(ctx)

    info = {
        "notes": len(played),
        "ccs": sum(1 for e in events if e["type"] == "cc"),
        "bars": ctx.bars,
        "meter": str(meter),
        "pattern": pattern,
        "voicing": None if pattern == "strings" else (spec.get("voicing") or
                                                      ("spread" if pattern == "ballad" else "close")),
        "range": ({n: [lo, hi] for n, lo, hi, _ in SECTIONS} if pattern == "strings"
                  else [ctx.lo, ctx.hi]),
        "used": [min(e["pitch"] for e in played), max(e["pitch"] for e in played)] if played else None,
        "revoiced": ctx.report,
        "seed": seed,
        "tempo": ctx.tempo,
    }
    return events, info


def _no_overlap(events):
    """A pitch never overlaps itself on one channel: trim the earlier note to
    end one tick before the next strike (legato overlaps between different
    pitches are kept)."""
    last = {}
    for e in sorted(events, key=lambda e: (e["tick"], e["pitch"])):
        k = (e["chan"], e["pitch"])
        prev = last.get(k)
        if prev is not None and prev["tick"] + prev["dur"] >= e["tick"]:
            prev["dur"] = max(1, e["tick"] - prev["tick"] - 1)
        last[k] = e


def _pedal(ctx):
    """Sustain pedal: lift at every chord change, press again just after."""
    out, catch = [], max(1, ctx.ppq // 8)
    for s in ctx.spans:
        if s.chord is None:
            continue
        out.append({"type": "cc", "tick": s.tick, "cc": 64, "val": 0, "chan": 0})
        out.append({"type": "cc", "tick": s.tick + catch, "cc": 64, "val": 127, "chan": 0})
    end = ctx.bars * ctx.bar_ticks
    out.append({"type": "cc", "tick": end, "cc": 64, "val": 0, "chan": 0})
    return out
