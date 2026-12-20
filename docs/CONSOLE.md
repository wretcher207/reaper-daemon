# Daemon Console

## Review a passage from several perspectives

In the development Codex console, scan a stereo master and check the
passages before sending anything to Astra.

```text
/qc file "C:/Music/Master.wav"
/panel qc
/qc play 1
```

These commands stay local. The scan needs at least one playable finding.
`/panel qc` lists the timing and total audio per reviewer. The panel uses
up to three excerpts of up to four seconds each. To send those excerpts
for two reviews, type the following command.

```text
/panel qc review 2
```

The producer considers pacing. The listener describes what holds their
attention. Each gets a fresh copy of the same recordings in a separate
turn. Neither sees the other answer, your chat history, filenames or
the scanner's findings. Both use the same model, so they can share the
same blind spots.

To choose the roles yourself, give the exact number of turns followed
by the names. Each review command starts a new set of turns. For example,
`/panel qc review 2 engineer mixer` sends the excerpts twice. You can
request a single perspective with `/panel qc review 1 listener`.

| Role | What to listen for |
| --- | --- |
| producer | Pacing and changes in energy |
| engineer | Performance timing and recording defects |
| mixer | Balance and separation |
| mastering | Delivery risks and how the sound might translate |
| musician | Motifs, groove and phrasing |
| listener | Attention and recall |

Choose up to six distinct roles. A failed attempt counts toward the
limit. The panel reports how many roles provided evidence, highlights
one passage and suggests a listening check. Use `/panel results` to
read the details locally. Use `/qc play 1` with the indicated excerpt
number to hear it again. A new scan clears the previous panel from
the console.

The console compares comments locally. It makes no edits and sends
no extra request to summarize the answers. Temporary copies are removed
after each turn. Local transcripts can include paths and comments.
The full report stays in `console/production/runs/<id>/panel.json`.

## Three drum directions in the development Codex console

Run `/structure` on a project with named regions and readable MIDI.
Use the track mappings for your instruments when available. Type
`/directions` to see the cached project name and up to eight region names.
Refresh the snapshot after changing projects or editing the passage.

```text
/structure
/directions
/directions Demo.rpp | Verse | 4 | drums=monarch-drums | build | hit | rest
```

This asks for four bars based on the Verse in Demo.rpp. Start with a
single kick, build by doubling the hat rate halfway through and leave
the last beat empty. Replace the project and region with the exact names
from your snapshot. The new phrase can be a different length from the region.

| Field | Choices |
| --- | --- |
| Length | 2 to 16 whole bars |
| Instrument | One mapped drum instrument, such as `drums=monarch-drums` |
| Brief | `build` doubles the hat rate, `thin` halves it, `hold` keeps quarter notes |
| First beat | `hit` for a kick alone or `rest` for silence |
| Last beat | `hit` for a kick alone or `rest` for silence |

The planner supports steady 4/4 at 40 to 320 whole BPM. It counts where
MIDI notes start across the region. Unmapped tracks may include
keyswitches. Check the warnings from `/structure` before relying on the result.

**Continuation** follows the passage's activity and offbeat emphasis.
**Contrast** moves the snare to beat three and changes the kick density.
**Wildcard** carries a repeating kick pattern across the bar line.
Each plan shows the first two bars. Every character covers a sixteenth
note. An X marks a hit and a dot marks a rest. The short ID identifies
the score. No MIDI, audio, or REAPER edits are created.

To comment on a plan in the latest set, use its name and give a reason.

```text
/directions feedback wildcard revise new | Give the ending more room
```

Choose `continuation`, `contrast` or `wildcard`, then `use`, `revise` or
`reject`, then `familiar`, `new` or `unsure`. Even `use` records feedback
only. A new structure scan or planning request clears the previous
feedback target. Plans and comments stay in `console/production/directions/`.
The console also keeps a local transcript. These commands make no model calls.

## Personal preferences in the development Codex console

Type `/taste` for help. Profiles start off. Choose a name and use it on
every command. Names and labels are case sensitive. Use a dash instead
of a space in a label. The text after the first `|` can contain spaces.

```text
/taste enable alex
/taste prefer alex fills instrument=drums | Leave room at the end
/taste reject alex fills project=demo instrument=drums | Long rolls
/taste show alex
/taste plan alex project=demo instrument=drums
/taste plan alex project=demo instrument=drums | {"fills":"Play through the ending"}
```

Here `fills` is the topic. The demo plan says to avoid long rolls.
The last command gives a different instruction for this request only.
Use the same topic to override an earlier choice. You can narrow a
preference with `project`, `style`, `instrument`, `task` and `context`.
Leaving every field out applies it across that profile. The console uses
the labels you give it. It does not read the open project to fill in gaps.

