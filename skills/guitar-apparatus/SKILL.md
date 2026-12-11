---
name: guitar-apparatus
description: Render humanized guitar and bass MIDI (palm mutes, power chords, real chord voicings in any key, instrument keyswitches) from riff notation and insert it onto REAPER tracks. Use when the user asks for a guitar or bass part, a riff played on a virtual guitar or bass, or a whole rhythm section jam (guitar, bass and drums together) with shred or band.
---

# Guitar apparatus — humanized virtual-guitar/bass MIDI

The guitar-side counterpart to `drum-apparatus`. Renders believable, human-feeling
guitar and bass MIDI (real instrument keyswitches, palm mutes, power chords) and
inserts it onto REAPER tracks through the same bridge write path the drum groove
uses (`insert_midi_file`). Maps confirmed against the instruments' own manuals and
David's live UI (see `docs/instruments.md`).

## The instruments (this rig)

- **Guitar — Shreddage 3.5 Argent**: 9-string (Schecter Damien Platinum), lowest
  string C#; plays at concert pitch. Palm mute = the **Mute keyswitch** (C#-2 / 1),
  and the mute *depth* is the played note's **velocity** — not the mod wheel.
  **Power Chord Mute/Sustain** (E-2 / D#-2) auto-voice root+5th+octave from one
  note. Lowest *playable* note is MIDI 25 (low C#); MIDI 24 is the Thrash-note
  keyswitch, not a pitch.
- **Bass — GGD The Nolly Bass Library**: Dingwall NG2 6-string, pick-based (auto
  alternate picking), no slaps/taps/bends. Range MIDI 28–79, floor E0 = 28.
  `pitch_offset` 0 is **UNVERIFIED** (never measured).
- **Bass — Submission Audio Umansky**: fingerstyle, map `umansky_b`. Label
  offset 0 (MIDI 40 labelled E1, measured 41.2 Hz). Scientific `pitch_offset`
  -12. Slides send a force-string key (122–127).
- Map `argent_e` *sends* MIDI 28. The measured Argent offset is **-3**, so that
  note sounds C#1. Bass roots come from `composer.artic.matched_bass_root`
  (Umansky 37, Nolly folded up into its floor). The default `band` pair is still
  `nolly_e`. `--bass-map umansky_b` selects Umansky.
- Keyswitches, velocity splits, palm-mute bands (pm1–pm5, splits
  **UNVERIFIED**), ranges, strings and pitch offsets live in one file per
  library: `instruments/maps/<name>.json` (argent, umansky, nolly,
  plain-guitar, plain-bass). `composer.artic` and `guitargen.maps` load them;
  do not copy a table into code. A user's file in `instruments/maps/user/`
  wins by name. Another library: follow `skills/instrument-setup/SKILL.md`.
- Taste lives in the active style's `guitar` section (`styles/*.json`): the
  12 ms mute hold / 3 ms clamp, the default chug depth (`pm5`), and the
  velocity bands of open notes, chords and accents. `metal` is the original
  sound; `neutral` keeps the mechanics and plays open notes softer.

## What it does

- **Tuning + articulation maps** (`guitargen/maps.py`) — built from the
  instrument files' `riff_maps`: `argent_e` / `argent_csharp` (guitar),
  `nolly_e` / `nolly_csharp`, `umansky_b` / `umansky_csharp` (bass),
  `plain-guitar`, `plain-bass`, plus one map per user file (named after it).
  The `_csharp` pair sends Argent's open low string (MIDI 25). That sounds at
  22 after the measured -3 offset. Nolly's unverified offset is 0 and its floor
  is 28, so the paired root folds to MIDI 34. A plain map sends no keyswitches;
  its chord cells write root, fifth and octave out.
- **Riff notation** (`guitargen/riffs.py`) — one 16-char bar per line:
  `.`=rest `x`=muted chug `X`=accented (power chord) `o`=let-ring root (power
  chord) `g`=ghost `4`=fourth `5`=fifth `b`=tritone `7`=min7 `h`=octave (let-ring).
  Let-ring notes hold until the next onset. **So do chugs**, capped at
  `MUTE_CARRY` (2 steps): under the palm the string keeps sounding between picks,
  and that body is what carries one chug into the next. Only a ghost is short.
  **Connection cells** — what stops a riff sounding stabby: `_` TIES the previous
  note through this step (real note values, held over the barline, instead of a
  row of equal 16ths), and `~` SLIDES into the next note (fires Argent's Slide
  keyswitch and forces the overlap). Write phrases, not bars.
  **CHORD cells** — uppercase note names, read as a chord chart in the key of E:
  `E`=0 `F`=F#(+2) `G`=+3 `A`=+5 `B`=+7 `C`=+8 `D`=+10. Each fires Power Chord
  Sustain, which Argent voices root+5th+octave from the one note, so a section
  can actually MOVE harmonically instead of pedaling the open string. **Case
  matters** — `B`/`b`, `F`/`f`, `G`/`g`, `C`/`c` are different tokens; uppercase
  is the chord, lowercase is a single note.
  **Lead scale tones** (single ringing notes, for melodies over those chords):
  `s`=F#(+2) `3`=G(+3) `a`=A(+5) `5`=B(+7) `6`=C(+8) `7`=D(+10) `h`=E(+12), with
  `o` as E. Lift a lead into register with `--low-string 52` (E3) rather than
  inventing octave tokens — the same alphabet then reads as the E-minor scale an
  octave up.
  **More Argent articulations** (still one cell): `p` pinch, `q` rake, `z`
  staccato, `w` tremolo, `c` choke, `i` natural harmonic, `y` artificial
  harmonic. pm1–pm4 are hit arts (`"art": "pm3"`) rather than cells; `x` is pm5
  and `g` is pm1. The layer boundaries are UNVERIFIED.
- **Keys** (optional): `--key "A minor"` or an `@key A minor` line in the riff
  file. Root letter with `#`/`b`, then major, minor, dorian, phrygian, lydian,
  mixolydian, locrian or harmonic minor (a bare root is major, `Em` is E minor).
  The riff root moves to the lowest playable note that SOUNDS the tonic (the
  map's pitch_offset applied; `--low-string` still wins), and the melodic
  cells become scale DEGREES: `m s M`=2nd, `n 3`=3rd, `4 a`=4th, `f 5`=5th,
  `6`=6th, `k 7`=7th, `h`=octave, chord letters `F G A B C D`=power chords on
  degrees 2-7. `v`, `b` (tritone) and the cluster dyads stay chromatic. No key
  = every cell keeps its fixed interval in E, exactly as before.
- **Chord chart** (optional): `--chords "Am | F | C G"`, `--chords-file`, or
  `@chords` lines (they join in order). `|` separates bars, chords in a bar
  split it evenly, `.` holds the previous chord, `%` repeats the previous bar,
  a short chart loops. Symbols are SOUNDING names: root + nothing, `m`, `5`,
  `7`, `maj7`, `m7`, `dim`, `aug`, `sus2`, `sus4`, `add9`, `6`, `m6`, `9`,
  optional `/bass`. The cell **`*`** strums the chord sounding at that step as
  a real voicing (a fretboard shape from the map's `strings`, inside its range,
  nearest the previous chord). A `5` chord on Argent fires Power Chord Sustain
  on one note instead. The bass plays each chord's root, or its slash bass,
  under every cell. Flags win over the file's `@` lines.

  ```text
  @key A minor
  @chords Am | F | C G | E7
  *_______x.x.n_f_
  *___*___x.x.*___
  ```
- **Performance engine** (`guitargen/perform.py`) — deterministic musical contour
  drives dynamics (downbeats / pushes accent, ghosts sit back), RNG is only
  garnish, and a golden no-repeat rule keeps consecutive chugs off one velocity —
  the same taste model as the drum humanizer. Articulation is set by **keyswitch**:
  a fast root chug is Mute (single note), a root accent/hold voices a **power
  chord** (Argent auto-voices it), and melodic non-root notes stay single so a
  lead line reads as a line. **Double-tracking** is two *performances*, not a copy:
  same riff, different `--seed` on argent-l vs argent-r (live-proven width).
  **Legato** is deliberate, not accidental: a ringing note is held ~30 ticks PAST
  the next attack so Shreddage slurs (hammer-on/pull-off) instead of re-picking,
  the slurred note lands softer because it was fretted rather than struck, and
  anything not meant to slur is clamped to clear the next onset so micro-timing
  can never leave a flam. Dynamics also arc across a 4-bar phrase (`phrase_bars`),
  not just within each bar.
- **CC-aware SMF writer** (`guitargen/smf.py`) — notes + control change (CC is
  ready for mod-wheel maps; Argent does not need it).

## Commands

Prefer the REAPER MCP tools when they're connected (`insert_riff`, `cut_band`,
`humanize_take`). The `reaperd.py` commands below run from the Reaper Daemon
folder, the clone that REAPER loads the bridge from.

```bash
# THE one-liner: lay down / re-cut the whole 4-track jam (2 guitars + bass +
# drums), replacing whatever is on those tracks. Re-run it after any riff edit.
python reaperd.py band
# custom riff + drum DSL, other tracks/tempo:
python reaperd.py band --bars-file myriff.txt --dsl mydrums.dsl --tempo 138
```

`band` defaults to the session tracks (argent-l/argent-r/nolly-bass-library/
rs-drums-monarch), the demo riff, the bundled `examples/jam-e.dsl` drums, seeds
101/202/303, and `--replace` on. It's the smooth path — one command instead of
clear+insert four times.

Single-part commands (what `band` is built from):

```bash
# one part at a time; --replace clears the track region first
python reaperd.py shred --track argent-l --part guitar --seed 101 --replace
python reaperd.py shred --track nolly-bass-library --part bass --seed 303 --replace
python reaperd.py groove examples/jam-e.dsl --track rs-drums-monarch --replace

# a custom riff — one bar per line; spaces inside a bar are visual only
python reaperd.py shred --track argent-l --bars-file myriff.txt --position 0.0

# a general low-string probe for a NEW/unknown instrument
python reaperd.py shred --track argent-l --riff probe

# override the riff root once (e.g. try the low C# string)
python reaperd.py shred --track argent-l --seed 101 --low-string 25
```

Standalone (no REAPER): `python skills/guitar-apparatus/shredgen.py --riff demo
--part guitar --seed 101 --out out.mid`. Extra flags: `--key "A minor"`,
`--chords "Am | F"`, `--chords-file chart.txt`, and `--instrument-map NAME`
(an instrument file name, a riff map name or a path to a `.json`; it replaces
`--map` for a guitar part and `--bass-map` for a bass part).

## Two things to know

1. **Root note = `low_string`.** Every interval in a riff is relative to the map's
   `low_string` (the riff root, E=28 here). To move the key, pass `--key` (or
   change that one value / pass `--low-string`). For a brand-new instrument,
   run `skills/instrument-setup`; the `probe` riff plays sustained candidates
   so the floor can be found by ear.

2. **REAPER imports MIDI by reference on this build.** The inserted item points at
   the `.mid` file on disk — it is not copied into the project. So `shred` writes
   renders to `rendered-midi/` (gitignored) and **keeps** them; deleting the file
   empties the take (proven live). The `.mid` is the take's source of truth. If a
   project is moved, its `rendered-midi/` goes with it.

## Verify loop

A part is not done until it is heard in REAPER. After `band`/`shred`, read it
back with `get_midi_notes` (structure) and audition it (feel). Trust the ears
over the plan — re-cut the riff string, re-run `band`.

Note: `get_midi_notes` returns each note's position as **`ppq`** (with
`ppq_per_quarter`), not `tick` — a common trip-up, since the engine and tests
speak `tick`. Read `n["ppq"]`, and a track with more than one item needs an
explicit `item_index` (else `AMBIGUOUS_ITEM`).

A distorted high-gain tone flattens dynamics (the RMS envelope pins near max
whether a note is muted or open), and it masks pitch movement to the ear. If a
riff "sounds the same," the fix is usually musical — move the notes (pitch),
not just the velocity/articulation.

**"Stabby" / "pick-scrapey" is a note-LENGTH problem, not a velocity one**
(David, 2026-08-27). Do the arithmetic in milliseconds before reaching for
dynamics: at 188 BPM a 16th is 80ms, so a chug written as one step at the old
`ART_LEN` 0.55 was a 44ms note — a pick transient with silence behind it and no
note under it. A palm mute has to still be sounding when the next one is picked;
that continuous body IS what "carries each chug into the next." A contiguous
mute now ends 12 ms before the next pick, and every note that is not a slur
ends at least 3 ms before the next onset (the rules in `composer.artic`). A
chug before a rest still stops at `MUTE_CARRY` instead of filling the gap.
The second half of "scrapey" is
that on Argent the Mute keyswitch's velocity is the mute DEPTH and **low is the
scrape-like end** — a low velocity floor puts part of every riff in the scrape
zone. Raising velocity makes a chug *less* muted, so it is never the fix for
"give me more palm mute"; length is.

## Arranging a section that is not one riff

`band` renders ONE riff double-tracked across both guitars. A chorus usually is
not that shape — chords under one part of it, a harmonised twin lead under
another — so build it as separate `shred`-style inserts instead. Two rules:

- **One articulation per item.** A chord part and a lead part merged into one
  Kontakt instance fight over the keyswitch: whichever fires last wins for both,
  because a keyswitch is global to the instrument. Give each its own item.
  SEQUENTIAL items on one track are fine (bars 9-12 chords, 13-16 lead) — they
  never sound at once. Stacked/overlapping items on one track are not.
- **A harmonised twin lead is two tracks, not a dyad.** argent-l takes the
  melody, argent-r a diatonic third above, same rhythm. Each gets its own
  performance and its own side of the stereo field. Write the third out
  explicitly per note (minor or major depending on the scale degree); parallel
  shifting produces notes outside the key.

**`delete_items_in_range` deletes every item that OVERLAPS the range**, not just
the ones starting inside it (`pos < end and pos+len > start`). An item that ends
exactly ON the bar line you are clearing from is one float ULP away from
counting — clearing from bar 9 ate the previous section's bars 1-8 drum item,
whose end and bar 9 are the same number. Start the clear a few ms AFTER the bar
line: the section before ends at that line and stays safe, and anything starting
on the line still overlaps and is still replaced.

Position inserts with the bridge's `{"type": "bar", "bar": N}` rather than a
float in seconds — it lands on REAPER's own bar line with no drift.
