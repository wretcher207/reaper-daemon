<p align="center">
  <img src="docs/assets/readme-header.png" alt="Reaper Daemon. Nothing is listening." width="100%">
</p>

# Reaper Daemon

[![Reaper Daemon MCP server – quality and maintenance score on Glama](https://glama.ai/mcp/servers/wretcher207/reaper-daemon/badges/score.svg)](https://glama.ai/mcp/servers/wretcher207/reaper-daemon)

Reaper Daemon is a REAPER MCP server and file bridge for driving REAPER from
an AI agent, including mixing your session with Claude or any other agent.
No network socket, no port, and no REAPER extension for the core commands.

The agent drops a JSON command file in a folder. A Lua script inside REAPER
runs it and writes a JSON result back. That's the whole protocol. It works
with Claude Code, Codex, Cursor, or anything else that can read and write
files, and an optional stdio MCP server, `reaper_mcp.py`, exposes the same
bridge as tools for Claude Desktop and any other MCP client.

macOS, Windows, Linux. Pure Lua inside REAPER, plain Python 3.10 or newer outside, no
pip packages for the core bridge and MCP server.
[Audio-to-drum MIDI transcription](docs/transcription.md) uses a separate optional
model environment. Every change runs inside a REAPER undo block, so Ctrl+Z
reverts anything an agent does.

## Install

Reaper Daemon has two halves, a Lua bridge that runs inside REAPER and the
tools that talk to it. Both come from a clone of this repository on the
computer REAPER runs on, so install here first, even if you found it through
the Claude plugin directory.

```bash
git clone https://github.com/wretcher207/reaper-daemon.git
cd reaper-daemon
python3 setup/install.py
```

Restart REAPER, then check the bridge is alive:

```bash
python3 reaperd.py status
```

Rendering and audio capture are off until you allow them, and every
measurement needs them, including `verify_change`. To do that, run:

```bash
python3 setup/install.py --allow-audio-writes
```

Measuring also needs the free [SWS extension](https://www.sws-extension.org/).
The bridge uses it to set REAPER's render options without a dialog getting in
the way. The `set_media_offline_when_inactive` preference command needs it too.
Everything else works without it.

Saving the project, changing REAPER preferences and running Lua scripts have
their own switches; see [docs/install.md](docs/install.md).

Prefer ReaPack, or want to load the bridge by hand? See [docs/install.md](docs/install.md).

### Claude plugin

The repository is also a Claude plugin. It bundles the MCP server with seven
skills: setup, song planning, full song composing, drum programming, drum
humanizing, guitar and bass parts, and MIDI for an existing arrangement. The plugin drives the install above, so if
you added it before installing, ask Claude to set up Reaper Daemon. The setup
skill finds what's missing, runs the clone and installer with you, asks which
disk writes to allow, and checks that REAPER answers.

When you add the plugin, Claude asks for two settings:

- **Reaper Daemon folder**: where you cloned it. Default `~/reaper-daemon`.
- **Python command**: default `python3`. On Windows, use `python` or `py` if
  `python3` isn't on your PATH.

Cowork doesn't ask, so it uses those defaults. To try the plugin in Claude
Code straight from your clone:

```bash
claude --plugin-dir /path/to/reaper-daemon
```

The MCP server runs on your computer, next to REAPER. It works in Claude
Code and in Cowork sessions on your machine. Chat on claude.ai loads the
skills but can't reach REAPER.

### Claude Desktop extension

On Claude Desktop, download `reaper-daemon.mcpb` from the
[latest release](https://github.com/wretcher207/reaper-daemon/releases/latest),
open it, and pick your Reaper Daemon folder when asked. It launches the
install above, so clone and install first. See [MCP server](docs/mcp.md).

## Mix with an AI agent

Point Claude, or any agent talking to Reaper Daemon, at your open REAPER
session and ask it to work on the mix. It reads every plugin and parameter
with `scan_fx`, sets FX values in real units like `"-2.5 dB"`, and writes
automation. `verify_change` captures the track before and after a move and
reports what changed in the audio, so you are not taking its word for it.
Every move sits inside a REAPER undo block, and your ears make the call.

Example prompts:

- "The bass is muddy around 300 Hz, pull it down."
- "Bring the vocal down so it sits with the mix instead of on top."
- "Tune the bass until its LUFS is down 3 dB."
- "What plugins are on the drum bus, and what are they set to?"

See [MCP server](docs/mcp.md) for setup and [Verify](docs/verify.md) for
what the measurements do and do not prove.

## What it does

| Area | Commands |
| --- | --- |
| Project | transport, tempo and the tempo map, cursor, time selection, render, save |
| Tracks | add, delete, rename, select, volume, pan, mute, solo, arm, color |
| Routing | read sends and receives, create sends, toggle master feed |
| FX | add, remove, bypass, reorder, set parameters, write automation, save chains |
| Markers, regions, media items | full read and write |
| MIDI | insert MIDI files, plus a drum DSL with humanization, odd meters, swing and 89 stock grooves from rock to jazz |
| Transcription | turn an audio item into drum MIDI with an optional local analysis runtime |
| Guitar and bass | `shred` renders a humanized riff in any key, mode or meter, strumming real chords from a chart; `band` cuts a whole rhythm section; any sampled library through a guided setup |
| Keys, pads and strings | `keys` turns a chord chart into pads, comping, arpeggios, organ, piano or a five-part string section |
| Discovery | `scan_fx` dumps every plugin and parameter; `discover_drum_map` reads any kit's note map |
| Verify | measure loudness, spectrum and dynamics before and after a mix move |
| Actions and scripts | search and run anything in REAPER's action list; run Lua by source or path, behind its own switch |

The bridge knows nothing about any specific plugin or drum library. Agents
discover what a project contains and act on it by name. Taste is a
[style](docs/styles.md) you pick: the default `neutral` forces no workflow and
assumes no tracks; `metal` is the original author's house rules and rig
(`python3 reaperd.py style metal`).

## Three ways to talk to it

**CLI.** One Python entry point for everything an agent does.

```bash
python3 reaperd.py send commands/examples/get_context.json --wait
python3 reaperd.py shred --track argent-l --map argent_e --bars-file riff.txt --seed 101
```

**MCP server.** `reaper_mcp.py` wraps the bridge as tools over stdio.
Ask Claude Desktop to "measure the drums" and it does.

[![Reaper Daemon MCP server – quality and maintenance score on Glama](https://glama.ai/mcp/servers/wretcher207/reaper-daemon/badges/card.svg)](https://glama.ai/mcp/servers/wretcher207/reaper-daemon)

**Daemon Console.** Use Claude Code or the optional Codex listening panel.
In the development checkout, [compare a reference mix](docs/CONSOLE.md#compare-a-reference-mix)
with `/reference "C:/Music/Reference.wav"` for one selection or `/refmap "C:/Music/Reference.wav"`
for up to three loudness-matched pairs. The panel scores rhythm similarity and flags
weak matches before review. Use `/refplay 1` to hear the first pair.
You can also [map a song](docs/CONSOLE.md#review-a-song) with
`/map`. Select up to three tracks and ask `/scout Where does the bass lose definition?`
to compare sections and investigate one of them with stems. Use `/without` for
a muted comparison or `/songcheck` to check a gain change across the arrangement.
For a [mix diagnosis](docs/CONSOLE.md#diagnose-a-mix), stop playback, select
a passage and up to three tracks, then type `/diagnose` followed by a question.
The panel captures the master and each stem before asking Astra to listen.
To [audition one gain change](docs/CONSOLE.md#audition-one-gain-change),
use `/audition`. Hear plays the matched pair. You choose Keep or Revert.
In the development checkout, `/audition` and `/songcheck` each use
[three Astra turns](docs/CONSOLE.md#three-stage-blind-listening). The panel
measures the same audio locally and flags disagreements with the listener.

## Docs

| | |
| --- | --- |
| [Install](docs/install.md) | one-line installer, ReaPack, manual load |
| [CLI](docs/cli.md) | `reaperd.py` reference |
| [MCP server](docs/mcp.md) | setup for Claude Desktop and other clients |
| [Daemon Console](docs/CONSOLE.md) | the in-REAPER chat panel |
| [Drums](docs/drums.md) | kit discovery, stem profiling, humanize |
| [Composing workflow](docs/composing-workflow.md) | writing full songs with sampled instruments: measure, articulate, vary cymbals, verify |
| [Drum workshop](docs/drum-workshop.md) | separate composition briefs, MIDI comparisons, scoped audition feedback |
| [Drum transcription](docs/transcription.md) | audio to MIDI, background jobs, kit mapping |
| [Guitar and bass](docs/guitar-bass.md) | `shred` and `band`, keys and chord charts, your own library |
| [Keys, pads and strings](docs/keys.md) | chord charts, voicings, patterns, string sections |
| [Mix recipes](docs/mix-recipes.md) | capture, compare and rebuild a mix setup |
| [Verify](docs/verify.md) | closed-loop mix moves with measured proof |
| [Protocol](docs/protocol.md) | the file wire format |
| [Troubleshooting](docs/troubleshooting.md) | silent captures, stale heartbeats |
| [Watchdog](docs/watchdog.md) | unattended runs: relaunch REAPER, dialogs, stale queue files |
| [Song planner](docs/song-planner.md) | instrument library, song sheets, approved drafts |
| [Styles](docs/styles.md) | presets for instructions, default tracks and maps, the composing workflow |
| [Keyboard performance](docs/keyboard-performance.md) | MIDI input, controller tests, CC links, saving a playable setup |
| Plugin maps | verified parameters for [Pro-Q 4](docs/proq4_parameter_map.md), [Pro-C 3](docs/proc3_parameter_map.md), [Odeholm Thall](docs/odeholm_thall_parameter_map.md) and [Archetype Misha Mansoor X](docs/misha_parameter_map.md) |
| [Security](docs/security.md) | trust model and the optional token |
| [Safety](docs/safety.md) | keeping the bridge folder local |
| [Develop](docs/develop.md) | tests, CI, repo layout |

Agents should read [AGENTS.md](AGENTS.md) and
[bridge/command_schema.md](bridge/command_schema.md). Two bundled skills,
[arrangement-midi](skills/arrangement-midi/SKILL.md) and
[drum-humanize](skills/drum-humanize/SKILL.md), cover MIDI composition and
drum humanization. [song-planner](skills/song-planner/SKILL.md) plans and
drafts whole songs from a brief, a riff or a reference.

## Security

Any process that can write to `inbox/` can drive REAPER. Keep the bridge
folder local and off shared drives. Details in [docs/security.md](docs/security.md).

## What it runs and sends

Everything runs on your machine. The MCP server and CLI are plain Python
with no network calls. The bridge is a Lua script inside REAPER. It trades
JSON files with the server through the Reaper Daemon folder, which also
holds logs and the MIDI files it generates. Renders and captures write
audio files only if you turn on audio writes, which are off by default.
Nothing leaves your computer.

Three optional pieces do more, and only if you install them:

- Drum transcription downloads its Python packages and model weights during
  setup, and Demucs downloads its weights on the first separation job.
  Audio stays local.
- `analyze_track` and `compare_tracks` run
  [Post Mortem](https://github.com/wretcher207/post-mortem) from your PATH.
- The Daemon Console starts a Claude Code session on your machine, which
  talks to Anthropic like any Claude Code session.

## License

MIT. See [LICENSE](LICENSE).

## Star History

<a href="https://www.star-history.com/?repos=wretcher207%2Freaper-daemon&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=wretcher207/reaper-daemon&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=wretcher207/reaper-daemon&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=wretcher207/reaper-daemon&type=date&legend=top-left" />
 </picture>
</a>
