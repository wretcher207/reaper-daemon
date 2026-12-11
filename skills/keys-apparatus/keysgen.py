#!/usr/bin/env python3
"""keysgen: CLI for the keys / pads / organ / synth / strings engine.

Renders a chord chart into a humanized Standard MIDI File and prints a JSON
summary (notes, bars, range used, chords it had to revoice). Deterministic for
a seed. The file goes onto a track with the bridge's insert_midi_file.

    # held pads with a CC1 swell
    python keysgen.py --chords "Am | F | C | G" --pattern pad --swell cc1 --out pad.mid
    # Roman numerals in a key, ballad piano, 6/8
    python keysgen.py --chords "I | vi | IV | V7" --key Eb --meter 6/8 \
        --pattern ballad --range A0-C8 --out ballad.mid
    # a 16th arpeggio, up and down over two octaves
    python keysgen.py --chords "Cm9 | Abmaj7" --pattern arp --rate 16 \
        --order updown --octaves 2 --out arp.mid
    # a string section, one file per section
    python keysgen.py --chords "Dm | Bb | F | C" --pattern strings \
        --keyswitches '{"legato": 24, "spiccato": 25}' --split --out strings.mid
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from keysgen import ChartError, perform, write_smf      # noqa: E402
from keysgen.perform import _no_overlap                  # noqa: E402
from keysgen.patterns import PATTERNS, SECTIONS         # noqa: E402
from keysgen.voicing import VOICINGS                    # noqa: E402


def _instrument(name):
    """(range, articulations) of a named instrument in the library."""
    sys.path.insert(0, str(ROOT))
    import instruments
    lib = instruments.load_library(str(ROOT))
    if name not in lib:
        raise ChartError(f"no instrument named {name!r} in the library")
    entry = lib[name]
    return entry.get("range"), entry.get("articulations") or {}


def _spec(args):
    if args.chords_file:
        lines = Path(args.chords_file).read_text(encoding="utf-8").splitlines()
        chords = "\n".join(ln.split("#", 1)[0] for ln in lines)
    else:
        chords = args.chords
    if not chords or not chords.strip():
        raise ChartError("give --chords or --chords-file")
    spec = {"chords": chords, "key": args.key, "mode": args.mode, "meter": args.meter,
            "groups": args.groups, "bars": args.bars, "pattern": args.pattern,
            "voicing": args.voicing, "voices": args.voices, "bass": args.bass,
            "center": args.center, "tempo": args.tempo, "dynamic": args.dynamic,
            "phrase": args.phrase, "phrase_bars": args.phrase_bars, "feel": args.feel,
            "swing": args.swing, "swing_unit": args.swing_unit, "roll": args.roll,
            "roll_ms": args.roll_ms, "grid": args.grid, "rate": args.rate,
            "order": args.order, "octaves": args.octaves, "figure": args.figure,
            "swell": args.swell, "legato": args.legato, "tie": not args.no_tie,
            "articulation": args.articulation, "style": args.style}
    if args.pedal is not None:
        spec["pedal"] = args.pedal
    rng, arts = (None, {})
    if args.instrument:
        rng, arts = _instrument(args.instrument)
    if args.range:
        spec["range"] = args.range
    elif rng:
        spec["range"] = list(rng)
    if args.keyswitches:
        try:
            ks = json.loads(args.keyswitches)
        except json.JSONDecodeError as exc:
            raise ChartError(f"--keyswitches is not JSON: {exc}") from None
        if not isinstance(ks, dict) or not all(isinstance(v, int) and 0 <= v <= 127
                                               for v in ks.values()):
            raise ChartError('--keyswitches: give {"articulation": MIDI note, ...}')
        spec["keyswitches"] = ks
    elif arts and args.pattern == "strings":
        spec["keyswitches"] = arts
    return {k: v for k, v in spec.items() if v is not None}


def main(argv=None):
    ap = argparse.ArgumentParser(description="keysgen keys / pads / strings engine.")
    src = ap.add_argument_group("chart")
    src.add_argument("--chords", help='chord chart, e.g. "Am | F G | C/E:3 G7:1 | %%"')
    src.add_argument("--chords-file", help="text file with the chart (# comments)")
    src.add_argument("--key", help="key for Roman numerals: C, F#, Bbm, 'A minor'")
    src.add_argument("--mode", help="major minor dorian phrygian lydian mixolydian "
                                    "locrian harmonic_minor melodic_minor")
    src.add_argument("--meter", default="4/4", help="N/D: 4/4 3/4 6/8 12/8 5/4 7/8")
    src.add_argument("--groups", help="beat grouping, e.g. 3+2+2 for 7/8")
    src.add_argument("--bars", type=int, help="loop or cut the chart to N bars")
    pl = ap.add_argument_group("playing")
    pl.add_argument("--pattern", default="pad", choices=list(PATTERNS))
    pl.add_argument("--voicing", choices=list(VOICINGS))
    pl.add_argument("--voices", type=int, help="notes per chord for close/open/drop2 (4)")
    pl.add_argument("--bass", action="store_true", help="add a bass note under the chord")
    pl.add_argument("--range", help="playable range LO-HI: 21-108 or A0-C8 (C4 = 60)")
    pl.add_argument("--instrument", help="take the range (and string keyswitches) "
                                         "from this instrument library entry")
    pl.add_argument("--center", type=float, help="MIDI note the voicing gravitates to")
    pl.add_argument("--grid", help="block/stabs/strings step grid per bar: x..x..x.")
    pl.add_argument("--rate", help="arp/broken step: 4 8 16 32 4t 8t 16t")
    pl.add_argument("--order", help="arp: up down updown downup random or '0 2 1 3'")
    pl.add_argument("--octaves", type=int, help="arp octaves (1-4)")
    pl.add_argument("--figure", help="broken: alberti rolling waltz")
    pl.add_argument("--swell", help="pad/organ CC ramp per chord: cc1 or cc11")
    pl.add_argument("--legato", action="store_true", help="pad/arp: overlap into the next note")
    pl.add_argument("--no-tie", action="store_true", help="pad: restrike common tones")
    pl.add_argument("--articulation", help="strings: legato sustain spiccato staccato pizzicato")
    pl.add_argument("--keyswitches", help='strings: {"legato": 24, "spiccato": 25}')
    pl.add_argument("--split", action="store_true",
                    help="strings: one file per section (OUT-vln1.mid ...)")
    pl.add_argument("--section-channels", action="store_true",
                    help="strings: one file, each section on its own channel 1-5 "
                         "(REAPER asks how to import a multi-channel file)")
    fe = ap.add_argument_group("feel")
    fe.add_argument("--tempo", type=float, default=120)
    fe.add_argument("--seed", type=int, default=0x6B65)
    fe.add_argument("--dynamic", default="mf", help="ppp pp p mp mf f ff fff")
    fe.add_argument("--phrase", help="arc cresc decresc flat (default arc)")
    fe.add_argument("--phrase-bars", type=int, help="phrase length in bars (4)")
    fe.add_argument("--feel", default="human", choices=["human", "quantized"])
    fe.add_argument("--swing", type=float, help="0 straight .. 1 triplet")
    fe.add_argument("--swing-unit", choices=["8", "16"])
    fe.add_argument("--roll", action="store_true", help="roll chord attacks upward")
    fe.add_argument("--roll-ms", type=float, help="roll length (style default 30)")
    fe.add_argument("--pedal", action=argparse.BooleanOptionalAction, default=None,
                    help="sustain pedal at chord changes (on for ballad)")
    fe.add_argument("--style", help="style for taste values (default: the active style)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    try:
        spec = _spec(args)
        events, info = perform(spec, seed=args.seed)
        if args.split and args.pattern != "strings":
            raise ChartError("--split is for --pattern strings")
        num, den = (int(x) for x in info["meter"].split("/"))
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        files = {}
        if args.split:
            for name, _lo, _hi, chan in SECTIONS:
                mine = [dict(e, chan=0) for e in events if e["chan"] == chan]
                path = out.with_name(f"{out.stem}-{name}{out.suffix or '.mid'}")
                path.write_bytes(write_smf(mine, tempo=args.tempo, meter=(num, den)))
                files[name] = str(path)
        else:
            if args.pattern == "strings" and not args.section_channels:
                events = one_channel(events)
            out.write_bytes(write_smf(events, tempo=args.tempo, meter=(num, den)))
    except (ChartError, ValueError, KeyError, OSError) as exc:
        print(f"error: {str(exc).strip()}", file=sys.stderr)
        return 2
    info["out"] = files or str(out)
    print(json.dumps(info))
    return 0


def one_channel(events):
    """All string sections on channel 1, for one ensemble patch on one track.
    A multi-channel file stops REAPER's import with a question. Two sections
    on one pitch at one tick become one strike; the dynamics curve is the
    first section's (they share the phrase shape)."""
    first, out, seen = SECTIONS[0][3], [], set()
    for e in sorted(events, key=lambda e: (e["tick"], e.get("pitch", -1))):
        if e.get("type") == "cc":
            if e["chan"] == first:
                out.append(dict(e, chan=0))
            continue
        if (e["tick"], e["pitch"]) in seen:
            continue
        seen.add((e["tick"], e["pitch"]))
        out.append(dict(e, chan=0))
    _no_overlap([e for e in out if e.get("type") != "cc"])
    return out


if __name__ == "__main__":
    raise SystemExit(main())
