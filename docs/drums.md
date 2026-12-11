# Drums

To recreate drums from a song recording, use [audio-to-MIDI transcription](transcription.md).
It reads an audio item from the live session and maps the detected hits to your kit.

The drum engine lives in `skills/drum-apparatus/`. It ships in the cloned
repo, not via ReaPack. Three jobs: map any kit, profile a stem before writing
drums, and humanize a take that already exists.

## Styles

The engine's velocity taste comes from the active style's `drums` section
(`styles/neutral.json` by default, `styles/metal.json` for the original house
rules; pick one with `REAPER_DAEMON_STYLE` or `"style"` in
`bridge/bridge_config.json`).

| | neutral | metal |
| --- | --- | --- |
| Kick | follows the section dynamic, 20-127 | held 96-114 |
| Double-bass runs | follow the dynamic | start from 105-112 |
| Left foot | only in fast kick runs | every other kick hit |
| Cymbals | shell boost x1.05, soft ceiling under 127 | shell boost x1.12, hard clamp |
| Per-kit bands | none | RS Monarch (below) |
| No-repeat rule | not enforced | enforced (`goldenrule.py`) |
| Humanize bands | wide (kick 40-124, crash 64-124) | tight (kick 96-114, crash 96-126) |

Under `metal` every render and humanize pass is the same as before styles
existed. A style file only lists what it changes; missing keys come from
`neutral.json`. The keys are documented in
`skills/drum-apparatus/drumgen/taste.py`.

## Meters, swing and feels

The groove DSL takes a time signature, swing and a timing feel, as header
lines for every section after them or as section attributes for one:

```
@tempo 96
@meter 7/8 2+2+3
@swing 60 16
@timing quantized
```

The section forms are `meter=7/8 group=2+2+3`, `swing=60 swing_unit=16` (or
`swing=shuffle`, 66.67) and `timing=laidback` (or `quantized`, `human`).

`grid N` is cells per bar in any meter (`grid 14` in 7/8 is 16ths; `grid 12`
in 4/4 is 8th-note triplets). Accents follow the meter: beats in x/4, dotted
quarters in 6/8 and 12/8, group starts in odd x/8 meters. New lanes `clap`,
`side_stick`, `tambourine`, `shaker` and `cowbell` play on GM Standard (notes
39, 37, 54, 70, 56). The full syntax is in `skills/drum-apparatus/SKILL.md`.

`riff` and `profile` read the project's time signature from the `.rpp`, so a
7/8 song is cut into 7/8 bars. `plan_humanize` takes a `meter` argument; the
`humanize` command still reads a take as 4/4.

## Groove catalog

`skills/drum-apparatus/catalog/grooves.json` holds the original 50 metal
grooves plus 39 in four genre families: ROCK / POP / INDIE, FUNK / SOUL /
R&B, ELECTRONIC / HIP-HOP and JAZZ / BLUES / COUNTRY. Each genre entry carries
its DSL lanes, grid, meter, dynamic, tempo range and swing or timing feel;
`drumgen.catalog.groove_dsl()` turns one into a DSL section to start from.

## Kit maps

Built-in maps in `skills/drum-apparatus/catalog/maps.json`: GM Standard,
RS Monarch, Odeholm, MDL Tone, Sleep Token II. For any other library,
discover the map from the plugin itself:

```bash
# with the drum plugin on a track that has its .midnam loaded
python3 reaperd.py discover-map Drums --save MyKit

# then use it
python3 reaperd.py groove beat.dsl --track Drums --map MyKit
#   or in the DSL:   @map MyKit
```

`discover-map` reads the MIDI note names REAPER has for the track, classifies
each note into a role (kick, snare, hat-closed, hat-open, ride, crash, china,
tom1 to tom4, and so on), fills missing articulations by fallback so a sparse
kit never breaks the engine, and saves the result to
`skills/drum-apparatus/maps/<name>.json` (gitignored).

Libraries without a `.midnam` (some Kontakt kits) report no note names. Build
those by hand:

```bash
python3 reaperd.py add-map MyKontaktKit --roles '{"KICK_R":36,"SNARE":38,"HH_OPEN_1":46,"CRASH_R":49,"CHINA_R":52}'
```

## Profile a stem first

`profile` reads a guitar stem bar by bar and prints the numbers an agent
needs to plan drums: onset density, timing regularity, palm-mute versus
ringing decay, silence, low and bright band balance, a 16th-note accent
grid, suggested section boundaries, and repeat groups (A / B / A). Numbers,
not verdicts. The agent proposes section labels and you correct them.

```bash
python3 reaperd.py profile song.rpp guitar-di
python3 reaperd.py profile song.rpp guitar-di --start-bar 32 --bars 8
python3 reaperd.py profile song.rpp guitar-di --start-bar 32 --max-seconds 10
```

- Point it at any bar and it analyzes only that window, plus one bar of
  pre-roll and post-roll. The cut is hop-aligned, so timing, onset, grid,
  decay, and band numbers from a window match a full pass. Only the silence
  ratio is scored against a window-local loudness reference.
- `--max-seconds` counts whole bars that fit inside the cap and refuses caps
  shorter than one bar.
- Prefer the DI track. Distortion flattens the decay contrast that separates
  open notes from palm mutes.

## Counting blocks

Odd groupings like `3+3+5+5` are a quick way to name a kick pattern. `count`
lays one out as lane rows for the groove DSL:

