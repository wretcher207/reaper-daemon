# Astra implementation playbook

Use this file to resume work. The [production spec](ASTRA-PRODUCTION.md) owns behavior and acceptance criteria. Check the tracked code and tests, then the latest local HANDOFF.md section for live evidence. The queue records dependencies.

## Package queue

P00 has an offline implementation in [production_evidence.py](../production_evidence.py)
and [round-trip tests](../tests/test_production_evidence.py). P01 is wired
into the development adapter. P02 has an [offline benchmark and scoring guide](ASTRA-BENCHMARK.md).
Four generated P02 trials returned valid, correct live responses. Broader
qualification remains open. P03 has a [generated offline investigation](../tools/focus_mix.py)
and [replay checks](../tests/test_production_focus.py). The panel command
remains disabled. P04 has an [offline proposal planner](../production_mix.py)
and [validation tests](../tests/test_production_mix.py). P05 has an [offline reversible trial](../production_trial.py)
and [controller tests](../tests/test_production_trial.py). P06 has a
[generated section comparison](../tools/mix_check.py) and
[multi-window tests](../tests/test_production_check.py). P07 adds a
[project map](../song_timeline.py) and [audio analysis](../timeline_audio.py)
to the development Codex console. See [console instructions](CONSOLE.md).
P08 adds [private reference search](../reference_library.py) and
[generated retrieval checks](../tests/test_reference_library.py).
P09 adds [release checks](../production_qc.py) and a
[generated detector benchmark](../tools/qc_benchmark.py).
P10 adds [opt-in preferences](../producer_preferences.py) and descriptive
catalog summaries in the [development console](CONSOLE.md).
P11 adds [local drum directions](../creative_candidates.py) with
[offline tests](../tests/test_creative_candidates.py).
P12 has a [simulated drum comparison](../creative_audition.py) and
[generated controls](../tests/test_creative_audition.py). Live audition
of the P11 directions remains disabled.
P13 adds [serial panel reviews](../production_panel.py) with
[scripted offline checks](../tests/test_production_panel.py).
P14 adds an [offline bounded mix run](../production_run.py) and
[generated controls](../tests/test_production_run.py). Live mix runs
and automatic Keep are disabled.
The live plugin gate and broader listening qualification remain open.

| ID | Requires | Deliverable | Existing regression tests under tests/ |
| --- | --- | --- | --- |
| P00 | None | Verifiable pair records and offline replay | test_console_listening.py |
| P01 | P00 | Validated listening turns and cancellation | test_console_codex.py, test_console_sidecar.py |
| P02 | P01 | Blind evaluation harness and qualification report | test_console_codex.py, test_reference_mix.py |
| P03 | P00, P01 | Timestamped master and instrument investigation | test_mix_diagnosis.py, test_song_scout.py |
| P04 | P03 | Zero-write proposals for actual controls | test_console_audition.py, test_verifyloop.py |
| P05 | P02 harness, P04 | One reversible trial with manual Keep | test_console_audition.py, test_console_codex.py |
| P06 | P05 | Multi-window decision and replay | test_song_scout.py, test_console_audition.py |
| P07 | P00, P01 | Timeline, riffs, groove and arrangement review | test_song_scout.py, test_songplan.py |
| P08 | P00, musical scoring | Local reference index and search | test_reference_mix.py |
| P09 | P00 for file checks, P01 for listener | QC report with playable evidence | test_mix_diagnosis.py, test_verifyloop.py |
| P10 | P00 for feedback, P07 and P08 for catalog | Opt-in taste and catalog summaries | test_styles.py, test_drum_workshop.py |
| P11 | P07 | Three validated creative directions | test_drum_workshop.py, test_songplan.py |
| P12 | P02 harness, P11 | Audition, revise and select in isolation | test_songplan.py, test_drum_workshop.py |
| P13 | P01, P03 | Independently reviewed evidence | test_console_codex.py, test_console_sidecar.py |
| P14 | P02 qualification, P06, P09, recovery proof | Bounded automatic mixing | test_console_audition.py, test_song_scout.py, test_verifyloop.py |

Preferred sequence is P00 through P06, then P07 through P13, then P14. P10 is optional for creativity. P08 needs the combined scoring code from `d9b480b` or its successor. Check symbols and tests after a squash merge. If absent, treat musical scoring integration as a separate prerequisite for P08. Avoid importing the entire roadmap branch into an unrelated change.