To record an exception, add details after a second `|`.

```text
/taste prefer alex tone task=mix | Dry vocals | {"exceptions":[{"context":"bridge"}],"alternatives":["Room reverb"],"confidence":0.8}
/taste plan alex task=mix context=verse
```

The dry vocal preference stays out of the plan for the bridge or when
the section is unknown. If two instructions at the same level disagree,
the plan flags the topic. Use the ID from `show` to change the wording
or withdraw a decision. Corrections keep the original scope and exceptions.
To change those, withdraw it and enter a new preference.

```text
/taste correct alex ID | Keep the last beat clear
/taste withdraw alex ID
/taste disable alex
/taste export alex
/taste remove alex ID
/taste erase alex confirm
```

Disabling pauses planning with that profile and stops new entries.
You can still inspect, export, withdraw or delete records. Enabling
again restores active preferences. Withdrawal keeps the entry for
review. Remove deletes one record. Erase deletes the named profile
and all its records. Profile names separate records within your local
account. Anyone with access to that account can use them.

### What recurs in your songs

Only add songs you own. Run `/structure` first with the instrument
maps you want to count. Type `/taste` to see the cached project name.
For tonal balance, first index your recording with `/refindex`.
Use one song label for both sources and a different label for each song.

```text
/taste my-structure alex demo | Demo.rpp | Drop D
/taste my-audio alex demo | "C:/Music/Demo.wav"
/taste catalog alex
```

Repeating a command updates that part of the song. Tuning is optional.
Enter it only if you know it. The catalog keeps a previously entered
tuning when you leave it out. It lists recurring region sequences,
intervals and distinct onsets per occupied guitar or bass track bar.
It skips unmapped tracks and tracks with MIDI warnings. The six numbers
for each recording are percentages of measured energy in the bands
30 to 120, 120 to 300, 300 to 800, 800 to 2000, 2000 to 5000 and
5000 to 12000 Hz. Use the ID from `catalog` with `remove` to delete a song
summary. The source audio and reference index stay intact.

Catalog counts, Keep and Undo never create preferences. Only explicit
preferences enter `/taste plan`. It displays local guidance without
changing a style, editing a song or sending anything to a model.
Blind reviews get no profile history. The store and JSON exports live in
`console/production/taste/`. Local console transcripts can include what
you typed and the replies. Deleting records leaves existing transcripts
and exported copies in place.

## Release checks in the development Codex console

Use `/qc file` with the full path to a local stereo master. The scanner
reads the file on your computer. It saves a private report under
`console/production/qc/` and lists up to three passages to check.

```text
/qc file "C:/Music/Master.wav"
/qc file "C:/Music/Master.wav" | {"peak_dbfs":-1,"lufs":-14,"tolerance_lu":1}
/qc play 1
/qc review
```

The second example sets your own sample peak and integrated loudness
targets. The default peak ceiling is 0 dBFS. No loudness target is assumed.
FFmpeg measures integrated loudness when available. True peak is unmeasured.
Use NumPy and SoundFile for file checks. Review also uses SciPy.

`/qc play 1` plays a local copy of the first flagged passage. The command
`/qc review` sends audio to Astra for one review of up to three
excerpts, each at most four seconds. The feedback covers those excerpts
only. The console keeps staged recordings locally and the transcript can
include the file path. Run another scan if the file changes.

For a project check, stop playback and name one track or one FX control.

```text
/qc midi Kit=drums
/qc midi Bass=umansky
/qc automation Bass | EQ | Output Gain
```

Use your exact track and plugin names or their GUIDs, and the exact
parameter name. MIDI timing requires the updated bridge. The drum check
looks for repeated velocities. Instrument maps identify keyswitches and
notes outside the mapped range. The automation check reads existing
envelope points. No command here adds markers, changes notes or renders
the project.

Listen before making changes. A planned pause can trigger a silence flag,
a hard hit can look like a click, and a deliberate switch can cause an
abrupt automation change.

## Musical timeline in the development Codex console

`/structure` reads the project without rendering audio. It checks the
markers, regions, tempo map and MIDI notes. Use `/structure Bass=umansky | Kit=drums`
when those tracks and instruments match your session. Use a track GUID
if names repeat. With no map, you get raw MIDI patterns. The report flags
takes it can't place reliably. Reload the updated bridge for note timing.

`/arrangement cached` analyzes the master excerpts already captured by
`/scout`. It stops if the recordings are missing or the project changed.
`/arrangement file` followed by the full path to a local mono or stereo
master scans the file on your computer. Both options report coverage.
Neither asks Astra to listen.

