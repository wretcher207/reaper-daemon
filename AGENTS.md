# Reaper Daemon

Cross-platform local bridge for controlling a running REAPER instance through MCP or
the zero-dependency `reaperd.py` CLI.

## Styles

Taste lives in a style preset (`styles.py`, `styles/*.json`, guide in
`docs/styles.md`), not in the engines. The active one comes from
`REAPER_DAEMON_STYLE`, else `"style"` in `bridge/bridge_config.json`, else
`neutral`. `python reaperd.py style` shows it; `get_status` reports it. It sets
the MCP server's startup instructions, the track and map names `band`/`cut_band`/
`shred`/`insert_riff` use when a call leaves them out (neutral sets none, so the
call must name them), and whether the composing workflow below is mandatory.

## Hard rule: composing (styles with song_history, e.g. metal)

When the active style has `"song_history": true` (the `metal` style does), any
agent composing or writing song parts through the daemon MUST follow the composing
workflow. No exceptions for one-off scripts or "quick" parts:

1. Read `skills/composing-workflow/SKILL.md` and the relevant sections of
   `docs/composing-workflow.md` before writing MIDI.
2. Before planning, read the song history with `composer.history.recent()` (last ~10
   one-line entries; never open the full `songs/history.jsonl`). Choose a clearly
   different key, tempo, feel and riff concept unless the user asks for similarity.
3. After the song is verified, append exactly one entry with `history.append_song()`.

`history.required()` answers whether the active style makes this mandatory. Under
a style without song history the workflow guide is still the best practice for
sampled instruments, but the history steps are not required.

## Read only what the task needs

- `HANDOFF.md`: current repo state, verified live behavior, and next work. Read the
  current section before material development or release work.
- `README.md`: installation, CLI, MCP, measurement, and agent usage.
- `bridge/command_schema.md`: authoritative command payloads and result shapes. Open
  the relevant command section instead of loading the entire catalog by default.
- `skills/drum-apparatus/`: drum DSL and kit-map behavior when that workflow is used.
- `docs/drum-workshop.md`: use for drums-first inspiration and comparisons of new
  compositions. Keep fresh composition inputs separate from reference patterns,
  preserve a wildcard, and evaluate authored candidates before audition. A request
  for creative inspiration authorizes composing kick/snare ideas; it does not
  require the user to dictate the rhythm. Scoped corrections aren't global bans.
- `skills/guitar-apparatus/`: riff notation and the `shred` / `band` performance
  engine. Read it before writing or editing a riff file. It does not own the
  Argent/Umansky tables — it imports them.
- `skills/composing-workflow/` + `docs/composing-workflow.md`: read before composing
  or writing song parts (guitar/bass/drums/atmosphere) with sampled instruments:
  measure sounding pitch, per-note articulations and note lengths (Argent, Umansky),
  cymbal variation, section-by-section insert + read-back verify. The `composer`
  module there (`artic`, `cymbals`, `measure`, `verify`) is the reusable helper set.
  **The library files in `instruments/maps/` are the single source** for each
  guitar/bass library's keyswitches, palm-mute bands, ranges and pitch offsets;
  `composer/artic.py` and `guitargen` load them, and the 12 ms hold / 3 ms clamp
  live in the style's `guitar` section. Do not add a second copy in code. Values
  marked UNVERIFIED there stay so until measured; do not invent values. A user's
  own library goes through `skills/instrument-setup/`.
- `docs/CONSOLE.md`: the Daemon Console (in-REAPER panel + `console_sidecar.py`):
  architecture, file protocol, money/liveness rules. Read it only when the task
  touches the console; its session rules live in `docs/console_contract.md`.
- Writing drum velocities (by any path, including a one-off script) means
  `skills/drum-apparatus/drumgen/goldenrule.py`. No drum ever hits the same velocity
  twice in a row, per drum in time order, whatever lands in between. `enforce()` to
  apply it, `violations()` to prove it before the write.

Prefer the MCP server when its tools are available. Use `reaperd.py` when MCP is not
connected or when testing the CLI itself. Do not write ad hoc bridge JSON unless the
task is specifically testing the file protocol.

The part-writing path is on both surfaces: `shred`/`band`/`humanize` on the CLI map
to the `insert_riff`/`cut_band`/`humanize_take` MCP tools (`insert_groove` covers
`groove`). One shared write path underneath, so behavior does not differ by surface.

## Action boundary

- If REAPER is closed and the work needs it open (testing or anything else in this project), open it.
- For a request to inspect, explain, diagnose, or review, use read-only discovery and
  report the result. Do not mutate the REAPER project.
- For a request to change the live project, check bridge status, inspect context, make
  the narrow requested change, and verify it without asking for routine local steps.
- Deleting tracks, items, FX, or markers; overwriting media; and rendering require
  clear intent in the current request. Do not broaden a track-scoped request to every
  track.

## Safe mutation loop

1. Check liveness once before the first live command. If the bridge is dead or stale,
   report that REAPER or the startup bridge must be started.
2. Run `get_context` before an ambiguous edit. Use `dry_run: true` when target or effect
   is uncertain.
3. Resolve tracks and FX by stable GUID or verified name. Scan parameters before
   setting them; never guess plugin indices or normalized values.
4. Batch related parameter changes into one undo block with `stop_on_error: true`.
5. Re-read the changed state or use `verify_change`, `tune_param`, or CLI `verify` to
   prove the result.

An `ok: true` response proves command handling, not audio improvement. For an audio
claim, measure the same frozen time range before and after. Repeat the tool's caveat if
the capture was not an isolated track or was based on a saved `.rpp` rather than live
state. Never build a verdict on a silent capture.

CLI verify exit code 2 means the mutation may already have happened but verification
failed. Do not retry blindly. Report it as unverified and explain that one REAPER undo
reverts the attempted change.

## Public content and visuals

Public-facing Reaper Daemon content uses the canonical visual kit at
`C:/media/video/reaper-daemon-animated/working/reaper-daemon-visuals/`. Read its `AGENTS.md`, `extracted/IDENTITY.md`,
and `WHERE-IT-GOES.md` before creating or changing visual content. All visual
edits and new variants originate in that folder. Repository/site assets are
delivery copies; follow the kit's synchronized update process so affected
formats and the current package stay consistent. Do not invent a separate
identity for a README, website, social post, thumbnail, or video.

Current status and release facts belong in `HANDOFF.md`. Tests, CI and repo layout: `docs/develop.md`.
