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
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guitargen import perform, write_smf                       # noqa: E402
from guitargen.riffs import (demo_guitar_spec, range_probe_spec,  # noqa: E402
                             drop_csharp_spec, make_spec, bass_from_guitar)


def _guitar_spec(args):
    if args.bars_file:
        bars = [ln.strip() for ln in Path(args.bars_file).read_text().splitlines()
                if ln.strip() and not ln.lstrip().startswith("#")]
        return make_spec(bars, args.map, tempo=args.tempo)
    if args.riff == "demo":
        return demo_guitar_spec()
    if args.riff == "dropcs":
        return drop_csharp_spec()
    if args.riff == "probe":
        return range_probe_spec()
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
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    try:
        gspec = _guitar_spec(args)
        gspec["tempo"] = args.tempo
        is_bass = args.part == "bass"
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

    data = write_smf(events, ppq=int(spec.get("ppq", 480)), tempo=args.tempo)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)

    print(f"guitargen: {info['notes']} notes | {info['ccs']} cc | "
          f"{info['bars']} bars | part={args.part} | map={info['map']} | "
          f"low_string={info['low_string']} | seed={info['seed']} | -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