Use `/arrangement review cached` for a critique of the cached excerpts.
For a file, use `/arrangement review file` followed by its full path.
This sends up to three excerpts of up to eight seconds each to Astra
in one request. The console reports which ranges the listener retrieved,
the timestamps of its observations and a suggested arrangement change.
The console keeps staged clips locally and the transcript can contain
the path you typed. No project edits are made.

## Optional Codex listening pilot

Set `"provider": "codex"` in the local `console_config.json` and restart
the sidecar. Use a ChatGPT login with GPT-6.3 Astra access. Set `codex_path`
to the executable if REAPER cannot find it. Set `python_path` to a Python
interpreter with standard input and output. Switch back with
`"provider": "claude"`. The Claude setup and pricing rules below apply to
the default provider.

The Codex adapter starts a fresh CLI process for each model request. It keeps the last four
exchanges in memory until restart. The panel still writes local transcripts.
Codex CLI does not supply a dollar total, so the Claude dollar limits cannot
cap Codex use. The model can inspect the project and hear a staged recording.
Only explicit panel commands can request selection renders.

In the development checkout, the panel waits for the complete listening
response and checks that Astra retrieved every requested clip. A blind
comparison needs observations from both halves with times inside each
passage. If a clip is missing or the response fails validation, the panel
withholds the verdict and won't offer Keep for that trial. It won't retry
the request automatically.

After pressing Stop, let the current request finish closing before sending
another one. A render already in progress can still finish. You can use the
normal playback controls to judge a comparison yourself. A retrieval check
can't tell you whether Astra heard a difference accurately.

### Search a private reference library

The development Codex console can search local stereo files without
rendering the project or sending audio to Astra. Add one file or folder
at a time. A folder scan includes only the audio files directly inside it.
The optional label after the pipe describes the recording.

```text
/refindex "C:/Music/References"
/refindex "C:/Music/References/Track.wav" | chorus
/refsearch overall | cached
/refsearch low-end | "C:/Music/My Mix.wav" | 42 | 6
/refmatch 2
/refplay 1
```

The file example searches six seconds starting at 42 seconds. Omit both
numbers to use the first eight seconds or the available length. A cached
search needs a verified master recording for the current selection.
It stops if the cache is empty or stale.

| Search | What it compares |
| --- | --- |
| `overall` | Rhythm, pitch sequence, tone and style cues |
| `low-end` | Relative energy at 30 to 120 Hz and 120 to 300 Hz |
| `punch` | Short-term peaks and rises in energy |
| `tone` | Relative energy in six frequency bands |
| `melody` | Pitch patterns allowing a consistent key shift |
| `density` | Active time, accent rate and sustain |

Search returns up to three recordings and the start time of each match.
The scores describe the full mix. Other instruments can affect a bass
or guitar comparison. A weak overall fit stays marked for contrast even
when the requested feature scores highly. Unclear pitch can exclude a
recording from melody search.

`/refmatch 2` prepares the second result at matched loudness. The prepared
pair becomes pair 1 for `/refplay 1`. You hear your passage first, half
a second of silence, then the reference. The local report keeps original
levels separate from the matched measurements.

Use stereo files at 32 to 192 kHz, one second to 30 minutes long. Run
`/refindex` again after changing or moving a file. Identical copies share
measurements. The index stores local paths, labels and audio features
under `console/production/references/`. Source files stay in place.
Local transcripts can include paths, and matched pairs stay in
`console/listening/`.

### Compare a reference mix

Use the 3.31 development checkout with the Codex sidecar and the audio
dependencies listed under Audition below. Stop playback and clear solos.
Enter `/reference` alone for help. Replace the example path with a local
stereo file that SoundFile can read, such as WAV or FLAC at 32 to 192 kHz.

```text
/reference "C:/Music/Reference.wav" | auto | How clearly does the bass come through?
/reference "C:/Music/Reference.wav" | 42.5 | Compare the guitar attack.
/refmap "C:/Music/Reference.wav" | auto | Is the low end consistent across sections?
/refplay 1
```

- `/reference` uses the first one to eight seconds of your time selection.
  The second example starts the reference at 42.5 seconds.
- `/refmap` uses up to three windows from `/map`. Each uncached master
  render can pause REAPER for eight seconds. Both commands reuse verified
  captures while the project revision and media still match.
- `/refplay 1` plays the first full-rate matched pair locally with ffplay.
  Use 2 or 3 for later pairs. The project plays first, then half a second
  of silence, then the reference. Replay needs no render or model call.

Auto checks up to 30 minutes of audio at half-second intervals using
the same four cues you see in the panel. It favors the best available
tier, then separate windows within that tier. A reference passage can repeat
if it fits better. Use an exact timestamp to choose a passage yourself.