## How to start each chat

1. Read [AGENTS.md](../AGENTS.md), the latest handoff section, this queue, the shared design and the selected package only. For console work read the relevant portions of [CONSOLE.md](CONSOLE.md) and [console_contract.md](console_contract.md). For Lua payloads use [command_schema.md](../bridge/command_schema.md). Check the active branch, working state, latest commits and relevant tests. Preserve unrelated edits. Never use a handoff as evidence that a live bridge, session or model is available today.
2. Pick the first unfinished dependency or requested independent package. Separate offline implementation, real model validation, live REAPER proof and release status. Missing model access should not block offline implementation. Keep failed or untested capabilities disabled. A previous render, model call or listening approval does not authorize a new one.
3. Write down the user-visible outcome, exact files in scope, forbidden effects and a test that would fail today. Work in small vertical slices. If the package needs several chats, stop at a verified usable checkpoint and name the next failing case. Use a `codex/` branch when creating a branch. Avoid bundling unrelated packages or release changes.
4. Add deterministic regression tests first, then implement and connect the narrowest caller. Reuse the existing command handlers and typed bridge sender. Never bypass the bridge protocol or create an alternate rendering or mutation path. Verify failure behavior as thoroughly as the successful case.
5. Run focused tests, the applicable gates below and a clean diff check. Update user help for commands that actually work. Record exact test counts, skips, live limitations and next action. A code commit, a running adapter, a merged branch and a public release are four different states.

## P00 implementation and regression checklist

P00 is a local Python change with no new panel command, model request, REAPER call, private audio requirement or package dependency.

1. Inspect `console_listening.read/match_samples/stage`, `console_codex.excerpt`, `listening_session.Session` and the existing pair tests. Use generated two-channel signals, e.g. four seconds at 48 kHz with different onsets, a known gain difference and two distinct project origins. Give each test a temporary ROOT.
2. Add a failing round trip in `tests/test_production_evidence.py`. Use the real existing matching and staging code when dependencies are present. The full-rate pair should contain 408,000 frames including the gap. At 32 kHz the presentation should contain 272,000 frames. Its second half starts at 4.5 seconds. A point at 5.25 seconds maps to 0.75 seconds into source two. No timestamp inside the gap maps to either source.
3. Implement `production_evidence.record_pair` taking the private run directory, ordered source descriptors, existing pair result and staged folder. Store relative artifact identifiers under approved roots. Do not include the variant key in staged metadata. Require new IDs and atomic writes. `load_verified` rejects changed content and incompatible schemas. `map_time` uses integer frame boundaries. Return the actual original source ID after permutation.
4. Cover 44.1 kHz, 48 kHz, identical pairs, reordered halves, nonzero reference starts, absent files, hash mismatch, silent controls and a malicious relative path. Keep parser and time tests independent of the optional DSP stack. Assert loading performs no subprocess or bridge work. Test with a copy of the manifest that lacks any private mapping to prove the blind presentation remains usable.
5. Demonstrate offline report and playback-file resolution in a test. Integrate only behind an explicit offline call in P00. Connect production traffic in P01 after privacy and compatibility checks. Leave private audio untracked.

## P04 offline check

Run `python -m tools.mix_plan /mixplan` from the checkout. This fixture uses the
generated P03 session, a simulated EQ and a scripted answer. Expect a proposed
change from 0.0 to -0.5 dB on the synthetic bass at 12 to 14 seconds. The
exercise tests proposal handling only. No audio changes or model calls occur.

Construct `Planner(session, report, mappings)` at diagnosis completion using
trusted in-process data. The planner freezes that session and checks the
cached recordings, media, project revision, routing and measured range.
Supply only locally verified `Gain` mappings with exact plugin and track
identities. The fixture is currently the only mapping source. A future live
adapter must verify actual plugin identities and control semantics, including
band frequency and enabled state, before supplying mappings.

`plan` takes the diagnosis ID, goal, maximum displayed change (up to 1.5 dB)
and a nomination callback. It offers up to eight choices from the shared
audition scan. Each direction uses the smallest distinct verified step.
The callback receives JSON with names and measurements. Keep it local until
external use is authorized. A selection must cite the affected source.
No suitable control or an abstention returns `None`. A bad answer or stale
state raises an error. Starting a new plan retires the previous proposal.

