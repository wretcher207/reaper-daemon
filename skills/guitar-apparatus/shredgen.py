#!/usr/bin/env python3
"""shredgen — CLI for the guitargen virtual-guitar/bass engine.

Renders a riff into a humanized Standard MIDI File (notes + mod-wheel CC) for one
part, and prints a one-line summary. The Reaper Daemon's `shred` subcommand calls
this, then inserts the file onto a named track via the bridge.

    # the built-in demo riff onto the left guitar take
    python shredgen.py --riff demo --part guitar --seed 101 --out /tmp/l.mid
    # the same riff, other seed = the double-track's right take
    python shredgen.py --riff demo --part guitar --seed 202 --out /tmp/r.mid
    # a locked bass line derived from the same riff
    python shredgen.py --riff demo --part bass --seed 303 --out /tmp/b.mid
    # the range probe that confirms where the low string sounds
    python shredgen.py --riff probe --part guitar --out /tmp/probe.mid
    # a custom riff: one 16-char bar per line
    python shredgen.py --bars-file myriff.txt --part guitar --out /tmp/x.mid
    # a riff in a real key over a chord chart, on a plain (no-keyswitch) guitar
    python shredgen.py --bars-file song.txt --key "A minor" \
        --chords "Am | F | C G | E" --instrument-map plain-guitar --out /tmp/x.mid
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guitargen import perform, write_smf, maps, riffs           # noqa: E402
from guitargen.riffs import (demo_guitar_spec, range_probe_spec,  # noqa: E402
                             drop_csharp_spec, make_spec, bass_from_guitar)


def _harmony(args, directives):
    """key/chords for make_spec: the flags win over the riff file's @lines."""
    out = dict(directives)
    if args.key:
        out["key"] = args.key
    chords = args.chords
    if args.chords_file:
        chords = " | ".join(ln.strip() for ln in
                            Path(args.chords_file).read_text(encoding="utf-8").splitlines()
                            if ln.strip() and not ln.lstrip().startswith("#"))
    if chords:
        out["chords"] = chords
    return out


def parse_meter(text):
    """'7/8' -> ((7, 8), 14): the meter and its 16th-note steps per bar."""
    try:
        num, den = (int(x) for x in str(text).split("/"))
    except ValueError:
        raise ValueError(f"meter must look like 7/8, got {text!r}")
    if not 1 <= num <= 32 or den not in (1, 2, 4, 8, 16):
        raise ValueError(f"unsupported meter {text!r}")
    return (num, den), 16 * num // den


def _guitar_spec(args, guitar_map, override=None):
    if args.meter and args.meter != "4/4" and not args.bars_file:
        raise ValueError("--meter needs --bars-file: the built-in riffs are 4/4")
    if args.bars_file:
        bars, directives = riffs.read_riff_text(
            Path(args.bars_file).read_text(encoding="utf-8"))
        extra = {}
        if args.meter and args.meter != "4/4":
            meter, steps = parse_meter(args.meter)
            extra = {"steps_per_bar": steps}
        spec = make_spec(bars, guitar_map, tempo=args.tempo,
                         **_harmony(args, directives), **extra)
        if extra:
            spec["meter"] = meter
        return spec
    harmony = _harmony(args, {})
    if args.riff in ("demo", "dropcs") and (harmony or override):
        # A built-in riff in another key / over a chart / on another guitar.
        if args.riff == "demo":
            return make_spec(riffs.DEMO_BARS, override or "argent_e",
                             timing_sigma=0.06, **harmony)
        return make_spec(riffs.DROP_CSHARP_BARS, override or "argent_csharp",
                         timing_sigma=0.06, **harmony)
    if args.riff == "demo":
        return demo_guitar_spec()
    if args.riff == "dropcs":
        return drop_csharp_spec()
    if args.riff == "probe":
        spec = range_probe_spec()
        if override:
            spec["map"] = override
        return spec
    raise ValueError(
        f"unknown riff {args.riff!r} (use demo, dropcs, probe, or --bars-file)")