Both modes score each passage out of 100.

- **Rhythm (45%)** compares accent density, rapid bursts, gaps and pulse
  repetition using 20 ms energy measurements.
- **Melody (20%)** compares pitch patterns every 100 ms, allowing one
  consistent key shift between clips. Chords and backing parts count too.
- **Instrumentation (20%)** compares the balance across six frequency bands.
  EQ can change this score even when the instruments stay the same.
- **Genre compatibility (15%)** estimates stylistic overlap from low and high
  attack rates, sustain and how often pitches stand out in the mix.

These estimates come from the stereo masters. You can't identify individual
instruments or assign a genre from them.

| Score | How to use the pair |
| --- | --- |
| 80 to 100 | Strong match. Check the arrangement by ear. |
| 55 to 79 | Usable for a limited comparison. Listen for the flagged difference. |
| 0 to 54 | Weak. Use for contrast only. Try another passage before changing the mix. |

A rhythm score below 55 caps the total at 54. That includes clips shorter
than three seconds or with fewer than one distinct accent every two seconds.
If either passage lacks enough clear pitch, the panel shows melody as
unclear, rescales the other weights and caps the total at 79.

The report records the four components, the main limitation and the indices
of comparable pairs. Astra is asked to leave weak pairs out of mix advice
and recommend another passage if none qualify. All pairs remain available
for replay. No time stretching, pitch shifting or processing of the original
file takes place.

The panel attenuates each pair to match integrated loudness within 0.1 LU,
then verifies the copy sent to Astra. A positive band difference means more
energy in your mix at the matched level. The report also covers crest factor,
dynamic spread, stereo balance between mid and side, and mono fold-down.
Differences can come from the performance and arrangement. Listen before
choosing any EQ setting. The model can inspect existing controls and suggest
a reversible test. Neither comparison applies an edit.

Use music you can share. The panel sends the paired excerpts and measurements
to Astra. The reference file stays local. Local panel history can contain the
typed path. Matched recordings and `reference.json` stay in
`console/listening/`. Restarting the adapter clears the replay slots.

### Review a song

The combined 3.29 and 3.30 features need the development checkout, its
matching bridge and a fresh Codex sidecar. Use the same audio dependencies
and permissions as Audition below. Stop playback and clear solos. Each
render can pause REAPER for up to eight seconds. Complete pending Redo
before previewing EQ. The commands leave your time selection alone.

| Type in the panel | What happens | Maximum renders |
| --- | --- | --- |
| `/map` | Lists sample starts, item starts, named cues and possible repeats. | 0 |
| `/scout Where does the bass lose definition?` | Compares master passages. If you selected one to three tracks, Astra picks one passage for a second pass with those stems. | 6 |
| `/without Bass - stem &#124; 3` | Compares window 3 with the same passage through the master while the named track is muted. | 2 |
| `/songcheck Bass - stem &#124; Parallax X &#124; EQ 1500 Hz &#124; +3.0 dB` | Previews one gain setting in each window and restores it after each render. | 6 |
| `/flag 3 &#124; Check bass attack` | Adds a REAPER marker at the start of window 3. One Undo removes it. | 0 |

Count windows from 1 in map order. The first starts at the first eligible
item. Later windows favor named cues and clusters of edits in separate
parts of the timeline. A short song or a gap can yield fewer than three.
Times are in seconds. A constant tempo map also gives the containing bar.
Equal item lengths can suggest a repeat even when the notes differ.
The survey hears at most 24 seconds. Check other passages with `/listen`.
A silent capture stops the review. A project change invalidates cached audio.

Only the producer can request a mute, gain preview or marker. The mute
comparison plays the full mix first, then the version without the track.
It refuses mute automation. Compression and other downstream effects may
respond differently. The blind gain check shuffles each pair independently
and matches within 0.1 LU. Astra gets the recordings without project tools
or chat history. A split
decision is a reason to check a passage again. Use `/audition` on a time
selection if you want the option to Keep. No song command saves the project.

### Three-stage blind listening

In the development Codex panel, `/audition` and `/songcheck` each use
**three Astra turns**. Each turn sends the same matched audio to a fresh
session. A song check covers up to three pairs in those three turns.
The panel reuses the recordings, so the render count stays the same.

1. **Detection.** Astra answers one question by ear. For the default
   balance check it picks the passage with less bass relative to the
   mids or reports a tie. Measurements stay hidden during this turn.
2. **Evaluation.** A second session hears the pairs and sees the detection
   results, timed observations and local measurements. It explains what
   changed in the mix and any tradeoffs without picking a winner.