For P05, call `validate_proposal` with the issued ID before preview. Use
the returned immutable setting and recheck it against the manual resolver.
Never accept a serialized proposal as authority. Plans expire after 30 minutes
and disappear on restart. There is no live panel command or Keep token in P04.

## P05 offline check

Run `python -m tools.mix_try /mixtry` in the checkout with the listening
dependencies installed. The runner generates a two-second stereo drum and
bass mix, diagnoses it from cache and uses a scripted P04 nomination. A
simulated sender supplies the master and a variant with bass down 0.5 dB.
The script exercises a tied review followed by a separate manual Keep and
one simulated Undo. Temporary recordings are discarded at exit.

`production_trial.mixtry` consumes one proposal. Its sender allows one
baseline and one preview capture over the same measured passage. The
controller verifies project, track, automation, revision and plugin readback.
It measures the unmatched recordings first. Offline defaults withhold review
and Keep if either sample peak reaches -0.1 dBFS or integrated loudness
changes by more than 1.5 LU. These are conservative trial thresholds.
Sample peaks do not measure true peaks.

The controller calls the listener three times, each with a fresh blind folder, stage-specific question and
cancellation event. It must retrieve the staged pair and return raw JSON.
The controller owns the one-use receipt and validation. Do not prepare a
second receipt in the callback. Only a low-uncertainty preference for the
variant suggests considering it. A valid tie or original preference still
allows the producer to choose. Missing evidence or an invalid state blocks
Keep. A lost Keep response consumes the token. Inspect the knob before
taking further action.

The private audition slot retains the order and replay path. There is no
live `/mixtry` panel command. Before enabling one, verify a real mapping,
obtain render and listening scope, and run the disposable-project gate in
the [production spec](ASTRA-PRODUCTION.md). Preview can replace Redo history.
Keep the original project and its saved state untouched.

## P06 offline section comparison

Run `python -m tools.mix_check /mixcheck` with the P05 dependencies. Three
generated passages start at 12, 24 and 36 seconds. Bass timing and level
vary by passage. The proposed gain cut stays at 0.5 dB. A scripted listener
retrieves all three pairs on each of three turns and finishes with three ties. Expect
six simulated captures, no recommendation to change the mix and no edits.
The script discards the temporary files at exit.

`production_trial.mixcheck` takes one proposal ID and one to three disjoint
windows in the `song_scout.plan` format. Each window uses project seconds
in `start` and `seconds`, with a duration from one through eight seconds.
The controller preserves input order and the producer's time selection.
It verifies the same control and baseline throughout. Each restored pair
uses P05 measurement limits and an independent shuffle. One missing receipt,
incomplete verdict or stale project invalidates the comparison.

Only low-uncertainty preferences for the proposed version count as wins.
Any preference for the original blocks a global recommendation. Two wins
and a tie qualify. A single win or split result identifies the winning
passages for local consideration. No automation is inferred.

The default is advisory. With explicit `offer_keep=True`, a qualifying
global result can expose one audition tied to the final restored revision.
Hear plays every pair in input order. Keep verifies every pair and receipt
again before the single change. Revert discards the whole trial. The
existing `/songcheck` remains advisory. Live `/mixcheck` is disabled.

## P07 timeline checks

Run the timeline and audio tests with the console and song scout suites.
The Lua self-test exercises the timing conversion with a nonlinear fake
clock, fractional PPQ and both loop cases. Reload the matching bridge and
restart the development adapter before a live check. No public release
or live model qualification is implied by the offline tests.

`song_scout.begin` passes scoped item reads to `song_timeline.structure`.
The last map lives in the process-local structure slot. Mapped pitch is
an expected library pitch. No transposition from other plugins or pitch
bends is inferred. Matching bars require at least three distinct attacks,
equal relative quarter-note onsets, lengths, channels and interval sequence
rounded to five decimal places. Drum patterns also require the same pieces.
A bass offset measures the nearest declared drum MIDI onset within 125 ms.
A possible semitone overlap is a mapped pair lasting at least 80 ms.
Neither measurement establishes an audible problem.

