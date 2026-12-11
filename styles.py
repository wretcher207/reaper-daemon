"""Style presets: the taste a writer applies, kept out of the engines.

A style is one JSON file in styles/. The engines (drums, guitar/bass, keys, the
song planner and the MCP server) read their taste from the ACTIVE style instead
of hard-coding one musician's preferences:

  styles/neutral.json   shipped default: no forced workflow, genre-neutral
                        velocity ranges, no instrument or track defaults
  styles/metal.json     the original Reaper Daemon house rules (tight loud
                        drum bands, the no-repeat velocity rule, the composing
                        workflow and song history, the Argent/Monarch defaults)

The active style, first match wins:

  1. the REAPER_DAEMON_STYLE environment variable
  2. "style" in bridge/bridge_config.json (machine-local, gitignored)
  3. "neutral"

A user adds a style by dropping another <name>.json in styles/. Missing keys
fall back to neutral.json, so a style file only says what it changes.
`reaperd.py style [<name>]` shows or switches it (set_active below); the
how-to is docs/styles.md.

Top-level keys (each engine documents its own section):

  name, description
  instructions   text the MCP server sends every client at startup ("" = none)
  song_history   true: the composing workflow reads/appends songs/history.jsonl
  defaults       {guitar_l, guitar_r, bass, drums, guitar_map, bass_map,
                  drum_map}: track and map names used when a call omits them
  drums          velocity bands and rules for groovekit and humanize
  guitar, keys   per-writer taste (see their engines)
"""

import json
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
STYLES_DIR = os.path.join(ROOT, "styles")
DEFAULT = "neutral"


class StyleError(ValueError):
    pass


def _read(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise StyleError(f"{path} is not a JSON object")
    return data


def _merge(base, over):
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def names(styles_dir=STYLES_DIR):
    try:
        return sorted(f[:-5] for f in os.listdir(styles_dir) if f.endswith(".json"))
    except OSError:
        return []


def active_name(bridge_root=None):
    bridge_root = bridge_root or ROOT   # read at call time, so tests can point it away
    env = os.environ.get("REAPER_DAEMON_STYLE")
    if env:
        return env.strip()
    try:
        cfg = _read(os.path.join(bridge_root, "bridge", "bridge_config.json"))
        if isinstance(cfg.get("style"), str) and cfg["style"].strip():
            return cfg["style"].strip()
    except (OSError, ValueError):
        pass
    return DEFAULT


def load(name=None, bridge_root=None, styles_dir=STYLES_DIR):
    """The named (else active) style, merged over neutral.json."""
    name = name or active_name(bridge_root)
    if not name.replace("-", "").replace("_", "").isalnum():
        raise StyleError(f"bad style name {name!r}")
    base = _read(os.path.join(styles_dir, DEFAULT + ".json"))
    if name == DEFAULT:
        return base
    path = os.path.join(styles_dir, name + ".json")
    if not os.path.isfile(path):
        raise StyleError(f"no style named {name!r} (have {', '.join(names(styles_dir))})")
    return _merge(base, _read(path))


def section(key, name=None, bridge_root=None):
    """One section of the active style ({} when absent)."""
    value = load(name, bridge_root).get(key)
    return value if isinstance(value, dict) else {}


def config_path(bridge_root=ROOT):
    return os.path.join(bridge_root, "bridge", "bridge_config.json")


def set_active(name, bridge_root=ROOT, styles_dir=STYLES_DIR):
    """Write "style": name into bridge/bridge_config.json. Every other key, its
    order, the indent (or one-line form) and a BOM are kept. Refuses a name
    with no styles/<name>.json and a config file that is not a JSON object,
    rather than overwrite what the bridge reads."""
    if name not in names(styles_dir):
        raise StyleError(f"no style named {name!r} (have {', '.join(names(styles_dir))})")
    load(name, bridge_root, styles_dir)  # it must parse before it goes live
    path = config_path(bridge_root)
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = None
    bom, indent, newline = "", None, True
    if text is None:
        # The bridge's own first-run defaults, as setup/install.py writes them.
        cfg = {"bridge_root": os.path.abspath(bridge_root),
               "poll_interval_seconds": 0.25, "adaptive_poll": True}
    else:
        if text.startswith("﻿"):
            bom, text = "﻿", text[1:]
        try:
            cfg = json.loads(text)
        except ValueError as e:
            raise StyleError(f"{path} is not valid JSON ({e}); fix it first") from None
        if not isinstance(cfg, dict):
            raise StyleError(f"{path} is not a JSON object; fix it first")
        m = re.search(r'\n([ \t]+)"', text)
        indent = m.group(1) if m else None
        newline = text.endswith("\n")
    cfg["style"] = name
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(bom + json.dumps(cfg, indent=indent, ensure_ascii=False)
                + ("\n" if newline else ""))
    os.replace(tmp, path)
    return path