3. **Preference.** A third session hears the pairs, sees the evidence
   and evaluation, then makes a choice for your priority. A preference
   requires an audible difference in the first turn.

The report shows the first reading minus the second. For bass, a negative
value means the first passage has less bass relative to the mids. A
discrepancy is a reason to listen again. A small numerical difference can
be inaudible. **No audible difference** refers to the requested cue.
**No preference** means neither mix wins. Astra can hear a difference in
guitar brightness and still find the notes equally clear. **Inconclusive**
means the evidence was unclear. A detection tie cannot produce a winner.

A missing recording, invalid result or cancellation stops the sequence.
The panel withholds Keep and never retries automatically. You decide
whether to Keep after a valid audition. Your taste profile stays local.

Append an optional fifth field to set the priority for either command.

```text
/audition Bass - stem | Parallax X | EQ 1500 Hz | +3.0 dB | focus=punch
```

| Priority | Detection question | Local comparison |
| --- | --- | --- |
| `balance` (default) or `weight` | Which has less bass? | 30 to 150 Hz relative to 400 to 2,000 Hz |
| `mids` | Which has more congested mids? | 200 to 400 Hz relative to 400 to 2,000 Hz |
| `treble` | Which sounds brighter? | 4 to 12 kHz relative to 400 to 2,000 Hz |
| `space` | Which sounds wider? | Side power relative to total power |
| `punch` | Which has sharper attacks? | Peak level relative to RMS |
| `guitar` | Where are the guitar notes more distinct? | 2 to 4 kHz relative to 400 to 2,000 Hz |
| `drums` | Which has more pronounced drum attacks? | Peak level relative to RMS |
| `dynamics` | Which has more contrast? | Spread of short-term RMS levels |

These numbers describe the whole mix. Other instruments can change them too.
A larger peak relative to RMS, for example,
doesn't establish that the drums sound punchier.

### Audition one gain change

Use the Codex panel with the full 3.28 checkout and bridge, audio writes
enabled, NumPy, SciPy, SoundFile and FFmpeg. Stop REAPER, clear solos and
select at least one second. Enter the track name, a unique part of the
plugin name, the parameter name and its proposed reading. Press Ctrl+Enter.

```text
/audition Bass - stem | Parallax X | EQ 1500 Hz | +3.0 dB
```

This example uses an existing EQ band. It leaves the bandwidth alone.
Use a gain control that reads in dB, with no automation envelope. The
panel checks 81 evenly spaced positions against the plugin's display.
If none matches uniquely, a verified value such as `normalized 0.625`
can go in the last field. That number depends on the plugin.

Expect two pauses while REAPER renders the same passage through the
master, up to eight seconds each. The bridge checks the temporary value,
rolls back its own preview in REAPER's undo history and checks the
original setting before review. This can replace your Redo history and
leave the preview available under Redo. Finish any pending Redo first.
The project can appear modified. The bridge never saves it.

The panel turns down the louder recording and leaves peak headroom. Both
the local pair and the copy for Astra must match within 0.1 LU. The panel
shuffles the order and sends one stereo recording with a half-second gap.
Astra gets no chat history, project tools, proposed setting, filenames or
measurements. It can choose either passage or neither. The panel reveals
the order after the review. Separate renders can vary with sampled
instruments, so a preference on one pass is worth checking by ear.

| Button | What happens |
| --- | --- |
| Hear | Plays the matched pair in review order with ffplay on your default device. |
| Keep | Checks the project, media, routing and knob again, then applies the change in one undo block. |
| Revert | Discards the proposal. The original setting was already restored. |

The typed commands are `/hear`, `/keep` and `/revert`. Keep expires after
30 minutes. Restarting the adapter clears the decision. Local recordings
remain under `console/listening/`. After a timeout, check the actual knob
before trying anything else. Avoid using Undo to dismiss an audition.

### Diagnose a mix

Use the full Python checkout with the 3.27 bridge, audio writes enabled,
NumPy, SciPy and SoundFile. Stop playback, drag a time selection and select
zero to three tracks. No selected tracks means master only. Clear solos first.
Type `/diagnose Can I hear the bass attacks under the guitars?` and press
Ctrl+Enter. This authorizes up to four renders and sends those recordings and
measurements to Codex. REAPER pauses for each render. A long selection uses
the first eight seconds. Rendering and plugin setup may take longer.

The panel compares identical time ranges. The master includes its effects.
Stems include track effects and incoming signals, with downstream effects
bypassed. Folder captures include their children. Soloing cannot separate
instruments already printed together. The bridge brings offline project media
online when needed, checks source availability again after rendering, and
verifies restoration of render settings, solos, selection and FX bypass.
The client compares routing and track snapshots. Media stays online subject
to REAPER's background preference.