`timeline_audio.master` scans consecutive two-second blocks unless passed
explicit bar edges in file seconds including zero and the file end. Supply
true boundaries for pickups, tempo ramps or changing meter. Blocks are
limited to 32 seconds. Fifty-millisecond frames estimate energy, attacks
(over 6 dB rise above a -60 dBFS floor), quiet spans of at least two frames
and dominant pitch classes. For each window, compare eight slices of
spectral and rhythmic features with up to 256 preceding windows. Similar
windows need at least half a second of activity, multiple pitch classes
in the candidate and cosine similarity of at least 0.98. The result is
a listening lead. Only MIDI matching identifies note-sequence repeats.
Energy shifts of 6 dB or density shifts of two attacks per second flag
possible transitions. These thresholds are heuristics.

`timeline_audio.sampled` reuses up to three verified master captures and
checks session state. Review selects a median-level example and contrasts
in level, attack density and time. A single request exposes only staged
audio through the listening tool. The reviewed duration records verified
retrieval, which cannot prove attention. Review text is advisory and the
alternative is requested in the summary. No returned text is executed.

## P08 local reference search

See [console instructions](CONSOLE.md) for explicit scope and local storage.
The SQLite index separates paths from content hashes. It stores compressed
little-endian float32 stereo power envelopes and spectral features, sampled
every 20 and 100 ms respectively. The hop size and source sample rate map
frame indices back to exact sample positions. Indexing uses the existing
two-second scan blocks. One transaction covers all selected files.
Cancellation rolls back the batch. Bump the feature version if the stored
representation changes. Reindex explicitly to refresh stale or moved files.

Search walks the half-second candidate grid and final available start
from the single-file picker. It recomputes the current duration's descriptors
from the stored features. Search time scales with total indexed duration.
A final off-grid spectral window can require a source read. Size and time
checks skip obvious changes. Returned files and the selected pair get
content checks. The best passage per distinct file hash competes for
three slots. Differently encoded masters of the same song can still rank
separately. Role labels are descriptive only.

The overall score uses the existing 45/20/20/15 weights and weak-rhythm
cap. Specialized scores never alter overall eligibility. Pitch and tone
reuse their existing components. Other intent scores average exponential
similarities of relative features. The style proxy cannot identify genre.
No recording, catalog, or ranking is submitted for model review.

Run `python -m tools.reference_benchmark` for six deterministic labeled
four-second queries against six eight-second recordings. Each recording
has a distractor and an exact target at zero or four seconds. Queries vary
gain, brightness and sample rate. The baseline applies the existing picker
three times with its used-window list to the same concatenated material.
Success requires the exact recording and offset. Both methods recovered
6/6 at rank one and 6/6 in the top three locally. These generated controls
do not measure generalization to unrelated real masters.

## P09 release checks

The development console stores local JSON reports with exact zero-based
sample indices and lengths. See [console instructions](CONSOLE.md).
`complete` describes scan coverage only. It never approves a release.
Errors include decode failure, non-finite PCM and no usable signal.
Threshold flags describe measured departures. Review flags need context.
Up to 100 details per detector are retained along with full counts.

The scanner decodes stereo in half-second blocks at native rate using
float64 samples. A one-frame overlap checks the boundary derivative.
Open intervals carry into later blocks. The loudness meter receives
each fresh frame once over a pipe. A missing measurement leaves LUFS
unavailable and an explicit loudness target unresolved. No true peak is
reported. SHA-256 checks bind replay and review to the scanned file.

The optional JSON object after the file path accepts these defaults.

| Setting | Default | Meaning |
| --- | --- | --- |
| peak_dbfs | 0 | Sample ceiling |
| lufs | null | Integrated target, disabled by default |
| tolerance_lu | 1 | Allowed distance from the integrated target |
| clip_samples | 3 | Consecutive samples at either rail per channel |
| jump | 0.8 | Absolute change between adjacent samples |
| silence_dbfs | -80 | Maximum level on both channels during quiet runs |
| silence_seconds | 0.5 | Minimum quiet duration |
| end_dbfs | -35 | Last sample threshold |
| mono_loss_db | 6 | Folded RMS drop relative to stereo RMS |
| level_change_db | 10 | Change between adjacent active RMS windows |
| crest_change_db | 8 | Change in sustained peak relative to RMS |

The dynamics check uses the level reached by roughly one millisecond
of samples in a window. This reduces double counting of isolated clicks.
Only windows of at least 100 ms are eligible for window comparisons.
Clipping runs are possible saturation, even when the sound is intentional.

