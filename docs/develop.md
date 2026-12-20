# Develop

For proposed Astra listening, mixing and composition work, start with the
[implementation playbook](ASTRA-IMPLEMENTATION.md) and the
[production roadmap](ASTRA-PRODUCTION.md). Current console behavior is in
[CONSOLE.md](CONSOLE.md).

## Tests

CI runs on Windows, macOS, and Linux. From the repository root:

```bash
python -m pip install pytest
python -m pytest tests skills/drum-apparatus/tests skills/composing-workflow/tests skills/guitar-apparatus/tests skills/keys-apparatus/tests -q
python -m py_compile reaperd.py reaper_mcp.py setup/install.py
lua bridge/test_bridge.lua
lua bridge/test_json.lua
```

The Lua checks need Lua 5.4. Live REAPER integration is a separate manual
gate, because CI does not launch the DAW. See
[SMOKE_VERIFY.md](SMOKE_VERIFY.md) for that checklist.

## Layout

| Path | What it is |
| --- | --- |
| `bridge/reaper_agent_bridge.lua` | the bridge. Runs inside REAPER, OS-neutral. |
| `bridge/automation.lua` | FX-envelope automation, loaded by the bridge on every load |
| `bridge/bridge_config.json` | machine-specific config, regenerated on first run |
| `bridge/command_schema.md` | full command reference |
| `bridge/reaper_daemon_console.lua` | Daemon Console panel (ReaImGui, clone-only) |
| `reaperd.py` | cross-platform agent CLI |
| `reaper_mcp.py` | MCP stdio server over the same bridge |
| `console_sidecar.py` | Daemon Console broker (headless Claude session) |
| `setup/install.py` | wires auto-start into REAPER |
| `watchdog.py` | outside-REAPER supervisor for unattended runs |
| `tools/session.py` | records every MCP call of an agent run to `logs/sessions/` and reports on it |
| `instruments.py`, `instruments/` | named instrument library (shipped catalog + this machine's saved sounds) |
| `songplan.py` | song sheet check, approval and drafting |
| `skills/song-planner/` | how an agent turns a brief, riff or reference into a sheet |
| `commands/examples/` | one JSON example per command |
| `skills/drum-apparatus/` | drum DSL engine and kit-map discovery |
| `skills/composing-workflow/` | composing workflow skill + `composer` helpers (articulations, cymbals, pitch probe, section verify); guide in `docs/composing-workflow.md` |
| `skills/guitar-apparatus/` | guitar and bass riff notation and performance engine |
| `skills/keys-apparatus/` | keys, pads, organ and string-section engine (chord charts); guide in `docs/keys.md` |
| `skills/instrument-setup/` | guided setup that writes a user's own guitar/bass library file |
| `instruments/maps/` | one articulation file per guitar/bass library; `user/` is local and gitignored |
| `styles.py`, `styles/` | style presets (taste, defaults, server instructions); see `docs/styles.md` |
| `docs/CONSOLE.md` | console architecture and operating rules |
| `inbox/ outbox/ processing/ archive/ failed/` | runtime folders |
