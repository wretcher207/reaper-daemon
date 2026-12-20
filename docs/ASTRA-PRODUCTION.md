# Astra production roadmap for REAPER Daemon

Design baseline 2026-12-16, local commit `d9b480b` on `codex/reference-musical-fit`. Proposed work only. This document defines the intended behavior. [Implementation playbook](ASTRA-IMPLEMENTATION.md) defines how to pick up, verify and hand off a package. Check the active checkout and HANDOFF.md before relying on any baseline detail.

## The first useful result

David asks why the bass disappears during a riff. The daemon identifies a particular passage, lets him compare the master with the bass and guitar recordings, and suggests one test on a control that actually exists. With his permission it tries the change, restores the project, and asks Astra which recording better meets the goal. David can hear the pair before deciding. A tie, missing evidence or a worse result is a useful outcome. A saved song is never a side effect.

Deliver that path through P00 to P06 before enabling unattended decisions. Later packages add arrangement analysis, reference search, release checks, personal preferences, composition and independent reviews. Each can ship without the others where the [dependency table](ASTRA-IMPLEMENTATION.md#package-queue) allows.

## What the code already does

| Owner | Reuse | Gap that drives the design |
| --- | --- | --- |
| [console_sidecar.py](../console_sidecar.py), [console_codex.py](../console_codex.py) | Sidecar launches the adapter. `command` creates ephemeral read-only turns. `turn` routes special requests, holds four exchanges and handles survey and blind follow-ups. | Some commands buffer replies until all recordings were served. Ordinary staged requests can stream earlier. A text choice is unsuitable as a write instruction. Codex has no reliable dollar total here. |
| [console_listening.py](../console_listening.py), [listening_session.py](../listening_session.py) | `window`, `capture`, `read`, `match_samples`, `stage` and `Session.sync/get/render`. Selection up to eight seconds, verified isolation or master, file hashes, 16 cached entries, routing and media checks. | Cache is process-local. A project revision can advance during a restored render. Media stamps use path, size and time. External sampler changes can require refresh. |
| [mix_diagnosis.py](../mix_diagnosis.py) | `targets`, `diagnose`, `analyze`, `overlap`, `stage_review`. Master plus up to three distinct tracks. CLI `diagnose-mix` and MCP `diagnose_mix`. | Already supports isolated instruments. Needs reliable time-local evidence linking a sound in the mix to a particular part. Shared frequency energy alone cannot establish masking. |
| [song_scout.py](../song_scout.py) | `begin/plan/at`, `follow`, `compare_without`, `check`, `flag`. Three windows, optional deeper diagnosis, temporary mute, independent shuffled pairs. | At most 24 seconds sampled. Equal item lengths are weak repeat evidence. `check` stores a summary without a Keep token. |
| [console_audition.py](../console_audition.py), [bridge/reaper_agent_bridge.lua](../bridge/reaper_agent_bridge.lua) | `resolve` scans displayed dB values. `audition_change` captures A and B and randomizes order. Lua checks identity, journals preview in nonpersistent ExtState, undoes its unique top entry and verifies. `keep_audition` is separate. | Existing single-setting preview can affect Redo and dirty state. No atomic series of edits or durable crash rollback. Revert discards an already restored preview. |
| [verifyloop.py](../verifyloop.py), [mix_recipes.py](../mix_recipes.py) | `measure`, `compute_deltas`, diagnostics and recipe comparison. | `verify` and `tune_param` can write. Do not use them as blind preview or treat a recipe as a recovery snapshot. |
| [reference_mix.py](../reference_mix.py) | `scan`, `choose`, `compare` and, on this branch, `spectrum`, `musical_profile`, `similarity`. | One reference at a time. New weights are listening heuristics. Main at `5174406` only had rhythm scoring. |
| [songplan.py](../songplan.py), [drum_workshop.py](../drum_workshop.py), [styles.py](../styles.py) | Sheet checks, fingerprints and human approval, new-tab drafting, fresh briefs, structural evaluation and explicit feedback. | No general listen, critique and revise cycle. Keep instrument mappings, engine behavior and taste under their existing owners. |

## Shared design

Use small Python modules at the repository root following the existing import layout. Introduce each with its first caller. Keep optional DSP imports on the audio path. Standard-library inspection, core daemon startup and the Claude provider must still work without the audio stack. Keep one implementation behind all exposed commands. Model-specific orchestration belongs in the Codex adapter. The panel, CLI and MCP must never each implement a separate scoring or mutation loop.

### Who can do what

1. The user selects a scope and a budget. A local planner returns a dry plan with track identities, windows, maximum renders, seconds of audio, external turns, proposed previews, permitted commits and destinations. A read-only inspection may use existing evidence. A request to inspect alone never starts a render. Rendering, model submission and retaining edits are distinct actions.
2. The local controller owns the budget and every transition. It calls existing functions with injected `send`, cancellation and session objects. Pass a bounded structured request to the model. Never evaluate returned commands, paths, track names or numerical writes as instructions. Resolve an opaque candidate ID against the current plan only.
3. The listening adapter receives just the allowed evidence. Blind turns use `command(..., blind=True)`, empty history and only `listen_excerpt`. Never expose the order key, expected answer, filename, processing metadata, previous listener choice or intervention. Use a neutral goal such as "Which passage has clearer bass attacks without losing kick definition?".
4. The local reducer validates evidence, combines measurements with observations, and explains disagreement. Only a separate explicit producer action can commit unless a later bounded run was explicitly authorized for that scope. No mode grants the model direct bridge writes.
5. Report the main finding, location and next choice in the panel's three-sentence format. Keep a detailed local report and a replay handle. Distinguish measured, heard, inferred, user-confirmed and unknown. No automatic save, marker, bounce, upload, library scan or deletion.

### Versioned records

Use JSON with `schema_version: 1`, finite numbers, UTC timestamps and unique opaque IDs. Define typed Python records and strict parsers in P00. The following fields are required where applicable. Store generated IDs independently of user labels. Times are project seconds unless explicitly clip-relative. Ranges are half-open. A missing measurement is null with a reason, never zero.

| Record | Minimum contents |
| --- | --- |
| Run | run_id, mode, goal, scope, approved action limits, counters, state, parent_run_id, created_at, code/model/prompt/feature versions, terminal reason |
| Source | source_id, kind (live, archived, external, synthetic), identity digest, project/session and revision when live, routing and media stamps, capture scope, track GUID, isolation evidence, start, frames, sample rate, channels, SHA-256, warnings |
| Presentation | unique turn_id, ordered mapping of one to four source_index values (0 through 3) to clip IDs, expected indices, staged hash, separator frames, delivered loudness, retrieval receipts. Private mapping of position to variant stays outside model input. |
| Observation | turn_id, role, source_index, relative start/end, category, quoted short observation, uncertainty, choice if applicable, evidence references |
| Proposal | proposal_id, run_id, evidence IDs, goal, guardrails, immutable target snapshot, current and proposed displayed and normalized values, expected revision, expiry, predicted benefit and failure condition |
| Decision | proposal_id, baseline and variant hashes, signed measured deltas with units, validated votes, vetoes, decision and reason, producer response, final readback and undo evidence when changed |

Example of a **proposed** blind response for one pair. The controller attaches run IDs and translates order after validation.

```json
{"schema_version":1,"results":[{"source_index":0,"choice":"tie","observations":[{"position":"first","start_s":1.2,"end_s":2.1,"detail":"Kick attacks are distinct."},{"position":"second","start_s":1.2,"end_s":2.1,"detail":"Bass sustain is louder but the attacks are similar."}],"uncertainty":"low"}]}
```

Require exactly one result per expected index. Allow first, second, tie or unavailable. Reject extra keys, duplicate keys or indices, invalid positions, out-of-bounds times, invalid numeric types, unsourced claims of success and oversize responses. An unavailable result can have empty observations and blocks a preference. Clip time restarts at zero for the second half. Map each half to its own origin, especially with external references. Require evidence from both halves for a preference. A served file proves retrieval only.

### Storage and failure behavior

- Store proposed per-run metadata under ignored `console/production/runs/<id>/`. Write to a sibling temporary file, flush and atomically replace. Use unique new staging directories directly under `console/listening/` as required by the adapter. Never reuse a served marker across turns. Keep the persistent reference index and preference records separate from temporary previews. Exclude private data, names, absolute paths and audio from tracked fixtures and routine logs. Document local transcripts and what audio leaves the machine.
- One live job per adapter. Separate busy state from cancellation. The current `main` uses the cancellation event to admit a new prompt, so cancellation alone cannot mean the previous render finished. Wait for the worker's finalizer. Recheck before every expensive action. Count dispatched attempts even on failure. A synchronous Lua render may finish after cancellation. Drain its result, verify restoration and suppress later work.
- Use the latest confirmed session stamp after each authorized restored capture. Reject unexpected project, media, selection, routing, automation, plug-in or baseline drift. Recheck file hashes at consumption. Discard temporary preview cache entries even on failure. Refuse silent evidence for listening judgments. QC may report measured silence.
- States follow planned, approved, capturing, reviewing, proposed, previewing, restored, comparing, awaiting_decision, committing, verified. Skip irrelevant states for read-only jobs. Terminal alternatives are no_change, cancelled, stale, failed and recovery_required. Persist intent before dispatch and outcome after readback. After interruption, never resume a write automatically. A pending write or uncertain rollback requires fresh inspection. Preserve recovery evidence and block further changes until resolved. Never use generic Undo as a recovery guess.
- Keep test fixtures local and deterministic. Live integration, model evaluation and musical acceptance have separate gates. All limits, thresholds and command names below are proposals until tested.

## Work packages

### P00. Evidence and replay

**Implemented offline.** [production_evidence.py](../production_evidence.py) accepts
two ordered clip dictionaries, the result of `match_samples` and the fresh
folder returned by `stage(..., blind=True)`. WAV files must already be under the
listening root. For external excerpts, supply the exact stereo WAV used for
matching at the comparison rate, preserving the original time offset.

```python
from pathlib import Path
from production_evidence import record_pair, load_verified, map_time

receipt = record_pair(Path("console/production/runs"), ordered_clips, pair, staged)
replay = load_verified(receipt)
full_rate_path, listener_path = replay.full, replay.staged
location = map_time(replay, 5.25)
```

Keep the returned manifest path and SHA-256 together in the private controller.
Reload with the original receipt before use. Recomputing the trusted digest
from a changed manifest defeats the check. Replay depends on the original
artifacts remaining in place. It never regenerates a missing recording.
`replay.blind()` gives only the preview hash. No receipt, manifest or order
mapping goes to the listener. Registration measures both pairs with FFmpeg.
Loading and mapping require only Python. The first version accepts one blind
pair per run with equal one-to-eight-second halves and an exact half-second
gap. Live callers must supply revision, media and routing stamps and verified
isolation for stems before integrating this path. Current console commands
continue to stage audio independently.

Add `production_evidence.py` and `tests/test_production_evidence.py`. Start with a matched pair generated by the existing code from synthetic audio. Convert the existing clip dictionary, pair tuple and staged metadata into the three input records without modifying their callers' formats. Verify PCM shape, actual length, digest, loudness and exact 0.5 second gap. Blind staging intentionally drops metadata, so preserve the private source descriptors before staging and remeasure the delivered file. Keep full-rate and presented hashes distinct.

Expose `record_pair`, `load_verified` and `map_time` with explicit directories. Replay from original verified files without REAPER, FFmpeg re-encoding or model use. Test corruption, absent media, changed gaps, short unequal halves, mono, non-finite data, a second origin and version mismatch. Existing slash commands are unchanged. Done when a report can explain exactly which audio was available at each timestamp without any private path in the presentation.

### P01. Reliable listener turns

**Implemented in the development adapter, tested offline.** The
[review module](../production_review.py) checks one-use receipts, audio
hashes and per-source observations. `console_codex.exchange` runs one CLI
process. `review_staged` buffers the response. `review_archived(receipt,
cancel, exe=..., python=...)` verifies the P00 receipt and stages a new
blind copy per trial. This last call sends audio to an external model when
used outside tests. No new panel command starts it.

The adapter expects one final JSON message. Every result carries a
zero-based source index, low/medium/high uncertainty and one to three
observations. Nonblind results share a top-level summary. A survey that
needs a follow-up adds an integer `pick`. Only the local controller resolves
the index against its original window list. Blind results carry a choice
instead of a summary. An unavailable source stops the review. The proposal
parser accepts only supplied candidate and evidence IDs. Its first production
caller belongs to P04.

Blind gain auditions and song checks use
[three independent turns](CONSOLE.md#three-stage-blind-listening).
`production_comparison.run` measures the signed 16-bit stereo PCM in the
verified WAV, excluding the gap. It sums FFT bin power across channels
before taking band ratios. Dynamics uses the 90th and 10th percentiles of
power in complete 50 ms blocks. Undefined ratios are null. Direction
compares the two readings rounded to four decimal places in dB. The
comparison establishes a numerical difference. Audibility can vary.

Detection uses the single-question v1 schema. Evaluation and preference
use separate v3 schemas. Each call gets a fresh blind folder, one-use
tickets and the same PCM in the same order. Only validated results enter
the next prompt. The evaluation sees measurements and detection. The
preference also sees the evaluation and the priority. The controller
retains per-stage observations and uncertainty for each trial window.
It rejects a claimed difference on identical PCM and a winner after a
detection tie. A preference tie can mean equal merit even when detection
tied on the specific cue. A claim of no difference requires a detection
tie. Independent review schemas limit observation details and preference
reasons to 300 characters and evaluations to 400. Local validation rejects
longer replies without truncation. Keep stays manual. Version 2 records remain historical.
Archived single-question benchmarks retain their version checks.

Run [adapter tests](../tests/test_console_codex.py) for process failure,
cancellation and routing. The [archived-pair test](../tests/test_production_evidence.py)
uses a real local MCP subprocess and simulated model output. Check actual
CLI message framing, valid response frequency and musical reliability
separately in P02. Validation cannot establish that a musical claim is true.

In `console_codex.py`, separate one subprocess exchange from `turn` routing. Preserve existing progress, interruption, completion and history behavior. Add `production_review.py` for schema validation and receipt checking. Stage fresh folders per attempt. Capture the final complete answer, buffer it until all checks pass, and keep malformed answers out of history and the panel. Use separate schemas for observations, blind choices and proposals. Enforce one active worker. New structured paths use no automatic paid retry.

First integrate a read-only archived pair. Then cover existing staged paths including `/diagnose`, `/scout` follow-ups, `/songcheck` and `/audition`. Preserve plain chat and existing manual controls. Test fake CLI events for incomplete turn, missing index, stale served file, extra output, reversed order, text resembling commands, process failure, cancel then immediate resubmit and successful next turn. Assert blind argv and MCP tools contain no project reads. Done when missing audio cannot produce advice or a Keep offer.

### P02. Blind evaluation before autonomous decisions

**Offline harness implemented.** See the [benchmark guide](ASTRA-BENCHMARK.md)
for the commands, controls and interpretation of scores. Real listener
qualification requires separately authorized trials and independent ratings.

Build `tools/evaluate_listening.py` around [tools/listening_test.py](../tools/listening_test.py), P00 and P01. Default to offline fixture preparation and fake responses. Separate prepare, review and score operations. An explicitly authorized live model run must show its turn count and file scope first. Randomize order privately, balance A/B, save the seed and presentation hashes outside prompts. Fresh process and fresh staging for every repeat. Count failed trials.

- Controls include identical A/A, gain-only after matching, subtle and obvious band changes, transient removal, stereo narrowing, clipping, silence and reordered passages. Detection questions have known answers. Preference questions have no assumed winner. Abstention is valid.
- Score changed-attribute detection, A/A false preferences, agreement after swapping order, first-position bias, missing/invalid results, timestamp error and agreement with separately collected human judgments. Report numerators, denominators, ties and uncertainty by song and condition. Split development and holdout by song. Repeats on one riff are correlated.
- Proposed minimum before P14 can retain anything automatically for a specific edit family: 20 independent null pairs with at most one false preference, 20 audible positive controls with at least 18 correct, 20 reversed comparisons with at least 17 consistent outcomes and 20 decisive human comparisons with at least 16 agreements across at least five held-out songs. Require zero accepted missing-audio or restoration failures. Track coverage and report ties separately to prevent passing by abstention. These initial engineering gates require David's review and are not claims about Astra. Requalify on material model, prompt or audio path changes.
- Keep optional private regression cases separate. At the baseline, archived Where You Belong starts 0, 21.463, 48.792 against Cat's Claw at 41.5, 52.5, 24 scored 42, 56, 34. Only pair two qualified. Reordered gain copies matched 9, 17, 1 seconds at 100. Recheck the file hashes and feature version before comparing. Never tune to these songs alone.

### P03. Instrument-level investigation

**Offline implementation.** [The fixture runner](../tools/focus_mix.py) accepts
`/focusmix` as a local test operation only. The REAPER panel has no new command.
Use a fresh output directory. Dependencies are the same as the P02 controls.

```text
python -m tools.focus_mix /focusmix console/production/focus/example
```

The fixture supplies an independent master, a drum bus and bass. The drum bus
cannot establish the sound of an isolated kick. The simulated project runs
from 12 to 14 seconds. Its three bass attacks coincide with, follow by 35 ms
and precede by 20 ms the corresponding drum attacks. The runner needs no
credentials, bridge, project media or model. It never renders on a cache miss.

[investigate](../production_focus.py) accepts a synthetic session and snapshot
sender. It examines up to three non-overlapping 400 ms spans. It ranks rises in
5 ms stereo RMS blocks during master activity and falls back to sustained energy.
The offset compares the strongest rise in each source above 15% of that source's
peak block RMS. A positive offset means the second track was later. Two rises
in a busy passage may come from different events. Band power uses 100 ms
Hann windows at 50 ms intervals. Shared frames require both sources above a
threshold 30 dB below their respective peak block RMS with a floor of -100 dBFS.
These are exploratory thresholds. Shared energy alone cannot establish masking.

Keep the returned report digest separately. `replay(path, digest, index)` verifies
the report and numbered WAV files and returns the exact samples for a zero-based
span, master first. The optional simulated listener must retrieve every staged
clip and pass P01 validation. Observations appear alongside every overlapping
span, including contradictory claims. Unmatched observations remain separate.
No automated agreement score, live listening or editing is enabled.

Extend `mix_diagnosis.py` through an optional `production_focus.py` analysis called by proposed `/focusmix`. The first pass uses one frozen window, master plus one to three explicitly selected sources, at most four captures and one listener turn. Reuse `targets` and `diagnose`. Show role and capture scope, route and bus caveats. A drum bus cannot establish a solo kick. A master-only result must say which attribution is unresolved.

Compute local onset strength, band envelopes, shared active frames and attack offsets. Select up to three short spans with enough energy, record the measuring resolution, and compare observations against those same spans. Do not sum processed stems to reconstruct the master. Offer a separately requested `/without` comparison for a suspect track only after warning about bus response. Test synchronized and offset transients, overlapping but alternating sources, phase cancellation, solo/mute rejection, duplicate names, stale routing and cache reuse. Done when a finding can be replayed with its exact master and source times and a contradictory observation remains visible.

### P04. One actionable proposal

Add `production_mix.py` with `plan` and `validate_proposal`. Proposed `/mixplan` reads a completed diagnosis ID and user goal. It consumes no new renders. Use `get_track_routing`, `get_fx_parameters` and `get_fx_param_automation` locally. Derive a small list of permitted gain candidates from existing, uniquely identified controls. Reuse or extract the resolver in `console_audition.py` so manual and planned changes agree. A control displaying dB may be a threshold. Initially allow only explicitly mapped EQ gain or output gain controls, verified units, unambiguous display labels and a user-bounded step, initially up to 1.5 dB. Never guess a normalized value.

Astra may nominate one supplied ID or abstain with evidence. Local code binds track, FX and parameter identity, formatted and normalized values, test window, exact baseline, expiry, intended improvement and a competing concern. Reject automated, bypassed, muted, renamed, missing or ambiguous targets. Test fake parameter scans, invalid candidates, stale state and a project with no suitable control. Done when the proposal is useful even if the user stops there and the sender log contains no writes or renders.

### P05. One reversible mixing cycle

Proposed `/mixtry <proposal_id>` explicitly requests a preview. Recheck P04, call `console_audition.audition_change` with an anchored session and expected target. Allow at most two uncached captures and three blind turns. Verify restoration before exposing either verdict or controls. Measure the same original window before matching for level and peak guardrails. Use matched audio for preference. Preserve a private baseline-to-variant mapping and report original, proposed and current readings separately.

Use `slots['audition']`, existing token, Hear, Keep and Revert. Respect expiry, verify project and readback, and allow one named native Undo. Default recommendation is leave unchanged for tie, disagreement, missing evidence or guardrail failure. Distinguish a producer's manual choice from the model's. Block Keep on invalid state. Test preview failure, delayed history, stale token, rounding, automated knob, cancellation at each step, failed restoration and lost Keep response. Live gate in a disposable project with a real plugin: baseline, preview, restored readback, Keep, one native Undo, baseline again. Inspect saved plugin state only on an explicitly approved disposable copy. Never save the source.

### P06. Check a change across sections

Extend `song_scout.check` by extracting reusable per-window trial creation. Proposed `/mixcheck` accepts one proposal and up to three disjoint windows. At most six captures and three blind turns covering up to three separately shuffled pairs. Keep the proposed setting and initial baseline identical. Refresh only confirmed post-restore stamps. Collect each result before revealing any order. Reject a stale or incomplete set.

Recommend a global change only with at least two decisive wins, no losses, no failed technical guardrail and all requested evidence retrieved. Otherwise point to a local passage or leave unchanged. Never infer an automation curve from a split result. Keep `/songcheck` advisory. For an explicit Keep route revalidate against the final session and create one current audition token with all replay handles. Test all order combinations, ties, fewer than two windows, drift after the first capture and cancellation after the last. Done when six temporary captures can produce at most one lasting edit.

### P07. Musical timeline

Add `song_timeline.py` called from `song_scout.begin` through proposed `/structure`. First deliver a zero-render map from `get_items`, regions, markers, `get_tempo_markers` and scoped `get_midi_notes`. Preserve track and item identity. Check `truncated`, muted notes, take offset, looping, keyswitches, mapped sounding pitch and tempo changes. PPQ is take-local. If exact project time cannot be derived, add a tested read-only conversion in the Lua bridge and schema or report the unsupported mapping. Never extrapolate a fixed BPM over tempo ramps.

Then add local full-file analysis for a user-selected master and a separately bounded sampled mode for live projects. Compute energy, onset density, rests, pitch-class movement, interval and duration patterns and self-similarity across bars. Verify repeated riffs with note sequences or sustained audio evidence. Compare bass and drum onsets only with credible source attribution. Report section boundaries, recurring motifs, possible clashes, groove offsets and uncertain regions. Keep MIDI pitch facts separate from possible tension, boredom or emotional interpretation. Test identical item lengths with different notes, transposition, half-time, 7/8, tempo changes, empty gaps, pickup bars and audio-only inputs.

Proposed `/arrangement` presents up to three representative or contrasting excerpts for one critique with timestamps and a concrete alternative. Show seconds analyzed, seconds actually heard, skipped ranges and whether any full file was scanned. A live sample cannot establish that a whole song has no issues.

### P08. Searchable references

Add `reference_library.py` using standard-library SQLite in ignored local storage. Index only user-selected files or roots. Record source hash, size, mtime, duration, feature version, offsets, optional human role labels and compact descriptors. Reuse `reference_mix.scan` in bounded chunks. For files over its limit implement overlap-aware chunking or report unsupported. Build into a transaction, cancel cleanly, reindex changed audio and flag missing sources. Keep source masters in place. Never submit an entire catalog to Astra.

Proposed `/refsearch` ranks by intent. Preserve current overall weights and rhythm eligibility. Add independent rankings for low-end balance, transient punch, tonal balance, melodic contour and arrangement density. Show which attributes were compared, penalties and missing evidence. Use energy-normalized features for retrieval and original levels for mix statistics. Where a query needs isolated guitar or bass, require verified stems or label the result a master-level approximation. Return diverse top matches with exact offsets, then use `reference_mix.compare` for final matched playback of chosen results. A high tone match cannot override weak overall eligibility for general mix advice.

Test duplicate files, moved paths, gain, resampling, unrelated styles, one-song dominance, stale indexes and poor matches. Measure top-three recovery on labeled examples against the current single-file search. Do not claim genre recognition from the current proxy.

### P09. Release quality checks

Add `production_qc.py` and proposed `/qc`. First support an existing stereo file with no model turns. Stream full-resolution PCM using overlapping blocks and deduplicate boundary detections. Record sample position, duration, peak, threshold, severity and reason. Separate decode failure, non-finite samples, clipping runs, sudden discontinuities, silence, cut tails, mono loss, loudness and dynamic changes. Label sample peaks accurately. Only report true peak when a validated true-peak measurement is available. Make delivery targets explicit and configurable.

Next add scoped live MIDI and automation checks. Use mapped articulations and ranges, `goldenrule.violations`, verified timing, and known envelope data. Distinguish intentional rests, breakdowns, distortion, layered hits and repeated patterns from confirmed errors. Offer up to three suspect clips for one explicitly requested listening pass. Keep marker creation separate from review. Test seeded defects at block boundaries, intentional silence, hard transients, anti-phase audio, truncated MIDI, velocity repeats and a clean fixture. Report per-detector hits, misses and false alarms with timing tolerance. Never declare a release clean from three samples.

### P10. Personal taste and catalog memory

Add `producer_preferences.py` with opt-in local profiles. Store explicit feedback separately from descriptive catalog statistics. Scope by producer, project, style, instrument, task and context. Fields include decision ID, alternatives, user statement, source, date, confidence, exception, superseded_by and consent scope. A Keep, Undo or repeated catalog feature alone is insufficient to infer a permanent preference. Preserve explicit exceptions. Current request wins over project preference, then applicable personal preference, then style default. Never rewrite a style preset implicitly.

Proposed `/taste` supports inspection, scoped feedback, correction, export, disable and explicit removal of owned records. Use P07 and P08 summaries for recurring tunings where known, intervals, riff density, form and tonal distributions. Show sample counts and examples. Keep "common in my songs" separate from "I want this again". Feed only approved, relevant preferences into planning. Keep blind judging free of preference history. Respect `composer.history.recent()` and its bounded access. Never mine the full song history file.

Test neutral style without a profile, scoped rejection, conflicting observations, withdrawal, export, local isolation between projects and a disabled profile producing baseline output. A Wretcher profile must never become the default for another musician.

### P11. Three creative directions

Add `creative_candidates.py`. Proposed `/directions` takes an explicitly chosen passage, brief, allowed instruments, length and constraints. First output three local plans covering continuation, contrast and wildcard. Preserve shared tempo, entry and exit constraints. Give each a musical rationale and an independently testable hook. Keep fresh drum inputs separate from reference patterns. Use `drum_workshop.prepare/evaluate/feedback` and `songplan.check/fingerprint`. Compare internal candidates for structural duplication before presenting. Label unsupported meter or instrument combinations early.

For any composition work follow [AGENTS.md](../AGENTS.md), [composing workflow](composing-workflow.md), the relevant apparatus skills and [drum workshop](drum-workshop.md). Read the required recent history before planning. Use the existing instrument maps, measured sounding pitches and articulations. Apply the drum velocity rule per drum across section boundaries and verify it. Do not author MIDI in a read-only planning turn. Keep one history entry per verified song where required. Do not count rejected alternatives as finished songs.

### P12. Hear, revise and select

Extend P11 with an explicit audition stage. Confirm template, approved candidate fingerprints, target tab and allowed render budget. `songplan.draft` writes an approved sheet into a new project tab. Inspect its actual assumptions about loaded instruments before use. Start with a supported drum-only fixture. Add guitar, bass and keys separately. If a draft cannot be isolated from the source, stop before writing. No copying an entire project over the original, automatic tab closure or destructive replacement.

Read back section MIDI, validate note ranges, articulations, lengths and velocities, then render equal musical spans with identical routing and tails. Present three level-matched alternatives in randomized order. Keep a wildcard even if the critic dislikes it. Permit one requested revision of one candidate with a new fingerprint and approval. Recheck transition continuity and preserve originals. Limit the initial plan to three candidate captures and one listening turn, with one separately budgeted revision capture and review. A request to hear candidates grants no insertion into the source. Require a separate selected-candidate write with verified destination, conflict check, native undo and readback. If the existing write path cannot guarantee that, deliver the candidate in its own tab.

Test stale approvals, identical candidates, wrong active tab, missing libraries, failed readback, partial writes, silent previews, unsupported meter and preserving the original project. Verify the winning result by listening in context and recording explicit feedback.

### P13. Independent production reviews

Add `production_panel.py` on P01. Proposed `/panel` takes an evidence set and selected roles. Start with two voices. Offer up to six only when explicitly requested and budgeted. Run separate ephemeral, history-free turns serially against independently staged copies of the same recordings. Keep other answers hidden. Producer addresses pacing, engineer performance and recording defects, mixer balance, mastering reviewer translation and delivery, musician motif and groove, listener attention and recall. Withhold technical expectations from the listener. Provide each role only its relevant evidence.

Reduce locally by time span and issue. Separate agreement, disagreement, unsupported claims and one discriminating follow-up. Multiple roles share one model and are correlated. Never let a majority authorize a change. Show partial coverage when a role fails. No extra synthesis turn by default. Test contradictory reviews, unavailable evidence, a role exceeding scope, receipt reuse and a cancelled third turn. Compare actionability against a single review on the same clips before enabling larger panels by default.

### P14. Bounded autonomous mixing

Implement last in `production_run.py`. Start in recommendation-only mode. Proposed `/mixrun` freezes a goal, allowed track and FX GUIDs, parameter names and verified indices, ranges, windows, maximum cumulative changes, render budget, wall time and model turns. Present a dry plan first. Initial suggested cap is two candidate settings on one verified control, three windows, twelve preview-related renders, six blind turns and one final Keep. Account separately for any requested diagnostic work, later rechecks and external turns. Reject plans that cannot afford their worst case. Stop on no improvement, a tie, a loss in any protected window, diminishing returns, cancellation, expired state or exceeded budget. Never retry a timed-out mutation.

1. Compare each candidate with the same baseline using P06. Verify restoration between candidates. If multiple qualify, use a separately budgeted direct blind comparison or ask the producer. Never rank settings solely by a model's confidence.
2. Default to producer Keep. For an explicitly authorized automatic Keep, require qualified P02 results, approved scope, fresh P06 evidence, an independent post-Keep readback and a budgeted final verification capture. A final regression triggers only a tested, uniquely identified rollback. Block automatic mode if rollback cannot be guaranteed. Preserve the original take and a bounded change log.
3. Before enabling automatic retention, implement a durable intent journal independent of Lua ExtState, startup reconciliation and project identity checks. Prove recovery on disposable copies after termination before write, during preview, after plugin readback, before acknowledgment and after Keep. Unknown state blocks further edits. Never promise crash recovery until tested.
4. Expand to several tracks only in a later independently gated revision. Rebaseline after each confirmed change, recheck earlier protected passages, bound cumulative gain and establish transactional Undo for the exact set. Do not hold a REAPER undo block open across model calls. No automatic plugin insertion, deletion, bypass, routing, fader, automation or mastering-chain changes in the initial implementation.

Acceptance requires a mock run that considers candidates and makes zero edits, a verified single retained improvement, a forced regression with safe rollback, stale session refusal, interrupted recovery and a complete audit trail. If reliable recovery is unavailable, manual Keep remains the shipped endpoint.
