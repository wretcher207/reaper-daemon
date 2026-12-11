---
name: keys-apparatus
description: Render humanized keys, piano, pad, organ, synth and orchestral string-section MIDI from a chord chart (chord symbols or Roman numerals, any meter) with voice leading inside the instrument's range. Use when the user asks for a piano part, pads, chords, comping, an arpeggio, organ, synth stabs, or strings/brass-style section writing over a progression.
---

# Keys apparatus: chord charts to a played part

The keys-side counterpart to `drum-apparatus` and `guitar-apparatus`. You write
a chord chart; `keysgen.py` voices it (each chord moves as little as it can
from the last), plays it with a named pattern, humanizes it, writes a `.mid`
and prints a JSON summary. Insert the file with the bridge's
`insert_midi_file`, the same write path grooves and riffs use. Full reference:
`docs/keys.md`.

If the active style is `metal`, the composing workflow is mandatory first
(`skills/composing-workflow/SKILL.md`).

## The range rule

Read or measure the instrument's range. Never guess it.

1. If the sound is in the instrument library, pass `--instrument NAME`: its
   `range` (and, for strings, its `articulations` as keyswitches) is used.
2. Otherwise ask the user, or measure the patch (the composing workflow's
   `composer.measure` probe) and pass `--range LO-HI` (`21-108` or `A0-C8`,
   middle C = C4 = 60).
3. Check the summary: `used` is the lowest and highest note written,
   `revoiced` lists chords that had to drop voices or fold to fit. A
   non-empty `revoiced` means the range is tight; widen it or change voicing.

Without either, the defaults are 48-84 (36-84 for `spread`, `--bass` and
`ballad`). Strings always use their section ranges.

## Writing a chord chart

```
Am | F | C/E:3 G7:1 | %
```

- `|` or a line break ends a bar. Several chords in a bar split it evenly.
- `Chord:N` gives a chord N counts; a count is the meter's bottom note (a
  quarter in 4/4, an eighth in 6/8 and 7/8). The counts must fill the bar.
- `%` repeats the previous bar, `NC` is a bar (or part of one) of rest.
- Roots: A-G with `#` or `b`. Qualities: major, `m`, `5`, `6`, `m6`, `69`,
  `7`, `maj7`, `m7`, `mmaj7`, `m7b5` (`ø`), `dim` (`°`), `dim7`, `aug` (`+`),
  `aug7`, `sus2`, `sus4`, `7sus4`, `add9`, `madd9`, `9`, `maj9`, `m9`, `11`,
  `m11`, `13`, `7b9`, `7#9`, `alt`. Slash chords: `C/E`, `Bbmaj7/D`.
- Roman numerals need `--key` (and `--mode` or `--key "A minor"`): `I vi IV
  V7`, `ii7 V7 Imaj7`, `i bVII bVI V`, `vii°`, `viiø7`, `V7/V`, `IV/A`.
  Uppercase is major, lowercase minor. A plain numeral is the mode's own
  degree; a `b`/`#` alters the major-scale degree, so `VI` and `bVI` are both
  F in A minor.
- `--bars N` loops a short chart or cuts a long one.

## Patterns

| Pattern | What it plays | Example |
| --- | --- | --- |
| `pad` | held chords, common tones tied, `--swell cc1`/`cc11`, `--legato` | `--chords "Am | F | C | G" --pattern pad --swell cc1` |
| `block` | comping on a step grid, `X` accent, `-` hold | `--pattern block --grid "x..x..x." --voicing drop2` |
| `arp` | one chord tone per step | `--pattern arp --rate 16 --order updown --octaves 2` |
| `broken` | `alberti`, `rolling`, `waltz` figures | `--pattern broken --figure waltz --meter 3/4 --voicing spread` |
| `stabs` | short chords, offbeats by default | `--pattern stabs --feel quantized --tempo 124` |
| `strings` | five section lines, legato, CC1 dynamics, keyswitches | `--pattern strings --keyswitches '{"legato": 24}' --split` |
| `organ` | held chords at one velocity, `--swell cc11` | `--pattern organ --voicing open` |
| `ballad` | left-hand bass, right-hand chords per beat group, pedal | `--pattern ballad --meter 6/8 --range A0-C8 --roll` |

Grids are one bar per string (`"x..x..x. x.x.x..."` for two bars, cycling);
the step count must divide the bar. Arp orders: `up down updown downup
random` or chord-tone indices like `"0 2 1 3"`. Rates: `4 8 16 32 4t 8t 16t`.

Voicings (`--voicing`): `close open drop2 spread shell rootless power`;
`--voices N` for the close family, `--bass` for a bass note under any of them.

## Feel

`--dynamic ppp..fff`, `--phrase arc|cresc|decresc|flat` over `--phrase-bars`,
`--swing 0..1` (`--swing-unit 8|16`), `--roll` (chord roll), `--pedal`,
`--feel quantized` for electronic parts (no timing jitter, lean or roll).
Velocity ranges, jitter, left-hand lag, roll and legato lengths come from the
style's `keys` section. Same chart, options and `--seed` give the same file;
a second take of a part wants a different seed.

## Run and insert

```bash
python skills/keys-apparatus/keysgen.py --chords "Dm7 | G7 | Cmaj7" \
  --pattern block --voicing rootless --instrument my-rhodes --seed 4 --out /tmp/k.mid
python reaperd.py cmd insert_midi_file '{"target_track_name": "Keys", "midi_path": "/tmp/k.mid", "position": {"type": "bar", "bar": 9}}'
```

Read the part back (`get_midi_notes`) before moving on. For strings, the default file puts every section on channel 1, for one
ensemble patch on one track. `--section-channels` gives one file with
channels 1-5 = vln1, vln2, vla, vc, cb for a multitimbral instrument, but
REAPER asks how to import it and the bridge waits until someone answers, so
prefer `--split` and insert each
`OUT-<section>.mid` onto its own section track.
