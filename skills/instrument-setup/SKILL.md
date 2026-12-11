---
name: instrument-setup
description: Walk a user through adding their own guitar or bass sample library to Reaper Daemon so the riff writers (shred, band, composer.artic) can play it with its real keyswitches, range and tuning. Use when someone's guitar/bass is not Argent, Umansky or Nolly, when a write fails with "unknown instrument", or when they ask to set up, map or calibrate a guitar/bass library.
---

# Instrument setup: a user's own guitar or bass

The writers play a library through one JSON file in `instruments/maps/`.
Shipped: `argent`, `umansky`, `nolly`, and the generic `plain-guitar` /
`plain-bass`. A user's file goes in `instruments/maps/user/` (gitignored) and
wins over a shipped file with the same name. Build it with the pure helpers in
`skills/guitar-apparatus/guitargen/setup.py`; nothing is written until `save`.

```python
import sys; sys.path[:0] = [r"<repo>/skills/guitar-apparatus", r"<repo>/skills/composing-workflow", r"<repo>"]
import reaperd
from composer import measure
from guitargen import setup
```

Steps marked **LIVE** need REAPER running with the bridge; the rest are offline.

## 1. Ask, then look (offline)

Ask in one message: the library's name, guitar or bass, the REAPER track it
is loaded on, and whether it uses keyswitches. Then look for its manual on disk
(the library folder's `Documentation`, or the Kontakt library folder): search
for `*.pdf` with the library name. Read the keyswitch / articulation pages.
No manual: say so and plan on reading Kontakt's keyboard (keyswitch keys are
coloured) with the user.

```python
m = setup.new_map("my-strat", "guitar", "Ample Guitar SC",
                  template="keyswitched")        # or "plain" for no keyswitches
```

The name is lowercase with `-`/`_`. It becomes the map name for
`--map` / `--bass-map` / `--instrument-map`.

## 2. Range and tuning (offline, confirm with the user)

From the manual or Kontakt's keyboard: lowest and highest playable MIDI note,
the open strings low to high, and the riff root (the note `x`/`o` cells send,
usually the lowest open string).

```python
setup.set_range(m, 40, 86)
setup.set_strings(m, [40, 45, 50, 55, 59, 64])   # enables real chord voicings
setup.set_root(m, 40)
```

## 3. Measure the sounding pitch (LIVE)

Labels and Transpose knobs lie. Probe two or three notes on the user's track,
plus a baseline, and FFT them. `probe` solos the track (add any bus it routes
through to `also_solo`), always unsolos and deletes its item. Ask before you
probe: it adds and removes an item past the song end.

```python
res = measure.probe(reaperd.send_type, "Strat", [40, 52], bpm=120, bar=201,
                    out_dir=r"<scratch>\probe", baseline=True)
a = measure.analyze(res[1]["file"])              # needs numpy + soundfile
setup.record_pitch(m, sent=52, analysis=a)       # stores pitch_offset, marks it measured
```

Check the peaks: the lowest strong one is the fundamental and the harmonics
above it should agree. A silent capture is not a measurement. If `analyze`
cannot run (no numpy), leave `pitch_offset` at 0 and tell the user it is
UNVERIFIED.

## 4. Keyswitches and articulations (offline, confirm every number)

Read each keyswitch note from the manual or the user reading Kontakt's
keyboard. Never guess a number. Say which note-naming the source uses
(Kontakt C-2 = MIDI 0; some manuals use C3 = 60) and convert to MIDI.

```python
setup.add_keyswitch(m, "sustain", 24, slot="sustain")
setup.add_keyswitch(m, "mute", 25, slot="mute")
setup.add_keyswitch(m, "power", 26, slot="pwr_sustain")   # only if the library voices power chords
setup.add_split(m, "sustain", "pinch", 117, 127, 127, slot="pinch_harmonic")  # velocity-chosen
setup.set_palm_mute(m, "mute", {1: (30, 70), 2: (72, 120)})   # depth = note velocity
setup.set_legato(m, "legato_on", "legato_off")   # both added with add_keyswitch first
setup.set_slide(m, "into_next", key="slide")      # or "force_string" + set_force_string
setup.set_keyswitch_mode(m, "latch")              # or "momentary"
setup.add_articulation(m, "sus", "sustain", "ring", (82, 112))   # token-DSL tags
setup.add_note(m, "Keyswitches from the manual p12", source=True)
```

`slot` names the riff engine's articulation the key serves: guitar
`setup.GUITAR_SLOTS`, bass `setup.BASS_SLOTS`. Mark anything you could not
confirm with `add_note(m, "UNVERIFIED: ...")`.

## 5. Validate and save (offline)

```python
print(setup.validate(m))     # [] means ready; otherwise fix each sentence
path = setup.save(m)         # instruments/maps/user/my-strat.json
```

Validation catches keyswitches inside the playable range, two keyswitches on
one note, overlapping velocity splits or palm-mute bands, tags that point at a
missing keyswitch, open strings outside the range, and unknown slots.

## 6. One-bar test (offline render, LIVE listen)

```python
events, info = setup.test_render(m)              # offline: check notes and keyswitches
```

Then render and insert one bar on the user's track and ask them to listen:

```bash
python reaperd.py shred --track "Strat" --map my-strat --bars-file onebar.txt --position 0.0
```

(A bass: `--part bass --bass-map my-bass --map <the guitar map it plays under>`.) Read it back with
`get_midi_notes`. Fix what sounds wrong in the map, `save(m, overwrite=True)`,
and re-run.

## Hand-off

Tell the user the map name, what was measured vs taken from the manual, and
anything UNVERIFIED. They write riffs against it with `--map <name>` (guitar)
or `--bass-map <name>` (bass); `--key` and `--chords` work on any map.
