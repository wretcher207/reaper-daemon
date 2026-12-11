"""Tests for the keys apparatus: chart parser, voicings, patterns, strings,
humanize, determinism, SMF round trip and the CLI."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from keysgen import feel
from keysgen.chart import parse_chart
from keysgen.patterns import PATTERNS, SECTIONS, default_grid
from keysgen.perform import perform, plan
from keysgen.smf import parse_smf, write_smf
from keysgen.strings import voice as string_voice
from keysgen.theory import (QUALITIES, ChartError, parse_chord, parse_key, parse_meter,
                            parse_range, note_number)
from keysgen.voicing import Voicer, candidates, movement, pick

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
CLI = HERE / "keysgen.py"
PPQ = 480


def pcs(sym, key=None, mode=None):
    tonic, m = parse_key(key, mode) if key else (None, "major")
    c = parse_chord(sym, tonic, m)
    return sorted({(c.root + i) % 12 for i in c.intervals}), c


# ---- chord symbols -------------------------------------------------------

@pytest.mark.parametrize("suffix,ivs", [
    ("", (0, 4, 7)), ("m", (0, 3, 7)), ("5", (0, 7)), ("6", (0, 4, 7, 9)),
    ("m6", (0, 3, 7, 9)), ("7", (0, 4, 7, 10)), ("maj7", (0, 4, 7, 11)),
    ("m7", (0, 3, 7, 10)), ("m7b5", (0, 3, 6, 10)), ("dim", (0, 3, 6)),
    ("dim7", (0, 3, 6, 9)), ("aug", (0, 4, 8)), ("sus2", (0, 2, 7)),
    ("sus4", (0, 5, 7)), ("add9", (0, 4, 7, 14)), ("9", (0, 4, 7, 10, 14)),
    ("maj9", (0, 4, 7, 11, 14)), ("m9", (0, 3, 7, 10, 14)),
    ("11", (0, 7, 10, 14, 17)), ("13", (0, 4, 7, 10, 14, 21)),
    ("7b9", (0, 4, 7, 10, 13)), ("7#9", (0, 4, 7, 10, 15)),
    ("alt", (0, 4, 10, 13, 15, 20)), ("m11", (0, 3, 7, 10, 14, 17)),
    ("mmaj7", (0, 3, 7, 11)), ("7sus4", (0, 5, 7, 10)), ("69", (0, 4, 7, 9, 14)),
])
def test_every_quality_has_its_intervals(suffix, ivs):
    c = parse_chord("C" + suffix)
    assert c.root == 0 and c.intervals == ivs and c.bass == 0


def test_quality_table_is_covered():
    assert {"", "m", "5", "6", "m6", "7", "maj7", "m7", "m7b5", "dim", "dim7", "aug",
            "sus2", "sus4", "add9", "9", "maj9", "m9", "11", "13", "7b9", "7#9",
            "alt"} <= set(QUALITIES)


@pytest.mark.parametrize("sym,root", [("F#m7", 6), ("Bbmaj7", 10), ("Ebm", 3),
                                      ("Cb", 11), ("E#", 5), ("G#dim7", 8)])
def test_roots_with_accidentals(sym, root):
    assert parse_chord(sym).root == root


@pytest.mark.parametrize("alias,canon", [("CM7", "Cmaj7"), ("C-7", "Cm7"), ("Cø", "Cm7b5"),
                                         ("C°", "Cdim"), ("C+", "Caug"), ("Csus", "Csus4"),
                                         ("Cmin", "Cm"), ("C7alt", "Calt")])
def test_aliases(alias, canon):
    assert parse_chord(alias).intervals == parse_chord(canon).intervals


def test_slash_chord_sets_the_bass():
    c = parse_chord("C/E")
    assert c.root == 0 and c.bass == 4 and c.intervals == (0, 4, 7)
    d = parse_chord("C/D")
    assert 2 in d.pcs and d.bass == 2


@pytest.mark.parametrize("bad", ["H", "Cxyz", "c", "C/H", "", "C7/", "Q7"])
def test_bad_symbols_raise_clear_errors(bad):
    with pytest.raises(ChartError):
        parse_chord(bad)


# ---- Roman numerals ------------------------------------------------------

def test_roman_numerals_in_major():
    assert pcs("I", "C")[0] == [0, 4, 7]
    assert pcs("vi", "C")[0] == [0, 4, 9]          # A minor
    assert pcs("IV", "G")[1].root == 0
    assert pcs("ii7", "C")[1].intervals == (0, 3, 7, 10)
    assert pcs("V7", "C")[1].intervals == (0, 4, 7, 10)
    assert pcs("bVII", "C")[1].root == 10
    assert pcs("viiø7", "C")[1].intervals == (0, 3, 6, 10)
    assert pcs("vii°", "C")[1].intervals == (0, 3, 6)
    assert pcs("IVmaj7", "F")[1].root == 10


def test_roman_numerals_in_minor_and_modes():
    assert pcs("VI", "A", "minor")[1].root == 5          # F
    assert pcs("bVI", "A", "minor")[1].root == 5         # same F either way
    assert pcs("bVII", "Am")[1].root == 7                # G
    assert pcs("i", "E phrygian")[1].root == 4
    assert pcs("II", "E phrygian")[1].root == 5          # F, the phrygian II
    assert pcs("V7", "A", "harmonic_minor")[1].root == 4


def test_secondary_dominant_and_slash():
    c = pcs("V7/V", "C")[1]
    assert c.root == 2 and c.intervals == (0, 4, 7, 10)   # D7
    d = pcs("IV/A", "C")[1]
    assert d.root == 5 and d.bass == 9


def test_roman_needs_a_key():
    with pytest.raises(ChartError, match="key"):
        parse_chart("I | IV", parse_meter("4/4"))


def test_bad_key_and_mode():
    with pytest.raises(ChartError):
        parse_key("H")
    with pytest.raises(ChartError):
        parse_key("C", "bebop")


# ---- chart ----------------------------------------------------------------

def test_chart_bars_and_even_split():
    spans, bars = parse_chart("| C | Am F | G |", parse_meter("4/4"))
    assert bars == 3
    assert [(s.chord.symbol, s.tick, s.dur) for s in spans] == [
        ("C", 0, 1920), ("Am", 1920, 960), ("F", 2880, 960), ("G", 3840, 1920)]


def test_chart_explicit_counts_and_meter_counts():
    spans, _ = parse_chart("C:3 G:1", parse_meter("4/4"))
    assert [s.dur for s in spans] == [1440, 480]
    spans, _ = parse_chart("C:4 G", parse_meter("7/8"))       # eighth counts
    assert [s.dur for s in spans] == [960, 720]
    spans, _ = parse_chart("C D E", parse_meter("6/8"))
    assert [s.dur for s in spans] == [480, 480, 480]


def test_chart_repeat_rest_loop_and_cut():
    spans, bars = parse_chart("C | % | NC", parse_meter("3/4"), bars=5)
    assert bars == 5
    syms = [s.chord.symbol if s.chord else None for s in spans]
    assert syms == ["C", "C", None, "C", "C"]
    assert spans[4].tick == 4 * 1440
    spans, bars = parse_chart("C | D | E | F", parse_meter("4/4"), bars=2)
    assert [s.chord.symbol for s in spans] == ["C", "D"]


def test_chart_multiline_and_roman():
    spans, bars = parse_chart("I vi\n| IV V7 |", parse_meter("4/4"), tonic=7, mode="major")
    assert [s.chord.root for s in spans] == [7, 4, 0, 2] and bars == 2


@pytest.mark.parametrize("chart,msg", [
    ("C:3 G:3", "add up to 6"), ("C:4 G", "no counts left"), ("% | C", "nothing to repeat"),
    ("C || G", "empty"), ("", "empty"), ("C:x", "bad length"), ("C | Xm", "bar 2"),
])
def test_chart_errors(chart, msg):
    with pytest.raises(ChartError, match=msg):
        parse_chart(chart, parse_meter("4/4"))


# ---- meters and ranges -----------------------------------------------------

@pytest.mark.parametrize("text,bar_ticks,groups", [
    ("4/4", 1920, (1, 1, 1, 1)), ("3/4", 1440, (1, 1, 1)), ("6/8", 1440, (3, 3)),
    ("12/8", 2880, (3, 3, 3, 3)), ("5/4", 2400, (3, 2)), ("7/8", 1680, (2, 2, 3)),
])
def test_meters(text, bar_ticks, groups):
    m = parse_meter(text)
    assert m.bar_ticks(PPQ) == bar_ticks and m.groups == groups
    assert m.bar_quarters * PPQ == bar_ticks


def test_meter_grouping_and_errors():
    assert parse_meter("7/8", "3+2+2").group_starts(PPQ) == [0, 720, 1200]
    for bad in ("4", "4/3", "7/8:x"):
        with pytest.raises(ChartError):
            parse_meter(bad)
    with pytest.raises(ChartError):
        parse_meter("7/8", "3+3")


def test_ranges_and_note_names():
    assert note_number("C4") == 60 and note_number("A0") == 21 and note_number("C8") == 108
    assert parse_range("C2-C6") == (36, 84) and parse_range("21-108") == (21, 108)
    for bad in ("60-65", "x-y", "C4"):
        with pytest.raises(ChartError):
            parse_range(bad)


# ---- voicings ---------------------------------------------------------------

def test_voice_leading_picks_minimal_movement():
    v = Voicer("close", 48, 84, center=62, pull=0)
    first = v.voice(parse_chord("C")).right
    second = v.voice(parse_chord("F")).right
    cands = [c for c in candidates("close", parse_chord("F"), 48, 84)
             if min(c) >= 48 and max(c) <= 84]
    best = min(movement(first, c) for c in cands)
    assert movement(first, second) == best
    assert second == (60, 65, 69)            # C E G -> C F A, the textbook move


def test_pick_without_previous_goes_to_center():
    cands = [[48, 52, 55], [60, 64, 67], [72, 76, 79]]
    assert pick(cands, (), center=64) == [60, 64, 67]


def test_long_progression_stays_in_range_and_moves_little():
    chart = "C | Am | F | G7 | Em7 | A7 | Dm7 | G7 | Cmaj7 | Fmaj9 | Bm7b5 | E7b9"
    v = Voicer("close", 52, 76)
    prev = None
    for tok in chart.split("|"):
        out = v.voice(parse_chord(tok.strip()))
        assert all(52 <= p <= 76 for p in out.notes)
        if prev:
            assert movement(prev, out.right) <= 12
        prev = out.right


@pytest.mark.parametrize("kind", ["close", "open", "drop2", "spread", "shell", "rootless", "power"])
def test_every_voicing_respects_range(kind):
    v = Voicer(kind, 40, 80, bass=False)
    for sym in ("C", "Am7", "F#m7b5", "Bb13", "E7#9", "Dsus4", "G/B", "Abmaj9", "C5"):
        out = v.voice(parse_chord(sym))
        assert out.notes and all(40 <= p <= 80 for p in out.notes), (kind, sym, out)


def test_voicing_shapes():
    c = parse_chord("Cmaj7")
    close = Voicer("close", 48, 84).voice(c).right
    assert max(close) - min(close) < 12
    drop2 = Voicer("drop2", 36, 84).voice(c).right
    assert max(drop2) - min(drop2) > 12
    open_ = Voicer("open", 36, 84).voice(c).right
    assert max(open_) - min(open_) > 12
    shell = Voicer("shell", 36, 84).voice(c).right
    assert shell[0] % 12 == 0 and {p % 12 for p in shell} == {0, 4, 11}
    rootless = Voicer("rootless", 48, 84).voice(c).right
    assert 0 not in {p % 12 for p in rootless} and len(rootless) == 4
    power = Voicer("power", 36, 84).voice(parse_chord("E5")).right
    assert [p - power[0] for p in power] == [0, 7, 12]


def test_spread_has_left_hand_root_and_right_hand_chord():
    out = Voicer("spread", 36, 84).voice(parse_chord("Am7"))
    assert out.left[0] % 12 == 9 and max(out.left) < 60 <= min(out.right)
    assert {p % 12 for p in out.right} == {9, 0, 4, 7}


def test_slash_chord_is_the_lowest_voice():
    for kind in ("close", "open", "drop2"):
        out = Voicer(kind, 48, 84).voice(parse_chord("C/E"))
        assert out.notes[0] % 12 == 4, kind
    out = Voicer("spread", 36, 84).voice(parse_chord("C/G"))
    assert out.left[0] % 12 == 7


def test_bass_option_adds_a_note_below():
    out = Voicer("close", 36, 84, bass=True).voice(parse_chord("Dm7/C"))
    assert len(out.left) == 1 and out.left[0] % 12 == 0 and out.left[0] < min(out.right)


def test_revoice_is_reported_when_the_range_is_tight():
    out = Voicer("close", 60, 66, voices=4).voice(parse_chord("Cmaj7"))
    assert out.revoiced and all(60 <= p <= 66 for p in out.notes)
    ctx, _, _ = plan({"chords": "C | G", "voicing": "spread", "range": "48-62"})
    assert [(r["bar"], r["chord"]) for r in ctx.report] == [(2, "G")]   # C fits at 48


# ---- patterns: timing in 4/4, 6/8 and 7/8 ----------------------------------

def raw(pattern, meter, chords="C | F", **opts):
    ctx, notes, fixed = plan({"chords": chords, "meter": meter, "pattern": pattern, **opts})
    return ctx, sorted(notes, key=lambda n: (n.tick, n.pitch)), fixed


def onsets(notes):
    return sorted({n.tick for n in notes})


@pytest.mark.parametrize("meter", ["4/4", "6/8", "7/8"])
def test_pad_holds_each_chord_for_its_bar(meter):
    ctx, notes, _ = raw("pad", meter, tie=False)
    bt = ctx.bar_ticks
    assert onsets(notes) == [0, bt]
    assert all(n.dur == bt for n in notes)


def test_pad_ties_common_tones_and_legato_overlaps():
    ctx, notes, _ = raw("pad", "4/4", chords="C | Am")
    held = [n for n in notes if n.dur == 2 * ctx.bar_ticks]
    assert {n.pitch % 12 for n in held} == {0, 4}            # C and E ring through
    ctx, notes, _ = raw("pad", "4/4", chords="C | F#", legato=True)
    assert any(n.tick == 0 and n.dur > ctx.bar_ticks for n in notes)


def test_pad_swell_ramps_cc():
    ctx, _, fixed = raw("pad", "4/4", swell="cc11")
    vals = [e["val"] for e in fixed if e["tick"] < ctx.bar_ticks]
    assert all(e["cc"] == 11 for e in fixed)
    assert vals[0] < max(vals) and vals.index(max(vals)) > 0


@pytest.mark.parametrize("meter,expect", [
    ("4/4", [0, 480, 960, 1440]), ("6/8", [0, 720]), ("7/8", [0, 480, 960]),
])
def test_block_default_grid_hits_every_beat_group(meter, expect):
    ctx, notes, _ = raw("block", meter, chords="C")
    assert onsets(notes) == expect


@pytest.mark.parametrize("meter,grid,expect", [
    ("4/4", "x..x..x.", [0, 720, 1440]), ("6/8", "X.xx.x", [0, 480, 720, 1200]),
    ("7/8", "x.x.xx.", [0, 480, 960, 1200]),
])
def test_block_custom_grid_and_accents(meter, grid, expect):
    ctx, notes, _ = raw("block", meter, chords="C", grid=grid)
    assert onsets(notes) == expect
    if "X" in grid:
        assert all(n.accent for n in notes if n.tick == 0)


def test_block_hold_extends_a_hit():
    ctx, notes, _ = raw("block", "4/4", chords="C", grid="x---x...")
    first = [n for n in notes if n.tick == 0]
    assert all(n.dur == int(960 * 0.9) for n in first)


def test_grid_errors():
    with pytest.raises(ChartError, match="divide"):
        raw("block", "7/8", grid="x.x.x.x.x")
    with pytest.raises(ChartError, match="accent"):
        raw("block", "4/4", grid="x.o.")


@pytest.mark.parametrize("meter,expect", [
    ("4/4", [240, 720, 1200, 1680]), ("6/8", [240, 480, 960, 1200]),
    ("7/8", [240, 720, 1200, 1440]),
])
def test_stabs_default_offbeats_and_short(meter, expect):
    ctx, notes, _ = raw("stabs", meter, chords="C")
    assert onsets(notes) == expect
    assert all(n.dur <= ctx.ms(ctx.taste["stab_ms"]) for n in notes)


@pytest.mark.parametrize("meter", ["4/4", "6/8", "7/8"])
def test_arp_steps_fill_the_bar(meter):
    ctx, notes, _ = raw("arp", meter, chords="C", rate="16")
    bt = ctx.bar_ticks
    assert onsets(notes) == list(range(0, bt, 120))


def test_arp_orders_rates_octaves():
    _, notes, _ = raw("arp", "4/4", chords="C", rate="8", order="up", range="48-84")
    seq = [n.pitch for n in notes][:4]
    assert seq[0] < seq[1] < seq[2] and seq[3] == seq[0]
    _, notes, _ = raw("arp", "4/4", chords="C", rate="8", order="down")
    seq = [n.pitch for n in notes][:3]
    assert seq[0] > seq[1] > seq[2]
    _, notes, _ = raw("arp", "4/4", chords="C", rate="8", order="updown")
    seq = [n.pitch for n in notes][:5]
    assert seq[0] < seq[1] < seq[2] > seq[3] < seq[2] and seq[4] == seq[0]
    _, notes, _ = raw("arp", "4/4", chords="C", rate="8t")
    assert onsets(notes)[:3] == [0, 160, 320]
    _, notes, _ = raw("arp", "4/4", chords="C", rate="16", octaves=2, range="48-96")
    assert max(n.pitch for n in notes) - min(n.pitch for n in notes) > 12
    _, notes, _ = raw("arp", "4/4", chords="C", order="0 2 1")
    seq = [n.pitch for n in notes][:3]
    assert seq[0] < seq[2] < seq[1]
    _, a, _ = raw("arp", "4/4", chords="C", order="random")
    assert all(x.pitch != y.pitch for x, y in zip(a, a[1:]))
    with pytest.raises(ChartError):
        raw("arp", "4/4", rate="5")


@pytest.mark.parametrize("meter", ["4/4", "6/8", "7/8"])
def test_broken_alberti_eighths(meter):
    ctx, notes, _ = raw("broken", meter, chords="C")
    assert onsets(notes) == list(range(0, ctx.bar_ticks, 240))
    p = [n.pitch for n in notes][:4]
    assert p[0] < p[2] < p[1] and p[1] == p[3]          # low high mid high


def test_broken_waltz_in_three_and_six_eight():
    ctx, notes, _ = raw("broken", "3/4", chords="C", figure="waltz", voicing="spread",
                        range="36-84")
    assert onsets(notes) == [0, 480, 960]
    assert all(n.hand == "L" for n in notes if n.tick == 0)
    ctx, notes, _ = raw("broken", "6/8", chords="C", figure="waltz")
    assert onsets(notes) == [0, 720]


@pytest.mark.parametrize("meter,rh", [("4/4", [0, 480, 960, 1440]), ("6/8", [0, 720]),
                                       ("7/8", [0, 480, 960])])
def test_ballad_left_hand_and_right_hand(meter, rh):
    ctx, notes, _ = raw("ballad", meter, chords="C")
    right = sorted({n.tick for n in notes if n.hand == "R"})
    assert right == rh
    assert any(n.hand == "L" and n.tick == 0 for n in notes)


def test_organ_is_one_velocity():
    events, _ = perform({"chords": "C | F | G", "pattern": "organ"}, seed=3)
    assert len({e["vel"] for e in events if e["type"] == "note"}) == 1


# ---- strings -----------------------------------------------------------------

def test_string_sections_stay_in_their_ranges():
    prev = None
    for sym in ("Dm", "Bb", "F/A", "C", "Gm7", "A7", "Dm", "E7b9", "Fmaj9", "C5"):
        notes, _ = string_voice(parse_chord(sym), prev)
        for (name, lo, hi, _), p in zip(SECTIONS, notes):
            assert lo <= p <= hi, (sym, name, p)
        v1, v2, va, vc, cb = notes
        assert v1 > v2 > va >= vc and vc % 12 == parse_chord(sym).bass
        assert cb in (vc, vc - 12, vc - 24)
        prev = notes


def test_strings_channels_legato_cc_and_keyswitches():
    events, info = perform({"chords": "Dm | Bb | F | C", "pattern": "strings",
                            "keyswitches": {"legato": 24, "spiccato": 25}}, seed=1)
    notes = [e for e in events if e["type"] == "note" and e["pitch"] > 25]
    assert {e["chan"] for e in notes} == {0, 1, 2, 3, 4}
    ks = [e for e in events if e["type"] == "note" and e["pitch"] == 24]
    assert len(ks) == 5 and {e["chan"] for e in ks} == {0, 1, 2, 3, 4}
    for chan in range(5):
        first = min(e["tick"] for e in notes if e["chan"] == chan)
        assert all(k["tick"] < first for k in ks if k["chan"] == chan)
        assert any(c["cc"] == 1 and c["chan"] == chan for c in events if c["type"] == "cc")
    # a pitch change on one line overlaps the next note (legato)
    line = sorted((e for e in notes if e["chan"] == 0), key=lambda e: e["tick"])
    assert any(a["tick"] + a["dur"] > b["tick"] for a, b in zip(line, line[1:]))
    assert info["range"]["cb"] == [28, 55]


def test_strings_short_articulation_uses_the_grid():
    ctx, notes, _ = raw("strings", "6/8", chords="Dm", articulation="spiccato")
    assert onsets(notes) == [0, 720]
    with pytest.raises(ChartError, match="keyswitch"):
        raw("strings", "4/4", articulation="pizzicato", keyswitches={"legato": 24})


# ---- humanize ---------------------------------------------------------------

def test_determinism_and_seed_matters():
    spec = {"chords": "Am | F | C | G", "pattern": "block", "roll": True}
    assert perform(spec, seed=5) == perform(spec, seed=5)
    assert perform(spec, seed=5)[0] != perform(spec, seed=6)[0]


def test_quantized_feel_is_on_the_grid():
    events, _ = perform({"chords": "C | F", "pattern": "block", "feel": "quantized",
                         "roll": True}, seed=2)
    assert {e["tick"] for e in events if e["type"] == "note"} <= set(range(0, 3840, 480))


def test_human_feel_jitters_and_left_hand_lags():
    events, _ = perform({"chords": "C | F", "pattern": "pad", "voicing": "spread",
                         "tie": False}, seed=2)
    assert {e["tick"] for e in events} - {0, 1920}
    lag = feel.ms_to_ticks(feel.DEFAULTS["lh_lag_ms"], 120, PPQ)
    bar1 = [e for e in events if e["tick"] < 960]
    left = [e["tick"] for e in bar1 if e["pitch"] < 60]
    right = [e["tick"] for e in bar1 if e["pitch"] >= 60]
    assert left and right and abs(min(left) - min(right) - lag) <= 1


def test_roll_spreads_low_to_high():
    events, _ = perform({"chords": "C", "pattern": "pad", "roll": True, "roll_ms": 60,
                         "bars": 1}, seed=4)
    first = sorted((e for e in events if e["type"] == "note"), key=lambda e: e["pitch"])
    assert [e["tick"] for e in first] == sorted(e["tick"] for e in first)
    assert first[-1]["tick"] - first[0]["tick"] >= 40


def test_dynamic_moves_velocity_and_top_voice_leads():
    soft, _ = perform({"chords": "C | F | G | C", "pattern": "block", "dynamic": "pp"}, seed=1)
    loud, _ = perform({"chords": "C | F | G | C", "pattern": "block", "dynamic": "ff"}, seed=1)
    avg = lambda ev: sum(e["vel"] for e in ev) / len(ev)
    assert avg(soft) + 40 < avg(loud)
    ctx, notes, _ = raw("block", "4/4", chords="C")
    events, _ = perform({"chords": "C", "pattern": "block", "feel": "quantized"}, seed=1)
    by_tick = {}
    for e in events:
        by_tick.setdefault(e["tick"], []).append(e)
    tops = sum(max(g, key=lambda e: e["pitch"])["vel"] >= max(e["vel"] for e in g) - 2
               for g in by_tick.values())
    assert tops >= len(by_tick) - 1


def test_metric_weights_per_meter():
    t = feel.DEFAULTS
    m44, m68, m78 = parse_meter("4/4"), parse_meter("6/8"), parse_meter("7/8")
    assert feel.metric_weight(t, m44, 0, PPQ) > feel.metric_weight(t, m44, 960, PPQ)
    assert feel.metric_weight(t, m44, 480, PPQ) > feel.metric_weight(t, m44, 960, PPQ)  # backbeat
    assert feel.metric_weight(t, m68, 720, PPQ) > feel.metric_weight(t, m68, 240, PPQ)
    assert feel.metric_weight(t, m78, 960, PPQ) > feel.metric_weight(t, m78, 720, PPQ)


def test_swing_delays_offbeats():
    assert feel.swing_offset(240, 240, 1.0) == 80
    assert feel.swing_offset(480, 240, 1.0) == 0
    events, _ = perform({"chords": "C", "pattern": "arp", "rate": "8", "swing": 1,
                         "feel": "quantized", "bars": 1}, seed=1)
    assert sorted({e["tick"] for e in events})[:2] == [0, 320]


def test_pedal_on_ballad():
    events, _ = perform({"chords": "C | F", "pattern": "ballad"}, seed=1)
    ped = [e for e in events if e["type"] == "cc" and e["cc"] == 64]
    assert ped and ped[-1]["val"] == 0


def test_bad_options_raise():
    for spec in ({"chords": "C", "pattern": "polka"}, {"chords": "C", "voicing": "x"},
                 {"chords": "C", "dynamic": "loud"}, {"chords": "C", "feel": "drunk"},
                 {"chords": "C", "swing": 2}, {"chords": "C", "range": "60-62"}, {}):
        with pytest.raises((ChartError, ValueError)):
            perform(spec)


def test_style_section_is_read():
    t = feel.taste("neutral")
    assert t == feel.DEFAULTS
    assert feel.taste("metal") == t
    neutral = json.loads((REPO / "styles" / "neutral.json").read_text(encoding="utf-8"))
    assert set(feel.DEFAULTS) == set(neutral["keys"])


# ---- SMF and CLI ------------------------------------------------------------

def test_smf_roundtrip_with_meter():
    ev = [{"type": "note", "tick": 0, "pitch": 60, "vel": 90, "dur": 480, "chan": 2},
          {"type": "cc", "tick": 0, "cc": 64, "val": 127}]
    d = parse_smf(write_smf(ev, tempo=90, meter=(7, 8)))
    assert d["meter"] == (7, 8) and round(d["tempo"]) == 90
    assert d["notes"] == [{"tick": 0, "pitch": 60, "vel": 90, "chan": 2, "dur": 480}]
    assert d["ccs"][0]["cc"] == 64


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True)


def test_cli_writes_a_valid_file(tmp_path):
    out = tmp_path / "keys.mid"
    r = run_cli("--chords", "Am | F | C/E G7 | %", "--pattern", "block", "--meter", "7/8",
                "--seed", "9", "--out", str(out))
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout)
    d = parse_smf(out.read_bytes())
    assert d["meter"] == (7, 8) and len(d["notes"]) == info["notes"] and info["bars"] == 4
    assert all(n["dur"] and n["dur"] > 0 for n in d["notes"])
    lo, hi = info["range"]
    assert all(lo <= n["pitch"] <= hi for n in d["notes"])
    again = tmp_path / "again.mid"
    run_cli("--chords", "Am | F | C/E G7 | %", "--pattern", "block", "--meter", "7/8",
            "--seed", "9", "--out", str(again))
    assert again.read_bytes() == out.read_bytes()


def test_cli_roman_chords_file_and_split(tmp_path):
    chart = tmp_path / "chart.txt"
    chart.write_text("# verse\ni | VI | III | VII\n", encoding="utf-8")
    out = tmp_path / "s.mid"
    r = run_cli("--chords-file", str(chart), "--key", "D", "--mode", "minor",
                "--pattern", "strings", "--keyswitches", '{"legato": 24}', "--split",
                "--out", str(out))
    assert r.returncode == 0, r.stderr
    files = json.loads(r.stdout)["out"]
    assert set(files) == {"vln1", "vln2", "vla", "vc", "cb"}
    for name, lo, hi, _ in SECTIONS:
        d = parse_smf(Path(files[name]).read_bytes())
        played = [n for n in d["notes"] if n["pitch"] != 24]
        assert played and all(lo <= n["pitch"] <= hi and n["chan"] == 0 for n in played)


def test_cli_strings_default_to_one_channel(tmp_path):
    # A multi-channel file stops REAPER's import with a question, so the
    # default is one channel for one ensemble patch; five is opt-in.
    one, five = tmp_path / "one.mid", tmp_path / "five.mid"
    for out, extra in ((one, []), (five, ["--section-channels"])):
        r = run_cli("--chords", "Dm | Bb | F | C", "--pattern", "strings",
                    "--meter", "6/8", "--out", str(out), *extra)
        assert r.returncode == 0, r.stderr
    d1, d5 = parse_smf(one.read_bytes()), parse_smf(five.read_bytes())
    assert {n["chan"] for n in d1["notes"]} == {0}
    assert {n["chan"] for n in d5["notes"]} == {0, 1, 2, 3, 4}
    strikes = [(n["tick"], n["pitch"]) for n in d1["notes"]]
    assert len(strikes) == len(set(strikes))          # no doubled strike
    assert 0 < len(d1["notes"]) <= len(d5["notes"])


def test_cli_errors_exit_2(tmp_path):
    r = run_cli("--chords", "C | Hm", "--out", str(tmp_path / "x.mid"))
    assert r.returncode == 2 and "bar 2" in r.stderr
    r = run_cli("--chords", "I IV", "--out", str(tmp_path / "x.mid"))
    assert r.returncode == 2 and "key" in r.stderr
    r = run_cli("--chords", "C", "--split", "--out", str(tmp_path / "x.mid"))
    assert r.returncode == 2


def test_every_pattern_renders_in_odd_meters():
    for pattern in PATTERNS:
        for meter in ("3/4", "5/4", "12/8", "7/8"):
            events, info = perform({"chords": "Cm7 | Fm9 | Bb7sus4 Bb7 | Ebmaj7",
                                    "pattern": pattern, "meter": meter}, seed=11)
            assert info["notes"] > 0 and write_smf(events, meter=tuple(map(int, meter.split("/"))))


def test_default_grids():
    assert default_grid(parse_meter("4/4"), "block") == "xxxx"
    assert default_grid(parse_meter("6/8"), "stabs") == ".xx.xx"


@pytest.mark.parametrize("name,key,meter", [
    ("ballad-eb.txt", "Eb", "6/8"), ("strings-dm.txt", None, "4/4"),
    ("house-stabs.txt", None, "4/4"), ("odd-arp.txt", None, "7/8")])
def test_examples_parse(name, key, meter):
    text = "\n".join(ln.split("#", 1)[0] for ln in
                     (HERE / "examples" / name).read_text(encoding="utf-8").splitlines())
    spans, bars = parse_chart(text, parse_meter(meter), tonic=3 if key else None)
    assert bars >= 4 and spans