### Generated detector results

Run `python -m tools.qc_benchmark` locally. The fixtures use 32 kHz stereo.
An alarm on a deliberate rest, sharp attack, breakdown or distortion
counts as a false alarm. The clean control had no flags. The two delivery
target tests use FFmpeg. These small controls do not estimate real-world
accuracy.

| Detector | Hits | Misses | False alarms | Timing tolerance |
| --- | ---: | ---: | ---: | --- |
| Clipping | 1 | 0 | 1 | 1 sample |
| Jump | 3 | 0 | 4 | 1 sample |
| Silence | 2 | 0 | 1 | 1 sample |
| Cut tail | 1 | 0 | 0 | 1 sample |
| Mono loss | 1 | 0 | 0 | 500 ms |
| Level change | 2 | 0 | 2 | 500 ms |
| Dynamic change | 2 | 0 | 0 | 500 ms |
| Non-finite | 1 | 0 | 0 | 1 sample |
| Decode | 1 | 0 | 0 | 1 sample |
| No signal | 1 | 0 | 0 | 1 sample |
| Sample ceiling | 1 | 0 | 0 | File |
| Integrated loudness | 1 | 0 | 0 | File |

Project checks use a stable before and after snapshot. The MIDI check
requires verified project time and item identity. An incomplete take
suppresses drum comparisons for that track. The existing golden rule
runs per channel and pitch, ordered by project quarter notes. Coincident
hits are reported separately as possible layers. Explicit instrument maps
supply playing ranges, switches and velocity splits. Switch events alone
cannot establish the resulting sound. The automation check reports
stored value changes above 0.5 within 5 ms on the same envelope lane.
Separate automation items are never treated as adjacent points. This
heuristic does not establish audible clicks or effective parameter values.
See [project tests](../tests/test_qc_project.py) and
[audio tests](../tests/test_production_qc.py).

## P10 local planning and catalog memory

Run `python -m pytest tests/test_producer_preferences.py -q -rs`. The
recording test uses NumPy and SoundFile. The other tests run with pytest
alone. All profiles and the reference database use temporary test paths.

Use `producer_preferences.plan(producer, target=labels, request=current,
defaults=style_defaults)` at the local planning step. Pass explicit topic
maps for current instructions and applicable style defaults. The console
supplies no implicit defaults. The result contains guidance by topic and
unresolved topic names. Request instructions win, followed by matching
project decisions, personal decisions and defaults. An exception blocks
the decision until at least one field in that exception rules it out.
Conflicts omit the topic. Confidence and frequency never break ties.
A missing or disabled profile yields the baseline. Do not pass profile
data to blind reviews or fresh workshop candidate files.

Feedback and catalog records occupy separate tables in a local SQLite
database. Corrections replace a decision in one transaction. Superseded
records stay inactive even if their replacement is deleted. Catalog
summaries use the last explicitly named P07 snapshot and selected P08
descriptors after version, stamp and digest checks. The name check does
not establish the current tab or revision. Refresh the snapshot first.
Interval counts follow P07 note order within a bar, including chords.
Density counts simultaneous onsets once per track. Each spectral frame
covers about 100 ms. Duplicate audio bytes count once per profile.
Different encodings and user labels can still represent the same song.
No traversal of the reference collection or song history is required.

## P11 local drum directions

Run `python -m pytest tests/test_creative_candidates.py tests/test_drum_workshop.py tests/test_songplan.py -q`.
See [console syntax](CONSOLE.md). This first planner takes a structured
brief. It uses a named P07 snapshot region and keeps the snapshot tempo.
It rejects tempo maps beyond a single base marker at zero. It does not
verify the live tab or the loaded kit. The supported length is 2 to 16 bars.

The planner counts occupied sixteenths across readable tracks, with
six or more per bar treated as busy. If over half fall outside quarter
beats, the continuation anticipates beat three. The region start anchors
the grid. Source notes, stored preferences and sibling scores stay out of
workshop requests. When the style requires history, the wildcard checks
the bounded recent summary for explicit step groupings before selecting
a cycle. The rules are deterministic. No independent models judge the results.

