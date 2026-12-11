# Keys, pads, organ, synth and strings

`skills/keys-apparatus/` turns a chord chart into a played part: piano
comping, held pads, arpeggios, broken chords, house stabs, organ, a ballad
piano, or a five-part string section. It voices each chord so it moves as
little as possible from the last one, keeps every note inside the instrument's
range, and humanizes the result. The output is a Standard MIDI File, inserted
with the bridge's `insert_midi_file` like drum grooves and riffs.

## Quick start

```bash
cd skills/keys-apparatus
python keysgen.py --chords "Am | F | C | G" --pattern pad --swell cc1 --out pad.mid
python keysgen.py --chords "I | vi | IV | V7" --key Eb --meter 6/8 \
  --pattern ballad --range A0-C8 --roll --out ballad.mid
python keysgen.py --chords "Dm | Bb | F | C" --pattern strings \
  --keyswitches '{"legato": 24, "spiccato": 25}' --split --out strings.mid
```

Each run prints one JSON line:

```json
{"notes": 64, "ccs": 13, "bars": 4, "meter": "4/4", "pattern": "ballad",
 "voicing": "spread", "range": [21, 108], "used": [40, 77], "revoiced": [],
 "seed": 27493, "tempo": 120.0, "out": "ballad.mid"}
```

`used` is the lowest and highest note written. `revoiced` lists every chord
that had to lose a voice or be folded to fit the range, with its bar. Errors
go to stderr with exit code 2. The same chart, options and `--seed` always
write the same file.

## Chord charts

```
Am | F | C/E:3 G7:1 | %
Dm7 G7 | NC
```

| Write | Meaning |
| --- | --- |
| `|` or a line break | next bar (a leading or trailing `|` on a line is ignored) |
| `F G` | two chords share the bar evenly |
| `C/E:3 G7:1` | explicit lengths in counts; a count is the meter's bottom note (quarter in 4/4, eighth in 6/8 and 7/8). Chords without a length share what is left |
| `%` | repeat the previous bar |
| `NC` | rest |

Chord symbols: a root `A`-`G` with optional `#` or `b`, a quality, and an
optional `/bass`.

| Quality | Notes | Also written |
| --- | --- | --- |
| (none) | 1 3 5 | `M`, `maj` |
| `m` | 1 b3 5 | `min`, `-` |
| `5` | 1 5 | |
| `6`, `m6`, `69` | add 6 (and 9) | `6/9` |
| `7` | 1 3 5 b7 | |
| `maj7` | 1 3 5 7 | `M7`, `Δ7`, `^7` |
| `m7` | 1 b3 5 b7 | `min7`, `-7` |
| `mmaj7` | 1 b3 5 7 | `m(maj7)`, `mM7` |
| `m7b5` | 1 b3 b5 b7 | `ø`, `ø7` |
| `dim`, `dim7` | 1 b3 b5 (bb7) | `°`, `o`, `°7`, `o7` |
| `aug`, `aug7` | 1 3 #5 (b7) | `+`, `#5`, `7#5` |
| `sus2`, `sus4`, `7sus4` | 2 or 4 instead of 3 | `sus` = `sus4` |
| `add9`, `madd9` | triad + 9 | `add2` |
| `9`, `maj9`, `m9` | seventh chord + 9 | `M9`, `-9` |
| `11`, `m11` | dominant 11 leaves out the 3rd | `-11` |
| `13` | 1 3 5 b7 9 13 | |
| `7b9`, `7#9` | dominant + altered 9 | |
| `alt` | 1 3 b7 b9 #9 b13 | `7alt` |

Roman numerals work with `--key` (`C`, `F#`, `Bbm`, `"A minor"`,
`"E phrygian"`) and optional `--mode` (major, minor, dorian, phrygian,
lydian, mixolydian, locrian, harmonic_minor, melodic_minor). Uppercase is a
major chord, lowercase minor, and the same qualities follow (`ii7`, `V7`,
`IVmaj7`, `vii°`, `viiø7`, `I+`). A plain numeral is the mode's own degree;
a `b` or `#` alters the major-scale degree, so in A minor `VI` and `bVI` are
both F. `V7/V` is a secondary dominant; `IV/A` is a slash bass.

`--bars N` loops a shorter chart or cuts a longer one.

