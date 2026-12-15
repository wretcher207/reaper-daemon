# MCP server

`reaper_mcp.py` wraps the file bridge as an
[MCP](https://modelcontextprotocol.io) stdio server, so any MCP client can
drive REAPER conversationally. No dependencies, no network listener. Tool
calls become the same inbox and outbox files, with the same safety rules:
undo blocks, `dry_run`, risk gating.

### Mix diagnosis

After explicit render approval, call `diagnose_mix` with
`{"tracks":["Bass","Guitars"],"seconds":8}` on a stopped time selection.
Omit tracks for the current selection or pass an empty list for master only.
Each capture blocks REAPER. The result contains local measurements and a
report path. No audio is sent to a model by this tool. Use the
[Codex panel](CONSOLE.md#diagnose-a-mix) for a listening review.
Add `"refresh":true` to bypass the process cache. Requires NumPy, SoundFile
and a 3.27 bridge. Restart the MCP client after upgrading its tool catalog.

## Setup

Claude Code:

```bash
claude mcp add reaper -- python3 /path/to/reaper-daemon/reaper_mcp.py
```

Claude Desktop, in `claude_desktop_config.json`:

```json
{ "mcpServers": { "reaper": {
    "command": "python",
    "args": ["C:/path/to/reaper-daemon/reaper_mcp.py"] } } }
```

Use `python` instead of `python3` on Windows if that is what is on PATH.

Claude plugin: the repository is also a Claude plugin that starts this
server and points it at your Reaper Daemon folder. See
[Claude plugin](../README.md#claude-plugin).

Claude Desktop extension: download `reaper-daemon.mcpb` from the
[latest release](https://github.com/wretcher207/reaper-daemon/releases/latest),
open it, and pick your Reaper Daemon folder when asked. The bundle is a small
launcher for the install you already have, so clone and install first. The
same bundle is listed in the official MCP registry as
`io.github.wretcher207/reaper-daemon`, built from `packaging/mcpb/`.

Then ask: "add a ReaEQ to the bass and carve 2 dB at 300 Hz", "what plugins
are on the master?", "program a d-beat groove at bar 33".

## Tools

Tools, grouped:

| Group | Tools |
| --- | --- |
| Discovery | `get_context`, `scan_fx`, `get_fx_parameters`, `get_track_routing` |
| Project | transport and the tempo map, tracks, markers and regions, MIDI insertion |
| FX | FX chains, `set_fx_param` (formatted values like `"-16.00 dB"` work), `set_fx_file` (load a sample into ReaSamplOmatic5000), `get_fx_param_automation` and automation writes |
| Batch | `batch` runs several commands in one undo block |
| Capture | post-FX stem capture |
| Drums | `profile_track`, `riff_grid`, `count_grid` (a counting like `3+3+5+5` as lane rows; inserts nothing), `insert_groove`, `stamp_phrase` (a counting phrase onto bars of an existing take; previews unless `apply` is true) |
| Drum transcription | `transcribe_drums`, `get_drum_transcription`, `insert_drum_transcription` (optional [local runtime](transcription.md)) |
| Parts | `insert_riff` (one guitar or bass part), `cut_band` (the four-track jam, per-leg results), `humanize_take` (dynamics and micro-timing on an existing take, `--follow-lead` included), `song_plan` (sheet to drafted project) |
| Closed loop | `verify_change` (one mutation with measured pre/post proof, see [Verify](verify.md)), `tune_param` (search a parameter until a measured target like "bass LUFS-I down 3 dB" is hit) |
| Analysis | `analyze_track`, `compare_tracks` (need [Post Mortem](https://github.com/wretcher207/post-mortem)) |
| Actions and scripts | `list_actions` and `run_action` (REAPER's own action list), `run_script` (Lua with the full API, behind `allow_script_execution`) |

Install Post Mortem for the analysis tools:

```bash
pipx install git+https://github.com/wretcher207/post-mortem.git
```

## Styles

The server reads the active [style](styles.md) on every call. At startup it
sends the style's `instructions` to the client: none under the shipped
`neutral` style, the composing-workflow hard rule under `metal`. Set
`REAPER_MCP_NO_INSTRUCTIONS=1` to send none whatever the style. `get_status`
reports the active style and the installed ones. `insert_riff` and `cut_band`
take track and map names left out of a call from the style's `defaults`; when
the style has none the call fails with `NO_DEFAULT` before anything renders.
Switching is a CLI step (`python reaperd.py style <name>`), so the tool list
stays as short as it was; a running client picks up new defaults at once and
new instructions on its next connection.

Things the tools tell you, so you do not have to guess:

- `profile_track` and `riff_grid` read the saved `.rpp` on disk, not the
  live project. Save first. Every payload states this.
- `tune_param` runs a baseline render plus up to 5 iterations, 6 renders
  total, and reports converged, unconverged, or non-monotone.
- `analyze_track` and `compare_tracks` hand the model measured mix data:
  LUFS, true peak, spectrum, stereo image, masking table.

## Safety

- Every mutation is undoable with Ctrl/Cmd+Z. Single commands and batches
  are one undo step each. `tune_param` leaves one undo point per iteration
  set.
- Destructive tools ask the model to confirm intent.
- Audio capture sits behind the `allow_audio_writes` config gate. Turn it on
  with `python3 setup/install.py --allow-audio-writes`, then send
  `reload_bridge`. Saving the project and writing REAPER preferences are
  separate gates, so measuring never requires granting those.
- `run_script` is off until `allow_script_execution` is true
  (`python3 setup/install.py --allow-script-execution`). That gate has no
  legacy fallback: a script can do anything the API can, so nothing else
  opens it. Save and render actions sent through `run_action` obey the same
  gates as `save_project` and `render`.

## Stable identities

Discovery returns REAPER's real track and FX GUIDs alongside names and
indices. Use the GUIDs when planning a later change. Names can repeat and
indices move when a user edits the chain. The identity fields and
compatibility rules are in
[`bridge/command_schema.md`](../bridge/command_schema.md#stable-discovery-identities).

Post Mortem consumes these read-only identities to validate structured
recommendations. Reaper Daemon does not preview or apply those
recommendations. Its mutation commands stay explicit, independently
authorized bridge operations. Reaper Daemon stays MIT-licensed and local.
Planned hosted Post Mortem services do not move this bridge behind a
commercial boundary.