Each private run uses `drum_workshop.prepare`. Continuation occupies
the fresh folder. Each role has an unapproved `sheet.json` checked and
fingerprinted by songplan, plus a DSL score and intent. Workshop evaluation
with `score_only=True` skips humanization, velocity generation, MIDI files
and audition eligibility. A pair sharing at least 85 percent of the union
of its kick and snare positions blocks presentation. This is a structural
heuristic. A completed run has a `directions.json` with full fingerprints,
the cached passage identity and the relative evaluation report path.
Request feedback uses the evaluated score digest. It never promotes
preferences, approves drafts or appends song history.

## P12 drum auditions in a simulated studio

Run `python -m pytest tests/test_creative_audition.py -q -rs`. The audio
controls use NumPy, SciPy, SoundFile and FFmpeg. The fixture makes a
temporary P11 run. It supplies a synthetic saved chain, simulated project
tabs and short stereo test pulses at the verified drum onsets. The
console still stops at planning. There is no live audition command.

### Offline sequence

1. Construct `creative_audition.Comparison` with a completed P11 result,
   simulated host, source tab, saved chain name and routing identity.
   The fixture exercises the real `songplan.draft` sequence with a fake
   sender and renderer. Each simulated write checks its expected snapshot.
   The original project stays open. No tabs are closed or reused.
2. Inspect `request()`. A matching budget, source snapshot and full sheet
   fingerprints are required by `hear(approval, cancel)`. Tests supply this
   approval explicitly. A failed or interrupted draft leaves the journal
   in recovery_required and cannot run again. Inspect the isolated tabs.
3. Each tab must have the requested sound and routing. Compare the complete
   readback against the workshop's humanized events, including tick, duration,
   mapped pitch and velocity. Check the velocity rule across all bars.
   Capture three equal musical spans at 32 kHz with half a second of tail.
   Reject silent or repeated samples. Randomize the initial order and keep
   the wildcard. Match integrated loudness and verify the numbered 24-bit
   WAV files within 0.1 LU after encoding.
4. `review(listener, cancel)` delivers only the numbered files to the
   scripted listener. Dispatch consumes one review even on failure.
   `revise(index, goal)` permits one new hat pattern using build, thin or
   hold. The first and last beats stay fixed. A matching new request
   permits a fourth tab, one capture and one further review. Reuse the
   two unchanged signals in their original positions. Keep the first
   comparison intact.
5. `select(index, reason)` rechecks audio hashes and drum readback.
   The decision records the chosen tab and feedback. It cannot insert
   into the source. The private trial directory holds trial.json, the
   revised sheet when requested and a separate folder per presentation.
   Keep the journal and position key outside any model input.

### Live work still required

`new_project_tab` opens an empty tab and ignores the default template.
The four shipped drum entries specify maps. They supply no saved sound.
`songplan.draft` can continue after a chain load fails or when a sound
is absent. Do not rely on its final status to protect the source.

Before enabling any live command, prove the project identity and
revision inside each bridge mutation and capture, including the first
write after opening a tab. A separate status read leaves a race if
someone switches tabs. Verify a disposable source and a known loaded
drum template, actual routing and tempo, MIDI timing and the captured
transition in context. Get approval for the live budget and candidate
fingerprints. Test failed writes, recovery and cancel with the real
bridge. Prove the winning result by listening and recording producer
feedback. Source insertion requires separate authorization, destination
conflict detection, native Undo and readback. Until then the intended
destination is the isolated draft tab. Pitched parts are outside this
fixture.

## P13 independent production reviews

Run `python -m pytest tests/test_production_panel.py -q -rs`. Receipt,
role and reduction tests use generated PCM with the standard library.
The console and P03 controls also use NumPy, SciPy and SoundFile.
The P03 fixture requires FFmpeg. See [console commands](CONSOLE.md).

The console freezes the current QC excerpts after verifying the master.
The offline P03 adapter verifies the report and replays the master from
each span. It withholds isolated stems and measurements. Each role gets
a unique temporary directory, P01 request tickets and a serial ephemeral
turn with only listen_excerpt. The controller counts attempts before
dispatch, verifies all retrieval receipts and removes temporary copies
even after cancellation. A receipt proves access, not perception.

Each observation uses a role-specific topic, concern or clear, and
a short audible description. P01 validates the source, interval and
response shape. Only the panel opts into empty observations for an
unavailable source. Out-of-scope labels, missing observations and high
uncertainty stay outside agreement. This checks the declared topic and
format. It cannot establish that a free-text observation is correct.