## Meters

`--meter N/D`: 4/4, 3/4, 6/8, 12/8, 5/4, 7/8 and any other N/D with D of 1,
2, 4, 8 or 16. A bar is N*4/D quarter notes. Accents and default grids
follow the beat groups: dotted quarters in 6/8, 9/8 and 12/8; 3+2 in 5/4;
2+2+3 in 7/8. Change the grouping with `--groups 3+2+2`. The file carries the
real time signature.

## Range and voicing

Read the instrument's range from the library with `--instrument NAME`, or
give `--range LO-HI` (`36-84` or `C2-C6`; middle C = C4 = 60). Don't guess:
if the library has no range for the sound, measure the patch. The default is
48-84 (36-84 with `spread`, `--bass` or `ballad`).

| `--voicing` | Shape |
| --- | --- |
| `close` (default) | chord tones inside an octave, any inversion |
| `open` | close with the second-lowest voice an octave up |
| `drop2` | close with the second-highest voice an octave down |
| `spread` | left hand root + fifth below middle C, right hand chord above |
| `shell` | root, then 3rd and 7th in either order |
| `rootless` | 3-5-7-9 or 7-9-3-5, whichever moves less |
| `power` | root, fifth, octave |

`--voices N` (default 4) is how many notes the close family plays; chords
with more tones keep the 3rd, 7th and top extensions first, then the root,
then the 5th. A slash chord puts its bass note at the bottom. `--bass` adds
a separate bass note under any voicing. `--center` sets the note the voicing
gravitates to (default: the middle of the range, or an octave above middle C
for a right hand over a split).

Each new chord picks the candidate that moves the fewest semitones in total
from the previous chord, with a small pull back toward the center so a long
progression doesn't drift to the edge of the range.

## Patterns

| `--pattern` | Plays | Options |
| --- | --- | --- |
| `pad` | held chords; notes shared with the next chord keep ringing | `--swell cc1\|cc11`, `--legato`, `--no-tie` |
| `block` | a chord on every grid hit | `--grid` (default: every beat group) |
| `arp` | one chord tone per step | `--rate 4 8 16 32 4t 8t 16t`, `--order up down updown downup random` or `"0 2 1 3"`, `--octaves 1-4`, `--legato` |
| `broken` | `alberti` (low-high-mid-high), `rolling` (up and back), `waltz` (bass then chord on the other beats) | `--figure`, `--rate` |
| `stabs` | short chords | `--grid` (default: the offbeats) |
| `strings` | string section, see below | `--articulation`, `--keyswitches`, `--grid`, `--split` |
| `organ` | held chords at one velocity | `--swell cc11` (expression) |
| `ballad` | bass in the left hand (again at mid-bar), chords on each beat group, sustain pedal | `--roll` |

Grids: one string per bar, split by spaces or `|` for more bars (they cycle).
`X` accented hit, `x` hit, `-` hold the previous hit, `.` rest. The number of
steps must divide the bar, so a 7/8 bar takes 7 or 14 steps. Examples:
`"x..x..x."` (4/4 eighths), `"X.xx.x"` (6/8), `"x.x.xx."` (7/8).

## Strings

`--pattern strings` writes five lines from the chart:

| Section | Range (sounding) | Channel |
| --- | --- | --- |
| Violin I | G3-C7 (55-96) | 1 |
| Violin II | G3-E6 (55-88) | 2 |
| Viola | C3-A5 (48-81) | 3 |
| Cello | C2-A4 (36-69) | 4 |
| Contrabass | E1-G3 (28-55) | 5 |

The cello plays the chord's bass note (the slash bass when there is one) and
the contrabass doubles it an octave down. The upper three take the chord's
most characteristic tones, never cross, stay within an octave of each other,
and each moves as little as it can. A repeated pitch on a line is held, not
restruck, and a pitch change overlaps the next note by `legato_ms` so a
legato patch slurs. Every section gets a CC1 dynamics curve that follows
`--dynamic` and `--phrase`.