def main(argv=None):
    ap = argparse.ArgumentParser(description="guitargen virtual-guitar/bass engine.")
    ap.add_argument("--riff", default="demo",
                    help="built-in riff: demo | dropcs | probe (ignored if --bars-file)")
    ap.add_argument("--bars-file", help="text file, one 16-char bar per line")
    ap.add_argument("--part", choices=["guitar", "bass"], default="guitar")
    ap.add_argument("--map", default="argent_e", help="guitar tuning map")
    ap.add_argument("--bass-map", default=None,
                    help="bass map for --part bass (default: the guitar map's "
                         "bass_map). nolly_e, nolly_csharp, umansky_b, umansky_csharp")
    ap.add_argument("--seed", type=int, default=0x5152)
    ap.add_argument("--low-string", type=int, default=None,
                    help="override the rendered part's low-string MIDI note "
                         "(probe result). On bass this wins over the derived root.")
    ap.add_argument("--guitar-root", type=int, default=None,
                    help="guitar MIDI root to derive the bass from, when --part bass. "
                         "Ignored when --low-string is also set.")
    ap.add_argument("--tempo", type=int, default=120)
    ap.add_argument("--meter", default=None,
                    help="time signature N/D for a --bars-file riff (default 4/4); "
                         "each bar is then 16*N/D sixteenth-note cells, e.g. 14 in 7/8")
    ap.add_argument("--key", default=None,
                    help="key of the riff, e.g. 'A minor', 'F# dorian', 'Bb'. Melodic "
                         "cells become scale degrees and the root moves to the tonic. "
                         "Wins over an @key line.")
    ap.add_argument("--chords", default=None,
                    help="chord chart, bars split by '|', e.g. 'Am | F | C G'. "
                         "`*` cells play it; the bass follows its roots.")
    ap.add_argument("--chords-file", default=None,
                    help="chord chart from a text file (lines join as bars)")
    ap.add_argument("--instrument-map", default=None,
                    help="instrument articulation file for the rendered part: a name "
                         "in instruments/maps (user maps win), a riff map name, or a "
                         "path to a .json. Guitar: replaces --map. Bass: replaces "
                         "--bass-map.")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    try:
        is_bass = args.part == "bass"
        inst_map = maps.resolve_name(args.instrument_map) if args.instrument_map else None
        override = inst_map if inst_map and not is_bass else None
        if inst_map and is_bass:
            args.bass_map = inst_map
        gspec = _guitar_spec(args, override or args.map, override)
        gspec["tempo"] = args.tempo
        # A probe spec already set low_string_override to 0 (absolute MIDI).
        # Leave that alone. Anything else is a riff root.
        if is_bass and args.guitar_root is not None and gspec.get("low_string_override") != 0:
            gspec["low_string_override"] = args.guitar_root
        spec = bass_from_guitar(gspec, bass_map=args.bass_map) if is_bass else gspec
        map_name = spec.get("map", args.map)
        # --low-string is the rendered part's own MIDI root. On bass it replaces
        # the derived root; bass_from_guitar always sets the key, so this must
        # overwrite rather than skip when the key is already present.
        if args.low_string is not None and spec.get("low_string_override") != 0:
            spec["low_string_override"] = args.low_string
        events, info = perform(spec, map_name, seed=args.seed, is_bass=is_bass)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"error: {str(exc).strip()}", file=sys.stderr)
        return 2

    data = write_smf(events, ppq=int(spec.get("ppq", 480)), tempo=args.tempo,
                     meter=tuple(spec.get("meter", (4, 4))))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)

    print(f"guitargen: {info['notes']} notes | {info['ccs']} cc | "
          f"{info['bars']} bars | part={args.part} | map={info['map']} | "
          f"low_string={info['low_string']} | seed={info['seed']} | -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
