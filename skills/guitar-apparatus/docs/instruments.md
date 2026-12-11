# Instrument reference — this rig's guitars & bass

Ground-truth specs behind the `guitargen` maps. Keyswitch numbers and the
measured pitch offsets live in `instruments/maps/argent.json`, `umansky.json`
and `nolly.json` (manuals plus the 2026-10-21 FFT), which `composer.artic`
loads. Edit those files, not code. Another library gets its own file through
`skills/instrument-setup`. MIDI numbers are absolute; note names in parentheses use Kontakt's C3=60
convention (so C-2 = MIDI 0), which is what the Argent UI shows.

## Shreddage 3.5 Argent (tracks `argent-l`, `argent-r`)

- **Instrument:** 9-string, sampled from a Schecter Damien Platinum (a Mick Gordon
  DOOM guitar). Lowest string tuned to **C#**. The engine picks string and fret
  from the MIDI note. On the measured patch it does **not** sound at concert
  pitch: see sounding pitch below.
- **Lowest playable note:** MIDI **25** (low C# string open). **MIDI 24 (C0) is the
  "Thrash note" keyswitch** (retriggers the last note) — do NOT root a riff there.
- **Palm mute:** the **Mute** keyswitch (C#-2 = **1**). The mute *degree*
  (very-muted → half-muted) is the **played note's velocity**, in five layers.
  The layer split points are unpublished; `composer.artic.PM_DEPTH` uses five
  even bands (**UNVERIFIED**). The default chug (`x`) is pm5, the top band,
  which stays out of the scrape zone.
- **Sounding pitch:** measured 2026-10-21, Transpose at 0, MIDI 28 sounds
  **C#1** — three semitones low (`pitch_offset` **-3**). That offset is
  patch-specific. Re-measure with `composer.measure` before trusting it on
  another rig. The number we *send* for the E riff root is still 28.
- **Power chords:** **Power Chord Mute** (E-2 = **4**) and **Power Chord Sustain**
  (D#-2 = **3**) auto-voice root+5th+octave from a single root note.
- **Articulation keyswitches** (MIDI note): Sustain 0 *(vel 1-116)*, Rake 0
  *(vel 117-126)*, Pinch Harmonic 0 *(vel 127)*, Mute 1, Staccato 2,
  Pwr Sustain 3, Pwr Mute 4, Pwr Staccato 5, Tremolo 6, Choke 7, Tapping 8,
  Natural Harmonic 9, Artificial Harmonic 10, FX 11. (Argent's TACT tab lets the
  user remap these; the above is David's/default layout.)
- **Behavioral keyswitches** live high (force string 104–112, 113 off; 114 legato
  on, 115 off) and FX/utility low (Slide 21, Fret noise 22, Slide-note 23, Thrash
  24). **UNVERIFIED:** the manual also lists F7 as "Fretting Mode: Polyphonic",
  which conflicts with MIDI 101 (auto). Neither 101 nor a guessed F7 note is sent.
  Legato-key velocity is **UNVERIFIED** (sent at 64, same as the other non-split keys).
- **Sources:** [manual PDF](https://impactsoundworks.com/manuals/Shreddage%203.5%20Argent%20Manual.pdf),
  [product page](https://impactsoundworks.com/product/shreddage-3-argent/).

## GGD The Nolly Bass Library (track `nolly-bass-library`)

- **Instrument:** Adam "Nolly" Getgood's **Dingwall NG2 6-string** — the bass tone
  on *Periphery V: Djent Is Not A Genre*. Kontakt Player library.
- **Range:** MIDI **28–79** (E0–G4). **Floor is E0 = 28** — it will not sound below
  that (why a first attempt at A0 = 21 was silent).
- **Articulations:** pick-based with an **intelligent alternate-picking** system;
  no slaps, taps, bends, pops, or slides. Driven here as plain notes (no keyswitches).
- **Pitch offset:** **UNVERIFIED**. Nothing has been FFT-measured on this
  library. The map assumes MIDI 28 sounds as low E (`pitch_offset` 0) until
  `composer.measure` says otherwise.
- **Paired root:** not the same MIDI number as the guitar. Argent MIDI 28 sounds
  C#1, which is below this floor, so `nolly_e` takes that pitch class an octave
  up (the derived `low_string`). `--low-string` still overrides one render.
- **Sources:** [product page](https://ggd.co/products/the-nolly-bass-library),
  [Sweetwater](https://www.sweetwater.com/store/detail/GGDNollyBass--getgood-drums-the-nolly-bass-library).

## Submission Audio Umansky Bass (map `umansky_b`)

Fingerstyle. Default tuning B0 E1 A1 D2 G2; the real floor in that tuning is
MIDI **35** (B0). Playable range in the manual is C0–C5 (24–84); notes below 35
need a retune (**UNVERIFIED** whether they sound).

- **Label offset 0.** MIDI 40 is labelled E1 and was measured at 41.2 Hz, which
  is that E1. Against scientific MIDI (note 40 would be ~82 Hz) the
  `pitch_offset` is **-12**. Do not transpose Umansky another octave to "fix" it.
- **Matched root.** Argent MIDI 28 sounds C#1, so the Umansky note is **37**.
  `matched_bass_root` derives this; pass `root=` after a fresh measurement.
- **Keyswitches** (C-2 = 0), re-sent on every articulation change including
  back to finger (0), because latch vs momentary has no documented default:
  0 finger, 3 ghost, 8 harmonic, 11 slide, 16 fret-hand mute. Slides also send
  a force-string key: 122 C, 123 G, 124 D, 125 A, 126 E, 127 B. The string is
  chosen as the highest open string at or below the note (**UNVERIFIED** against
  the engine's own choice). A slide cannot land on an open string.
- **Sources:** Umansky Bass user manual, pp. 8–10.

## Why guitar and bass are not the same MIDI number

Argent's E riff is *sent* as MIDI 28 and *sounds* a minor third lower. Locking
the bass to MIDI 28 makes it sound E against the guitar's C#. The bass root is
derived from the guitar's sounding pitch (`composer.artic.matched_bass_root`):
Umansky 37 in the same octave, Nolly the same pitch class folded up into its
E floor. `argent_e` still pairs with `nolly_e` so `band` keeps writing plain
notes for the Nolly track. Pass `--bass-map umansky_b` when the bass track is
Umansky.