```bash
python3 reaperd.py count "3+3+5+5" --bars 4
python3 reaperd.py count "3+3+3+3+3" --bars 4 --reset loop    # 15 against 16
python3 reaperd.py count "3+3+5+5" --part A.kick=x.x --part B.china=X
python3 reaperd.py count --file riff.phrase.json --bars 8
```

- Blocks are 1 to 32 steps. `(3+3+2)x2` repeats a group. Blocks of the same
  length share a letter (A, B, C) in order of first appearance.
- Blocks run end to end across the bars. `--reset N` starts over every N bars;
  the default `loop` lets an odd phrase cross the bar line.
- With no `--part`, the kick hits the first step of every block and no other
  lane is written. A part gives one block its own cells on any DSL lane.
- `--steps-per-bar` is 16 for 4/4, 12 for 3/4, 14 for 7/8, 20 for 5/4.
- `--file` reads a phrase exported from the Drum Apparatus web app (Phrase
  Builder, Export phrase file). The file carries every lane with modifiers
  applied. Velocities are not carried over: the engine sets its own.
- It prints rows and inserts nothing. Paste them into a DSL section and use
  `groove`.

`riff` prints the counting it finds under each kick row, so a riff can be
named as a count and corrected as one. The layout rules are the same as the
web app's, pinned by a shared test file
(`skills/drum-apparatus/tests/fixtures/counting_vectors.json`).

## Stamp a phrase onto an existing take

`stamp` writes a counting phrase onto a bar range of a drum take that is
already in the project, and leaves everything else alone.

```bash
# preview: prints each bar before and after, writes nothing
python3 reaperd.py stamp --track Drums --phrase "3+3+5+5" --start-bar 9 --bars 4 --mode replace
# the same again with --apply writes it
python3 reaperd.py stamp --track Drums --phrase "3+3+5+5" --start-bar 9 --bars 4 --mode replace --apply
# other drums, and a whole phrase from the web app
python3 reaperd.py stamp --track Drums --phrase "3+3+5+5" --part B.china=X --lanes china --start-bar 9 --bars 4 --mode merge
python3 reaperd.py stamp --track Drums --file riff.phrase.json --start-bar 9 --bars 4 --mode replace
```

- `--mode` is required. `replace` removes the lane's notes in the range and
  writes the phrase. `merge` keeps them and adds the phrase on empty steps.
  `gate` keeps only the notes that land on the phrase and adds nothing.
- Each lane touches only its own drum, only inside the range. Other drums, CC
  data and everything outside the range are not read back any differently.
- `--start-bar` is 1-based, as REAPER shows it. The range must sit inside the
  drum item and all its bars must be the same length (4/4 is 16 steps, 7/8 is
  14); a range that mixes lengths is refused with the bar named.
- `--lanes kick,china` picks which of the phrase's lanes to stamp. Default: all
  it has. A plain phrase has only a kick lane unless `--part` adds more.
- New notes get their velocity and micro-timing from the humanize model and
  are separated from their neighbours by the golden rule. Notes already in the
  take are never re-velocitied or moved.
- The kit comes from `--map`, or from the take's own MIDI note names. A take
  with no note names needs `--map`.
- One undo step. The project is not saved.

MCP clients get the same steps as `profile_track`, `riff_grid`, `count_grid`,
`insert_groove`, and `stamp_phrase`. The two analysis tools parse the `.rpp` on disk, so save the
project first. On an unsaved project they describe stale material and say so.

## Humanize an existing take

`humanize` gives a flat drum item that is already on a track a dynamic
contour and micro-timing, in place.

```bash
python3 reaperd.py humanize --track drums --dry-run       # plan, print, write nothing
python3 reaperd.py humanize --track drums --amount 25     # 0-100 looseness (default 25)
python3 reaperd.py humanize --track drums --follow-lead   # copy the hand from your own bars
```

- The dynamic contour is always applied. `--amount` only scales the random
  spread and timing looseness on top of it.
- Fills build as a crescendo that peaks at the resolve instead of piling up
  on the ceiling.
- Under the metal style the golden rule is hardline
  (`skills/drum-apparatus/drumgen/goldenrule.py`): no drum hits the same
  velocity twice in a row, per drum, in time order. The neutral style does not
  enforce it.
- `--follow-lead` reads the velocity hand out of the bars you humanized by
  hand and carries it across the rest of the take instead of the shared taste
  model. It auto-detects the first flat bar. `--example-through-bar N` sets
  the boundary explicitly.
- `--seed` is fixed by default, so a run is reproducible.


## Monarch kit velocity rules (David, metal style)

Encoded in `styles/metal.json` under `drums.voice_profiles["RS Monarch"]` and
applied by `humanize` / `groovekit.render` when the metal style is active.
Alias: `RS_Monarch_live`.

| Piece | Velocity band | Notes |
| --- | --- | --- |
| Kick | 101-109 | Double-bass: every 2nd hit lighter (weak foot, drop 3-5) |
| Snare (groove) | 92-98 | Center and rimshot |
| Snare (blast) | 90-98 | Audible, not shotgun; mild fatigue sag over long blasts |
| Toms | 101-115 | Fills use an ascending crescendo; heaviest on the last toms |
| Crashes / china / splash | strong (~108-127) | Stay loud |
| Ride / hats | lighter | Harder when hitting with kick or snare; lighter between |
| Golden rule | gap >= 2 | No kit piece may repeat the same velocity twice in a row |

Blasts stay straight and tight. Detected as fast alternating kick/snare at
16th-or-faster spacing.