Each source has integrated LUFS, sample peak, RMS, crest factor, short-window
level spread, mono fold-down loss and band levels. Stem pairs rank the bands
with the most shared energy. The reported difference is the median first
minus second level in 100 ms frames where both bands are within 30 dB of
their respective strongest band frame. Overlap alone cannot establish masking.
Listen for the proposed problem and audition one change before deciding.

`/listen` and `/diagnose` reuse up to 16 verified captures in the running
adapter. A project edit, bridge reload, changed routing, changed audio file
size or timestamp, different window or failed checksum forces fresh audio.
Use `/diagnose --refresh` or `/listen --refresh` after an external instrument
or plugin change REAPER might not report. Save A and Save B always render
fresh takes. Files and JSON reports remain local under `console/listening/`.

### Listen and compare

Install NumPy, SciPy and SoundFile in the adapter's Python environment.
Put FFmpeg and ffplay on PATH. Stop playback and drag a time selection of
at least one second. The four default Codex buttons use the master output,
including the current mix and solos. Capture blocks REAPER briefly. For
long selections the panel takes the first eight seconds.

| Button | Command | Result |
| --- | --- | --- |
| Listen | `/listen` | Render once and send the audio to Astra. Append a question to focus the review. |
| Save A | `/a` | Capture a local baseline. Use `/a last` to reuse the previous Listen take. |
| Save B | `/b` | After adjusting your mix, capture the same source and range. Match both copies by turning down the louder version and leaving peak headroom. |
| Compare | `/compare` | Send A, half a second of silence and B to Astra. Append a question if desired. |

Type `/play`, `/play a` or `/play b` to hear matched files on your default
audio device without sending audio to a model. For a single selected track
use `/listen track`, `/a track` and `/b track`. Unverified isolation, silence,
changed targets and mismatched ranges stop the comparison. The local pair
uses the capture rate. The model pair uses stereo PCM at up to 32 kHz.
Both must measure within 0.1 LU. No fader, project save or FX edit is needed.

Restarting the adapter clears the slots. Audio files remain under the
ignored `console/listening/` folder until removed. Saving a new A clears B.
Custom quick actions replace the default buttons. The typed commands still work.

Outside a selection command, the archived listening tool reads
`console/audition/clip.wav` and `clip.json`.
The JSON contains the WAV's lowercase SHA-256 under `sha256`, plus project,
scope, start_seconds and duration_seconds. The WAV must fit in 2,500,000 bytes.
Asking to listen can send that recording to the model. Changing projects
does not change the recording. Only claim a listening result when the client
actually supplies audio. A file path, checksum or loudness number is insufficient.

To prepare local blind trials from an approved stereo WAV, run
`python tools/listening_test.py input.wav console/trial-01` with NumPy,
SciPy, SoundFile and FFmpeg installed. Use a new output folder. The first
four seconds play twice per trial with a half-second gap. Write down which
half changed and how before opening `key.json`. There are two unchanged
pairs and three effects in both orders. This checks detection on one passage.

## Claude Code

A chat box docked inside REAPER. You type, a headless Claude Code session
answers through the same bridge every other surface uses, and the answer
arrives without an alt-tab, without retyping what track is selected, and
without leaving the transport.

The console is three processes and a folder of files:

```
REAPER (UI thread)                    this machine                (paid session)
┌────────────────────────┐   files    ┌────────────────────┐  NDJSON  ┌────────────┐
│ reaper_daemon_console  │ ◄────────► │ console_sidecar.py │ ◄──────► │ claude.exe │
│ .lua  (ReaImGui panel) │  console/  │ (broker, stdlib)   │  stdio   │ + MCP:     │
└────────────────────────┘            └────────────────────┘          │ reaper_mcp │
        ▲                                                             └─────┬──────┘
        │ ordinary REAPER API calls (audition strip)                        │
        ▼                                                                   ▼
   the live project ◄──────────────── inbox/ outbox/ ◄──── the file bridge ─┘
```

- **The panel** (`bridge/reaper_daemon_console.lua`) owns no logic about what
  Claude should do. It moves prompt/control files out, tails the transcript in,
  and draws status. One exception: the audition strip (Locate, A/B, Loop, Undo)
  runs as ordinary REAPER API calls in-process, because the panel IS inside
  REAPER — no bridge round trip, no render, no paid turn.
- **The sidecar** (`console_sidecar.py`, stdlib only) owns one long-lived
  headless Claude Code session with `reaper_mcp.py` wired in as its MCP server,
  and enforces the money and liveness rules the CLI does not.
