# Guitar and bass

`skills/guitar-apparatus/` is the guitar side of the drum engine. It renders
humanized guitar and bass MIDI and inserts it through the same bridge write
path the drum groove uses (`insert_midi_file`). Ships in the cloned repo,
not via ReaPack.

## Commands

```bash
# the whole four-track jam (2 guitars + bass + drums), replacing what was there
python3 reaperd.py band

# other tracks, a custom riff, a custom drum DSL, an explicit tempo
python3 reaperd.py band --guitar-l argent-l --guitar-r argent-r \
  --bass nolly-bass-library --drums rs-drums-monarch \
  --bars-file riff.txt --dsl beat.dsl --tempo 146

# one part at a time; --replace clears the track from --position first
python3 reaperd.py shred --track argent-l --map argent_e --bars-file riff.txt --seed 101 --replace
python3 reaperd.py shred --track nolly-bass-library --map argent_e --part bass --seed 303

# a riff in 7/8 (14 cells a bar), in A minor, strumming a chord chart on * cells
python3 reaperd.py shred --track gtr --map plain-guitar --bars-file riff.txt \
  --meter 7/8 --key "A minor" --chords "Am | F | C G"

# keys, pads or a string section from a chord chart
python3 reaperd.py keys --track piano --chords "Am | F | C | G" --pattern arp
```

MCP clients get the same write path as `insert_riff` (one part), `cut_band`
(the four-track jam), and `humanize_take`.

## Riff notation

A riff is a text file, one bar per line, 16 steps per bar. Spaces inside a
bar are visual only.

| Token | Meaning |
| --- | --- |
| `.` | rest |
| `x` | muted chug |
| `X` | accented root |
| `o` | let-ring root |
| `g` | ghost |
| `_` | tie the previous note through this step |
| `~` | slide into the next note |
| `E F G A B C D` | chord cells, uppercase, key of E. Each fires Power Chord Sustain. |
| `*` | the chord chart's chord at this step, as a real voicing |
| `s 3 a 5 6 7 h` | lead scale tones, single ringing notes over the chords |
| `m n v f k` | palm-muted melody notes that walk between the low-E anchors |
| `r 2 t 9 j` | dissonant palm-muted ring clusters against the root |

Ties and slides are what stop a riff sounding stabby. Chugs also carry under
the palm for up to two steps instead of being cut short. Case matters: `B`
is a chord, `b` is a tritone. The full token table, with the reasoning
behind each one, is in `skills/guitar-apparatus/SKILL.md`.

### Keys and chords

Two optional lines at the top of a riff file (or the `--key` / `--chords`
flags, which win):

```text
@key A minor
@chords Am | F | C G | E7
*_______x.x.n_f_
*___*___x.x.*___
```

`@key` takes any root with `#` or `b` and major, minor, dorian, phrygian,
lydian, mixolydian, locrian or harmonic minor. The riff root moves to the
note that sounds the tonic, and the melodic cells become scale degrees of the
key (`n` is the 3rd, `k` the 7th, and so on). `@chords` is a per-bar chart:
`|` between bars, chords in a bar split it evenly, `.` holds, `%` repeats a
bar, a short chart loops. Symbols: major, `m`, `5`, `7`, `maj7`, `m7`, `dim`,
`aug`, `sus2`, `sus4`, `add9`, `6`, `m6`, `9`, and `/bass`. The `*` cell plays
the chord as a real guitar voicing inside the instrument's range, close to
the previous chord; a `5` chord on Argent uses its power-chord keyswitch. The
bass follows the chord roots (or the slash bass). A riff with neither line
renders exactly as before.

## Dynamics

Velocity comes from the drum humanizer's taste model. A deterministic
musical contour drives the four-bar phrase, random spread is only garnish,
and the no-repeat golden rule keeps consecutive chugs off one velocity.
Double tracking is two performances, not a copy: same riff, different
`--seed` on the left and right guitar.

## Instrument maps

Each library is one JSON file in `instruments/maps/`: role, range, strings,
keyswitches, velocity splits, palm-mute bands, articulation tags, slide and
legato behaviour, pitch offsets (with an unverified flag) and the manual
pages behind them. Your own files go in `instruments/maps/user/` (not
committed) and win over a shipped file with the same name. To add a library,
follow `skills/instrument-setup/SKILL.md`: it measures the sounding pitch,
records the keyswitches from the manual, validates and saves the file, and
test-renders a bar.

| Map | Instrument |
| --- | --- |
| `argent_e`, `argent_csharp` | Shreddage 3.5 Argent, 9-string |
| `nolly_e`, `nolly_csharp` | GGD Nolly bass (plain notes) |
| `umansky_b`, `umansky_csharp` | Submission Audio Umansky bass |
| `plain-guitar`, `plain-bass` | any sampler played as plain notes, standard tuning |

`--instrument-map NAME` on `shredgen.py` picks a file for one render (a name or
a path to a `.json`). The 12 ms / 3 ms length rules, the default chug and the
open-note velocity bands are taste: they come from the active style's `guitar`
section (`metal` is the original sound; `neutral` plays open notes softer).
`composer.artic` loads the files; nothing keeps a second copy. Argent's measured
`pitch_offset` is -3 (MIDI 28 sounds C#1). Umansky's label offset is 0 and its
scientific offset is -12, so the matching bass note for Argent 28 is 37.
Nolly's offset 0 is UNVERIFIED. Bass roots are derived from the guitar's
sounding pitch. `--bass-map umansky_b` selects Umansky; the default pair is
still Nolly, which is what `band` writes onto the Nolly track.
