# The CLI

`reaperd.py` is the one entry point for everything an agent does. No shell
helpers, no `jq` or `grep` pipelines. It behaves the same on macOS, Windows,
and Linux.

## Commands

| Command | What it does |
| --- | --- |
| `status` | liveness check. Run it first. |
| `diagnose-mix [--track NAME_OR_GUID ...] [--seconds 8]` | Measure the master and up to three tracks over a stopped time selection. Repeat `--track` once per stem, omit it for selected tracks or use `--master-only`. Prints local JSON, with no model call. Requires NumPy and SoundFile. |
| `recipe capture\|diff\|rebuild <file> [--dry-run]` | save, compare or rebuild a [mix recipe](mix-recipes.md) |
| `send <cmd.json> --wait` | send a command file and print the reply |
| `cmd <type> '<payload-json>'` | send a command by type and payload |
| `fxload "<plugin query>" <track\|master>` | load a plugin by fuzzy name |
| `save-chain <track\|master> [--name NAME] [--overwrite]` | live FX chain to `.RfxChain` |
| `snapshot-chains [--prefix P] [--overwrite] [--dry-run]` | save every track's chain |
| `setparam <track> "<fx>" "<param>" "<display value>"` | set any parameter by display value |
| `eq <track> "<fx>" <band> <freqHz> <gaindB> [Q]` | set one EQ band |
| `measure <track> [--seconds N] [--start S] [--json]` | capture and measure one track |
| `verify <track> [--seconds N] [--json] -- <type> '<payload>'` | mutate with pre/post proof |
| `profile <project.rpp> <track> [--start-bar N] [--bars N] [--max-seconds S]` | analyze a stem for drum planning |
| `groove <beat.dsl> --track Drums [--position SEC] [--map NAME]` | render a drum DSL to a track |
| `jam` | drum DSL from stdin to the selected track |
| `humanize --track Drums [--amount 0-100] [--follow-lead] [--dry-run]` | humanize an existing drum take |
| `transcribe start\|status\|insert\|configure` | [transcribe an audio item into drum MIDI](transcription.md) using an optional local runtime |
| `shred --track T [--part guitar\|bass] [--bars-file riff.txt] [--map M] [--seed N]` | render a guitar or bass riff |
| `band [--guitar-l T --guitar-r T --bass T --drums T --map M]` | two guitars, bass, and drums in one command |
| `style [<name>]` | show the active [style](styles.md) and the ones installed, or switch |
| `list-maps` | available drum-kit maps |
| `discover-map <track> [--save <name>]` | build a kit map from a track's note names |
| `add-map <name> --file <map.json>` | add a kit map by hand (or `--roles '{...}'`, or stdin) |
| `remove-map <name>` | remove a kit map |

## Notes

**Actions and scripts.** The action list and Lua scripts go through `cmd`:

```bash
python3 reaperd.py cmd list_actions '{"query":"normalize items"}'
python3 reaperd.py cmd run_action '{"command_id":40001}'
python3 reaperd.py cmd run_script '{"path":"my_edit.lua","args":{"gain_db":-3}}'
```

The payload can also come from a file: `cmd get_context "@payload.json"`. Use
that form in Windows PowerShell, which strips the quotes from inline JSON.

`run_script` needs `python3 setup/install.py --allow-script-execution` first.
Payloads and replies are in [command_schema.md](../bridge/command_schema.md#actions-and-scripts).

**Plugin loading.** `fxload` and `cmd add_fx` resolve a fuzzy query to
REAPER's exact installed name from the VST, CLAP, and AU cache before loading.

**Parameters.** `setparam` works on any plugin by parameter index. It
binary-searches the normalized value that produces the target display value,
then verifies the result.

**Measuring.** `measure` captures one track once, behind the same
`allow_audio_writes` gate as `capture_track_audio`. It always reports LUFS-I
when REAPER provides it. Digital silence reads as null and is flagged. With
[Post Mortem](https://github.com/wretcher207/post-mortem) installed it adds
sample peak, RMS, crest factor, 1/3-octave spectrum, stereo image, and a
silence check.

Bounds resolve once: time selection start if active, otherwise the edit
cursor. Override with `--start`. To compare two runs of the same spot, pass
the same `--start` and `--seconds` to both. Output labels its `metrics_source`
(`postmortem` or `render_stats`) and its capture scope. A full-mix fallback
is reported as such, never as per-track evidence.

**Styles.** Track and map names that `band` and `shred` leave out come from
the active [style](styles.md). The shipped default, `neutral`, sets none, so
name them or switch with `reaperd.py style metal` (the original author's rig).
`--replace` and `band` clear only the span the new take covers, not the rest
of the track.

Drum, guitar, and verify commands have their own pages:
[Drums](drums.md), [Guitar and bass](guitar-bass.md), [Verify](verify.md).