`--articulation` names the playing style (default `legato`). With
`--keyswitches '{"legato": 24, "spiccato": 25}'` (or an instrument library
entry's `articulations`), the articulation's key note goes on every channel
just before the first note. Short articulations (`spiccato`, `staccato`,
`pizzicato`, `marcato`, `short`) and any `--grid` play the chords on the grid
instead of holding them.

Output: by default one file with every section on channel 1, for one
ensemble patch on one track. `--section-channels` writes one file with five
channels for a multitimbral instrument; REAPER asks how to import a
multi-channel file, and the bridge waits until someone answers. Or `--split` for one file per section (`OUT-vln1.mid`, `OUT-vln2.mid`,
`OUT-vla.mid`, `OUT-vc.mid`, `OUT-cb.mid`, each on channel 1) to put on
separate tracks. `--range` doesn't apply to strings.

## Feel

| Flag | Effect |
| --- | --- |
| `--dynamic ppp..fff` | velocity center (default `mf`) |
| `--phrase arc\|cresc\|decresc\|flat` | velocity shape across each phrase (default `arc`) |
| `--phrase-bars N` | phrase length (default 4) |
| `--feel human\|quantized` | `quantized`: no timing jitter, hand lean or roll, half the velocity garnish |
| `--swing 0..1` | delays the offbeat: 0 straight, 1 triplet. `--swing-unit 8\|16` |
| `--roll` / `--roll-ms MS` | strum each chord upward |
| `--pedal` / `--no-pedal` | sustain pedal (CC64) changed at every chord; on for `ballad` |
| `--seed N` | the take; a double wants a different seed |
| `--style NAME` | taste values from that style instead of the active one |

Velocity accents follow the meter (bar downbeat strongest, the other beat
groups next, backbeats in 4/4 and 12/8 a little more, offbeats softer); the
top note of a piano chord leads; the left hand is a little softer and lands
a few milliseconds late.

## Style values

The numbers live in the `keys` section of `styles/neutral.json`; another
style overrides only what it names (see `styles.py`).

| Key | Default | Meaning |
| --- | --- | --- |
| `dynamics` | ppp 30 .. fff 125 | velocity center per dynamic |
| `vel_spread` | 24 | a note stays within center ± this |
| `vel_sigma` | 3.5 | random velocity garnish |
| `downbeat`, `group`, `backbeat`, `offbeat` | 8, 4, 3, -4 | metric accents |
| `accent` | 12 | an `X` in a grid |
| `top_voice` | 6 | top note of a piano chord |
| `phrase` | 8 | size of the phrase shape |
| `jitter_ms` | 6 | timing spread |
| `lh_lag_ms` | 8 | left hand lateness |
| `roll_ms` | 30 | chord roll length |
| `legato_ms` | 40 | legato overlap |
| `stab_ms` | 90 | stab length |
| `gate` | 0.9 | comping note length as a share of its step |
| `cc_floor`, `cc_peak` | 40, 110 | swell and strings CC1 range |

## All flags

```
--chords TEXT | --chords-file FILE   --key KEY  --mode MODE
--meter N/D  --groups A+B+C  --bars N
--pattern pad|block|arp|broken|stabs|strings|organ|ballad
--voicing close|open|drop2|spread|shell|rootless|power  --voices N  --bass
--range LO-HI  --instrument NAME  --center NOTE
--grid G  --rate R  --order O  --octaves N  --figure F  --swell cc1|cc11
--legato  --no-tie  --articulation A  --keyswitches JSON  --split
--tempo BPM  --seed N  --dynamic D  --phrase P  --phrase-bars N
--feel human|quantized  --swing X  --swing-unit 8|16  --roll  --roll-ms MS
--pedal|--no-pedal  --style NAME  --out FILE.mid
```

## Inserting

The `reaperd.py` and MCP wiring for keys is not in place yet. Until it is,
insert the file through the bridge:

```bash
python reaperd.py cmd insert_midi_file '{"target_track_name": "Keys", "midi_path": "/abs/path/pad.mid", "position": {"type": "bar", "bar": 9}}'
```

Then read it back with `get_midi_notes`.

## Python

```python
from keysgen import perform, write_smf
events, info = perform({"chords": "Am | F | C | G", "pattern": "arp",
                        "rate": "16", "range": "C3-C6"}, seed=7)
open("arp.mid", "wb").write(write_smf(events, tempo=120, meter=(4, 4)))
```

The spec keys match the CLI flags (`swing_unit`, `phrase_bars`, `roll_ms`
with underscores); see `keysgen/perform.py`.