The reducer splits each topic and source at observation boundaries.
Only overlapping time from distinct roles counts as agreement or
disagreement. A lone perspective remains visible. The report prioritizes
disagreement and asks one local follow-up question. No majority vote,
synthesis request or editing action follows. Interrupted runs preserve
completed roles. The private report records hashes, time origins, roles,
attempts, validated observations, failures and the follow-up.

### Generated comparison

The four-second control contains a brief pop at one second and a pause
from two to three seconds. The scripted producer located the pause.
Adding the scripted engineer retained that observation and located the
pop on the same bytes. The single and paired reports each offered one
listening check. These are regression fixtures with supplied answers.
Human ratings of live advice on identical clips are still needed before
increasing the default beyond two roles.

## P14 bounded mix runs with generated audio

Use these commands from the checkout. The first prints a dry plan.
The second runs the same fixture with scripted ties.

```text
python -m tools.mix_run /mixrun
python -m tools.mix_run /mixrun --demo
python -m pytest tests/test_production_run.py -q -rs
```

The demo needs NumPy, SciPy, SoundFile and FFmpeg. It generates its own
master, drums and bass. The offline diagnosis uses cached recordings.
The demonstration uses a temporary directory and discards the recordings
and journal on exit. There is no live console command or external turn.

### What the plan permits

The controller binds one P04 proposal to the generated session and
rescans the same gain control for a second setting. The plan fixes the
goal, session and project identity, revision, target GUIDs, indices,
names, original value, exact allowed values, dB limit, evidence,
passages, expiry, wall time and action limits. A changed plan cannot
start. The initial cap is two settings, three protected passages,
twelve preview captures and six blind turns across two reviews. No diagnostic renders
or follow-up turns are included.

The fixture compares a 0.5 dB cut and boost on one bass EQ band against
the same original. Three two-second passages start at 12, 24 and 36
seconds. P06 handles the matched pairs, shuffling, receipts and section
checks. The controller checks the restored display, normalized value
and baseline recording hashes. It stops if a preview repeats the
original or a previous candidate. A tie, loss, uncertain preference or
unsafe measurement in any protected passage stops the run without
retaining a change. The demo uses six captures and three scripted turns.
Two qualifying settings go back to the producer for a decision. There
is no confidence ranking or additional listening turn.

### Simulated producer decision and recovery

The default plan has no Keep permission. The separate one-candidate
fixture with `manual=True` reserves one producer Keep, one final capture
and one targeted rollback. It requires a fresh explicit decision tied
to the run ID. Declining leaves the original in place. Keep uses the
existing guarded audition path and checks the plugin independently.
The first protected passage is captured again. Exact equality with
the approved preview is useful for this deterministic fixture. It is
not a general audio-quality test. A different recording triggers a
simulated rollback only if the host can still identify the precise
receipt, revision, control and top history entry. A new readback must
confirm the original. No generic Undo is issued.

`Run` requires a shared journal root for the simulated host. Each run
writes a private run.json in its own directory. An exclusive active
file identifies the owner. The controller flushes and replaces the
journal before dispatch and after readback. `reconcile` inspects the
active marker and identity without replaying writes. A timeout or
unfinished mutation blocks the next run. Preserve the journal and
inspect the state. A matching identity does not establish restoration.

The tests inject interruptions before a write, during preview, after
a plugin readback, before acknowledgment and after Keep. A separate
fixture terminates a child process at preview dispatch and checks the
journal from the parent. None proves recovery inside REAPER. Before
considering live retention, qualify P02, verify P05 restoration and P06
comparisons on disposable sessions, test real crash recovery at each
boundary and establish a uniquely identified rollback with post-change
audio checks. The existing manual audition remains the live endpoint.

## Integration checklist