- **The bridge** is the same `inbox/`/`outbox/` file protocol everything else
  uses. The console adds no new command surface to it.

## Trust statement, in plain words

The console session runs with **full authority and no approval prompt**
(`--permission-mode bypassPermissions`). A misread prompt can delete a track,
insert MIDI, or start a render. That was a deliberate decision: in-panel
approval modals were rejected as friction that kills the point of the tool.

The session gets the Reaper Daemon tools plus read-only file tools
(`--tools Read,Glob,Grep`), with no shell, no file writes and no web access, so
a track or plugin name in a project someone sent you can't talk it into running
commands on your computer.

What protects you, and its exact limits:

- Every bridge mutation runs in a REAPER undo block. **One Ctrl+Z reverts it.**
- Undo does **not** cover files written to disk: rendered WAVs, inserted `.mid`
  files, overwritten media. The operating contract
  ([console_contract.md](console_contract.md)) requires the model to announce
  destruction in one sentence first, but the enforcement is the contract, not a
  prompt.
- The bridge has no project-save command. Writing your `.rpp` is your Ctrl+S,
  always (`save_project` exists on the file bridge behind the risk gate, but
  the console contract does not use it).
- Console captures are clamped to 8 seconds (see freeze clamp below), so a
  measurement request cannot freeze REAPER for minutes.

Also know: the Claude Code CLI writes its own transcript to
`~/.claude/projects/<slug>/<session>.jsonl` — outside this repo and outside
this repo's `.gitignore`. `console/` (transcripts, raw event logs) is
gitignored here, but the CLI's copy is not ours to manage.

## Setup

1. Install the bridge normally (`install.sh` / `setup/install.py`) and confirm
   `python reaperd.py status` says CONNECTED with REAPER running.
2. Install **ReaImGui** (via ReaPack). The panel is written against 0.10.x /
   Dear ImGui 1.92.
3. Register the panel as an action, once: REAPER menu **Actions → Show action
   list → New action → Load ReaScript**, pick
   `bridge/reaper_daemon_console.lua`. Bind a key or add a toolbar button if
   you like. Run it; dock it where you want it.
4. The panel **starts the sidecar itself** when it isn't running. No terminal
   needed. (You can also run `python console_sidecar.py` by hand, or
   `python console_sidecar.py --once "<prompt>"` for one panel-less turn.)
5. Optional: copy `console_config.example.json` to `console_config.json` in
   the repo root and edit. Every key is optional; defaults are baked into the
   sidecar. The config is read from the file, never argv, so nothing lands in
   a process listing.

Requirements beyond the bridge: `claude` (Claude Code CLI) on PATH or pointed
at by `claude_path`, and ReaImGui. Nothing else — the sidecar is stdlib-only.

## The file protocol

All paths relative to the repo root. Atomic replace (`.tmp` + rename, with a
bounded PermissionError retry for Windows readers):

| file | writer → reader | what it is |
| --- | --- | --- |
| `console/state.json` | sidecar → panel | status, cost, queue, `last_change` |
| `console/panel.json` | panel → sidecar | heartbeat; the dead-man input |
| `console/prompts/<stamp>-<hex>.json` | panel → sidecar | one prompt + focus envelope |
| `console/control/<stamp>-<hex>.json` | panel → sidecar | interrupt, ack_warn, restart |
| `console/sidecar.lock` | sidecar only | singleton lock |
| `console/cost.json` | sidecar only | daily spend, survives restarts |

Append-only, never renamed, one complete line per write:

| file | what it is |
| --- | --- |
| `console/events/<session>.jsonl` | normalized events the panel renders (tailed by byte offset) |
| `console/raw/<session>.jsonl` | every child stdout line verbatim (redacted) |
| `logs/console_sidecar.log` | human-readable sidecar log |
| `logs/console_panel.log` | human-readable panel log |

Ids are timestamp-prefixed so a sorted listing is chronological — same lesson
the bridge learned.

**The focus envelope.** Every prompt carries the live selection: selected
track (name + GUID), edit cursor bar, time selection in bars, tempo,
transport state, project name, dirty flag (`bridge/reaper_focus.lua`). "The
drums" with one track selected means the selected track; the model is told to
use the envelope instead of re-fetching context.

## Money rules

Model: **Opus, `--effort medium`, hermetic** (`--setting-sources ''
--strict-mcp-config --disable-slash-commands` — without all three the child
loads 129 tools, 7 remote connectors, and 13 global hook events that would
fire PowerShell inside a DAW).

