# Styles

A style is the taste the part writers apply: what the MCP server tells every
client at startup, which tracks and maps a call uses when it names none, how
loud and how varied the drums play, and whether the composing workflow with its
song history is mandatory. The engines carry no taste of their own; they read
the active style.

## The shipped styles

| Style | What it does |
| --- | --- |
| `neutral` | The default. No startup instructions, no forced workflow, no track or map defaults: `band`, `shred`, `cut_band` and `insert_riff` need the names passed in. Genre-neutral velocity ranges. |
| `metal` | The original Reaper Daemon house rules: the composing-workflow hard rule sent to every client, song history on, tight loud drum bands with the no-repeat velocity rule, and the author's rig as defaults (Argent guitars, Nolly bass, RS Monarch drums). |

## Which one is active

First match wins:

1. the `REAPER_DAEMON_STYLE` environment variable
2. `"style"` in `bridge/bridge_config.json` (this machine only, never committed)
3. `neutral`

```bash
python3 reaperd.py style          # the active style, then every installed one
python3 reaperd.py style metal    # switch: writes "style" into bridge_config.json
```

Switching keeps every other key in `bridge_config.json` as it was, and refuses
a name with no `styles/<name>.json`. `get_status` in the MCP server reports the
active style and the installed ones. The server reads the style on every call,
so new defaults apply at once; new startup instructions reach a client the next
time it connects. `REAPER_MCP_NO_INSTRUCTIONS=1` sends no instructions whatever
the style.

## Writing your own

Copy a file in `styles/` to `styles/<name>.json` (letters, digits, `-` and `_`)
and change what you want. Every key you leave out falls back to
`styles/neutral.json`, and nested objects merge key by key, so a style only says
what it changes:

```json
{
  "name": "doom",
  "description": "Slow, heavy, my own rig as defaults.",
  "defaults": {
    "guitar_l": "Gtr L", "guitar_r": "Gtr R", "bass": "Bass", "drums": "Kit",
    "guitar_map": "argent_csharp", "drum_map": "GM Standard"
  }
}
```

Then `python3 reaperd.py style doom`.

## Top-level keys

| Key | Meaning |
| --- | --- |
| `name`, `description` | shown by `reaperd.py style` |
| `instructions` | text the MCP server sends every client at startup. `""` sends none. |
| `song_history` | `true` makes the composing workflow and its song history (`composer.history`) mandatory. See [Composing workflow](composing-workflow.md). |
| `defaults` | names used when a call leaves them out, below |
| `drums`, `guitar`, `keys` | each engine's own taste; documented with that engine |

`defaults` keys:

| Key | Used by |
| --- | --- |
| `guitar_l`, `guitar_r`, `bass`, `drums` | track names for `band` / `cut_band` |
| `guitar_map` | `band`, `shred`, `cut_band`, `insert_riff`, and the song planner when neither the sheet nor the guitar instrument names one |
| `bass_map` | the bass leg, only when the guitar map also came from the style (a guitar map you pass keeps the engine's own pair for it) |
| `drum_map` | `band` / `cut_band`'s drum leg; without one the DSL's `@map` (or GM Standard) plays |

A call that needs a track or map that neither it nor the style supplies fails
before anything renders, naming the missing parameter.