- **Commands**. Register only completed commands in `console_listening.COMMANDS` and route through `handle`. Help without arguments must return before capture or external turns. Explicitly separate a help request from an executable no-argument action. Preserve active audition tokens and reject overlapping operations. P01 must cover the adapter's review, survey and required-folder branches. Do not expose new write tools through `console_codex.READS`.
- **Panel**. Start with slash commands and the existing replay strip. If events or controls change, coordinate `console_codex.emit`, `console_sidecar.py`, `bridge/reaper_daemon_console.lua` and both Python and Lua tests. Verify interrupt acknowledgment, provider differences, expired buttons, narrow layouts and restart behavior. Keep model output out of the command parser.
- **Reusable operations**. Only add CLI or MCP entry points where there is a real non-panel use case. Follow `reaperd.py` diagnose-mix and `reaper_mcp.py` diagnose_mix for shared analysis. Use consistent inputs, scope, dry-run, errors and results. Keep audio dependencies lazy. If distribution changes, inspect packaging scripts, installer, manifest and a clean installed copy. The checkout-only console is a separate deliverable.
- **Bridge**. Prefer current handlers. For any new command specify payload, response, gates, identity and revision checks, failure states and Undo ownership in the schema. Add a fake-REAPER test, test both success and exceptions, and require a disposable live gate. Confirm bridge reload separately from adapter restart.
- **Evidence**. Keep local reports under ignored directories. Never commit audio, absolute user paths, project GUIDs, transcripts, preference stores or blind answer keys. Use generated fixtures for CI. Record model name, prompt revision and audio preparation version for reproducible comparisons.

## Verification gates

The implementing agent runs these checks from the repo root. Adapt focused filenames to the selected package. Read [develop.md](develop.md) and [.github/workflows/test.yml](../.github/workflows/test.yml) for changes.

```text
python -m pytest tests/test_production_evidence.py tests/test_console_listening.py -q -rs
python -m pytest tests skills/drum-apparatus/tests skills/composing-workflow/tests skills/guitar-apparatus/tests skills/keys-apparatus/tests -q -rs
python skills/arrangement-midi/scripts/test_midi_plan.py
python -m py_compile reaperd.py reaper_mcp.py setup/install.py
lua bridge/test_bridge.lua
lua bridge/test_json.lua
lua bridge/test_console.lua
git diff --check
```

Include the changed Python modules in the compile check. Lua 5.4 is required for Lua checks. Standard CI installs pytest alone for the Python tests. The separate P02 audio job installs NumPy, SciPy, SoundFile and FFmpeg. Verify optional audio tests actually ran.

| Gate | Evidence needed |
| --- | --- |
| Offline | Fresh temp roots, fake sender call log with explicit forbidden calls, fake CLI stream, stable JSON round trip, deterministic controls, stale state and cancel coverage |
| Real audio | Audible inspection of actual staged output, hash, channels, rate, gap, timestamps, original levels and matched difference within 0.1 LU on disk and as delivered |
| Astra | Authorized scope, turn counts, successful retrieval per index, valid schema, observations compared against the clip, failures and abstentions reported. A mock pass never qualifies automatic mode. |
| Live REAPER | Authorized disposable project, liveness and stopped transport, bridge and adapter build, scope, pre/post project, routing, cursor, selection, media, parameter and undo evidence. Test wrong tab and stale controls. No originals saved. |
| Release | Applicable regression suite, CI, documented dependencies, clean installation smoke test if shipped, working help and verified version on each requested distribution channel |

If any write is uncertain, stop further writes, inspect current state read-only and record the exact recovery requirement. Never replay an interrupted command to find out what happened. Retain failing evidence privately. On a failed optional feature, disable its entry point and preserve working manual commands.

## End-of-chat record

Add a dated top section to local HANDOFF.md. Record the following in plain language.

- Package ID, completed slice, branch, commit and any remaining uncommitted files.
- User-visible result, supported command or callable and behavior that remains disabled.
- Focused and full tests with counts and reasons for skips. Identify mock, file, actual model and live checks separately.
- Private evidence location, remaining uncertainties, project state, any pending Undo or recovery and any required approvals.
- Next package or slice, first file and specific acceptance case to tackle. Update tracked docs when a proposed behavior becomes real.

## Prompt for a future chat

> Continue the REAPER Daemon Astra roadmap. Read AGENTS.md, the latest HANDOFF.md section, docs/ASTRA-IMPLEMENTATION.md and the relevant section of docs/ASTRA-PRODUCTION.md. Check the current code and implement the next unfinished package whose dependencies are met. Start with P00 if nothing has landed. Run its verification gates, preserve working behavior, update the handoff and report what was actually tested. Continue offline work wherever possible. Ask before any live renders, external model trials or lasting project changes outside my current request.