Measured cost, real numbers (2026-08-09, claude 2.1.225): a cold turn
**$0.56** (53k cache-creation tokens at 1h TTL); a brand-new session inside
the 1h cache window **$0.07**; a warm turn **$0.028**. The expensive event is
the cold start, not the conversation — an afternoon of steady use runs $2–4,
plus ~$0.53 whenever the prefix falls out of cache.

Enforcement, all sidecar-side because the CLI's `--max-budget-usd` is
advisory and latching (it checks pre-turn, overshoots by one turn, then
answers every later turn with an 8 ms error):

- `daily_budget_usd` (default $10) — the real hard stop, persisted in
  `console/cost.json` across restarts.
- `turn_warn_usd` (default $0.25) — a turn costing more than this **blocks
  the next Send** until you acknowledge in the panel. There is no cheap
  mid-turn ceiling, so the gate is pre-flight on the following turn.
- `session_budget_usd` — optional per-process cap.
- Per-turn cost is the *difference* between consecutive cumulative
  `total_cost_usd` results; the panel shows it per turn and per day.

**Explicit non-goal: there is no cache keepalive timer, and there will not be
one.** Pre-warming a 25k-token prefix every 5 minutes for an 8-hour day costs
about $9 for zero work. An idle session costs nothing; one cold turn after
lunch costs pennies. The panel shows "cache cold" and we eat it.

## Liveness rules

- **REAPER freezes itself during captures** — a synchronous render blocks the
  UI thread, the panel misses defer ticks, and `panel.json` goes quiet.
  Measured: a 9.28 s block cost ~295 missed ticks and a 9.66 s heartbeat gap.
  Panel silence is therefore NOT evidence of death.
- The **dead-man switch** is a compound predicate: kill the child only when
  `panel.json` is stale `deadman_seconds` (default 300 s, deliberately above
  the 180 s capture timeout) AND the bridge is not mid-render AND no turn is
  in flight. A missing heartbeat file reads as "unknown", not "dead". If the
  panel dies, the paid session is killed rather than left running.
- `turn_timeout_seconds` (default 900 s): a turn with no result is
  interrupted, then the child is killed and resumed — without this a hung
  turn pins `turn_in_flight` and the dead-man can never fire.

**The freeze clamp.** The sidecar sets `REAPER_DAEMON_CONSOLE_MODE=1` on the
MCP child, and console captures clamp to 8 seconds across
`capture_track_audio`, `verify_change`, `tune_param`, `analyze_track`, and
`compare_tracks` (override:
`REAPER_DAEMON_CONSOLE_MAX_CAPTURE_SECONDS`). The clamp is announced to the
model as `console_note` *inside the JSON body* — the panel decides a result
is structured by its first character, so a prose preamble would make every
measurement opaque.

## The audition strip

After a mutating tool call, `state.json` carries `last_change` (tool, a
producer-readable summary, track, FX, bar range) and the panel draws a strip:
**Locate · A/B · Loop · Undo**, then verdict buttons — `too much` /
`not enough` / `wrong direction` / `try another` / `keep it` — each of which
sends a follow-up prompt with no typing.

Rules baked in (do not regress them):

- A tool call is parked until its result lands. A refused mutation never arms
  Undo. UNVERIFIED *does* promote, and the strip prints `unverified`.
- A/B is an FX-enable toggle, never undo/redo — undo/redo A/B lies the
  instant you edit between presses. No FX to toggle means the reason is
  printed where the button would be.
- Bar provenance travels: `bars 17-24` from the tool and `bars 17-24 (your
  selection)` from the focus envelope are different claims.
- The focus on a change is the one that came WITH the prompt, not the live one.
- Read-only tools and `dry_run` calls never become the last change.

## Config reference

See `console_config.example.json` — it is the reference, every key commented.
Highlights: `claude_path` (a `.cmd`/`.bat` shim is refused — killing a shim
leaves node alive holding a paid session), `model`/`effort`, the three budget
keys above, `deadman_seconds`, `turn_timeout_seconds`, `event_line_cap`
(bytes per normalized event line; full text always lands in `console/raw/`),
`retention_days`/`retention_bytes`, and `quick_actions` (label + prompt pairs
rendered as panel buttons).

## Operating contract

The system-prompt rules the session runs under are
[console_contract.md](console_contract.md): three-sentence answers, use the
focus envelope, announce freezes before measuring, never claim an unmeasured
improvement, relay verify statuses verbatim, refuse to profile a dirty
project, and stop when the bridge is stale instead of paying for retries.

## Not shipped via ReaPack

ReaPack delivers Lua only. The panel is useless without the Python sidecar
and carries an undeclared ReaImGui dependency, so shipping it there hands
strangers a broken window. The console is **clone-only**: it ships in the
cloned repo, and the ReaPack package remains bridge-only.
