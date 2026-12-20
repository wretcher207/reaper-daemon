#!/usr/bin/env python3
"""Reaper Daemon MCP server: drive REAPER from any MCP client over stdio.

A thin adapter over the same local file bridge everything else uses — it
translates MCP tool calls into JSON command files in inbox/ and reads results
from outbox/. No network listener, no third-party dependencies: pure stdlib,
JSON-RPC 2.0 over stdin/stdout (newline-delimited), same trust model as the
rest of the daemon (local files, undo blocks, dry_run, risk gating).

Wire it into Claude Code:

    claude mcp add reaper -- python /path/to/reaper-daemon/reaper_mcp.py

or Claude Desktop (claude_desktop_config.json):

    { "mcpServers": { "reaper": {
        "command": "python",
        "args": ["C:/path/to/reaper-daemon/reaper_mcp.py"] } } }

The bridge root defaults to this file's directory; override with the
REAPER_DAEMON_ROOT environment variable.

The analyze_track / compare_tracks tools additionally need Post Mortem
(install steps in docs/mcp.md) so the `postmortem`
command is on PATH (or set POSTMORTEM_CMD). They return only verified-isolated
payloads; the model on the client side does the diagnosing.
"""

import itertools
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SERVER_DIR)

import reaperd  # noqa: E402  (single-file CLI next to this script; import is safe)
import verifyloop  # noqa: E402  (closed-loop measure/verify/tune primitives)

BRIDGE_ROOT = os.path.abspath(os.path.expanduser(
    os.environ.get("REAPER_DAEMON_ROOT") or SERVER_DIR
))



def _server_version():
    """The released version, read from server.json next to this file so the
    MCP handshake and the registry manifest can never disagree."""
    try:
        with open(os.path.join(SERVER_DIR, "server.json"), encoding="utf-8") as f:
            return str(json.load(f).get("version") or "unknown")
    except (OSError, ValueError):
        return "unknown"


SERVER_INFO = {"name": "reaper-daemon", "version": _server_version()}


def _style():
    """The active style (styles.py), read per call so `reaperd.py style <name>`
    takes effect without restarting the server. None if it cannot be read."""
    import styles
    try:
        return styles.load(bridge_root=BRIDGE_ROOT)
    except (styles.StyleError, OSError, ValueError) as e:
        _log(f"style unreadable: {e}")
        return None


def _style_info():
    import styles
    info = {"active": styles.active_name(BRIDGE_ROOT), "available": styles.names(),
            "switch": "python reaperd.py style <name>"}
    if _style() is None:
        info["problem"] = (f"style {info['active']!r} cannot be read; defaults "
                           "and instructions are off until it is fixed")
    return info


def _server_instructions():
    """What initialize tells every client: the active style's instructions
    ("" under neutral, the composing HARD RULE under metal)."""
    return ((_style() or {}).get("instructions") or "").strip()


SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}
DEFAULT_PROTOCOL = "2025-06-18"

DEFAULT_TIMEOUT_MS = 15000
CAPTURE_TIMEOUT_MS = 180000
_POSTMORTEM_MCP_RECEIPT = None


def _log(msg):
    print(f"[reaper-mcp] {msg}", file=sys.stderr, flush=True)


# Session recording: while logs/sessions/ACTIVE names a run, every request and
# its reply is appended to logs/sessions/<run>.jsonl (tools/session.py).
SESSION_DIR = os.path.join(BRIDGE_ROOT, "logs", "sessions")
SESSION_TEXT_LIMIT = 4000


def _session_log(msg, response, started, finished):
    try:
        with open(os.path.join(SESSION_DIR, "ACTIVE"), encoding="utf-8") as f:
            run = f.read().strip()
    except OSError:
        return
    if not run or "id" not in msg:
        return
    params = msg.get("params")
    if not isinstance(params, dict):   # malformed: already answered with -32602
        params = {}
    result = (response or {}).get("result") or {}
    text = "\n".join(c.get("text", "") for c in result.get("content") or []
                     if isinstance(c, dict))
    rec = {"t": started, "ms": round((finished - started) * 1000, 1),
           "method": msg.get("method"), "pid": os.getpid()}
    if msg.get("method") == "initialize":
        rec["client"] = params.get("clientInfo")
    if msg.get("method") == "tools/call":
        rec["tool"] = params.get("name")
        rec["args"] = params.get("arguments") or {}
        rec["is_error"] = bool(result.get("isError")) or "error" in (response or {})
        rec["text"] = text[:SESSION_TEXT_LIMIT]
        if "error" in (response or {}):
            rec["text"] = json.dumps(response["error"])[:SESSION_TEXT_LIMIT]
    try:
        with open(os.path.join(SESSION_DIR, run + ".jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except OSError as e:
        _log(f"session log failed: {e!r}")


# ---------------------------------------------------------------------------
# Bridge plumbing
# ---------------------------------------------------------------------------

_HEARTBEAT_FRESH_SECS = 15


def _heartbeat():
    """The bridge heartbeat as a dict ({} when missing or unreadable)."""
    try:
        with open(os.path.join(BRIDGE_ROOT, "bridge", "heartbeat.json"),
                  encoding="utf-8") as f:
            hb = json.load(f)
        return hb if isinstance(hb, dict) else {}
    except (OSError, ValueError):
        return {}


def _closed_reaper_reply():
    """A refusal when REAPER itself is not running, else None.

    Without this every tool waited out its whole timeout (15 s to 3 minutes)
    against a closed REAPER and then said only TIMEOUT. Deliberately narrow: a
    stale heartbeat with REAPER still running is NOT refused, because a modal
    dialog or a long plugin load stalls the bridge for a while and the command
    runs when it clears. A fresh heartbeat costs one stat and no process probe.
    """
    hb = os.path.join(BRIDGE_ROOT, "bridge", "heartbeat.json")
    try:
        if time.time() - os.path.getmtime(hb) <= _HEARTBEAT_FRESH_SECS:
            return None
    except OSError:
        pass
    if reaperd.reaper_running() is not False:
        return None
    return {"ok": False, "error": {
        "code": "REAPER_NOT_RUNNING",
        "details": "REAPER is not running, so nothing was sent. Start REAPER "
                   "(the bridge loads on startup) and try again. get_status "
                   "shows the bridge state."}}


def _version_hint():
    """A sentence when the bridge inside REAPER and this server are different
    releases, else ''. The plugin and the .mcpb run their own copy of this
    server against the clone's bridge, and a git pull without a REAPER restart
    leaves the old bridge in memory, so the two drift apart quietly."""
    mine = SERVER_INFO["version"]
    theirs = _heartbeat().get("release")
    if theirs == mine or mine == "unknown":
        return ""
    theirs = f"release {theirs}" if theirs else "an older release"
    return (f"The bridge running inside REAPER is {theirs}; these tools are "
            f"{mine}. Update whichever is older (git pull in {BRIDGE_ROOT}, or "
            "update the plugin, extension or ReaPack package), then restart "
            "REAPER or send reload_bridge so it loads the bridge from disk.")


def _send(cmd_type, payload, timeout_ms=DEFAULT_TIMEOUT_MS, dry_run=False):
    """_send_raw plus the two things a first-time user hits: REAPER closed, and
    a bridge from a different release than this server."""
    closed = _closed_reaper_reply()
    if closed:
        return closed
    reply = _send_raw(cmd_type, payload, timeout_ms, dry_run)
    err = reply.get("error") if not reply.get("ok") else None
    if isinstance(err, dict):
        hint = ""
        if err.get("code") == "UNKNOWN_COMMAND":
            hint = _version_hint()
        elif err.get("code") == "TIMEOUT":
            hint = "Call get_status to see whether REAPER and the bridge are running."
        if hint:
            err["details"] = f"{err.get('details', '')} {hint}".strip()
    return reply


def _send_raw(cmd_type, payload, timeout_ms=DEFAULT_TIMEOUT_MS, dry_run=False):
    """Send one command through the file bridge and return the parsed reply.
    None-valued payload keys are dropped so optional tool args never reach the
    bridge (False and 0 are meaningful and survive). The normal path is
    reaperd.send_type so fx-name resolution / set_fx_param repair stay in ONE
    place; only dry_run builds its own envelope (send_type has no dry_run
    knob), which is why dry_run add_fx needs the exact fx_name."""
    payload = {k: v for k, v in payload.items() if v is not None}
    if not dry_run:
        reply = reaperd.send_type(cmd_type, payload, bridge_root=BRIDGE_ROOT,
                                  timeout_ms=timeout_ms)
        if not isinstance(reply, dict):
            return {"ok": False, "error": {"code": "BAD_REPLY",
                                           "details": "reply is not a JSON object"}}
        return reply
    if cmd_type == "set_fx_param":
        payload = reaperd.repair_set_fx_param(payload)
    cmd = {"version": 3, "type": cmd_type, "payload": payload,
           "created_by": "mcp", "dry_run": True}
    try:
        _cid, raw = reaperd.send_command(
            cmd, wait=True, timeout_ms=timeout_ms, bridge_root=BRIDGE_ROOT)
    except TimeoutError as e:
        return {"ok": False, "error": {"code": "TIMEOUT", "details": str(e)}}
    except reaperd.StaleReplyError as e:
        # Same structured shape send_type gives the non-dry-run path: a
        # locked stale reply is a fail-closed refusal, not a generic crash.
        return {"ok": False, "error": {"code": "STALE_REPLY_LOCKED",
                                       "details": str(e)}}
    if raw is None:
        return {"ok": False, "error": {"code": "NO_REPLY", "details": "no reply"}}
    try:
        reply = json.loads(raw)
    except ValueError as e:
        return {"ok": False, "error": {"code": "BAD_REPLY", "details": str(e)}}
    if not isinstance(reply, dict):
        return {"ok": False, "error": {"code": "BAD_REPLY",
                                       "details": "reply is not a JSON object"}}
    return reply


def _text(text, is_error=False):
    out = {"content": [{"type": "text", "text": text}]}
    if is_error:
        out["isError"] = True
    return out


def _reply_result(reply, note=None, extra=None):
    """Format a bridge reply as an MCP tool result.

    `note` goes INSIDE the JSON body, never in front of it: the console's
    normalizer decides a result is structured by its first character
    (console_sidecar.py:tool_verdict), so a prose preamble would turn every
    measurement back into an opaque string.
    """
    if reply.get("ok"):
        body = {"ok": True}
        if reply.get("message"):
            body["message"] = reply["message"]
        if reply.get("data") is not None:
            body["data"] = reply["data"]
        if reply.get("dry_run"):
            body["dry_run"] = True
        if extra:
            body.update(extra)
        if note:
            body["console_note"] = note
        return _text(json.dumps(body, indent=1))
    body = {"ok": False, "error": reply.get("error")}
    if extra:
        body.update(extra)
    if note:
        body["console_note"] = note
    return _text(json.dumps(body, indent=1), is_error=True)


# --- console freeze policy --------------------------------------------------
#
# Every capture is an offline render and REAPER's UI is dead for its duration.
# From a terminal that costs an alt-tab. From the panel it costs the instrument
# he is working in, with the chat box he was typing into frozen mid-word, and
# verify_change is TWO renders while tune_param is up to six. A 30 second
# default would make the panel worse than the terminal it replaced, so console
# captures are clamped and the clamp is always announced.

CONSOLE_MODE = os.environ.get("REAPER_DAEMON_CONSOLE_MODE") == "1"
try:
    CONSOLE_MAX_CAPTURE_SECONDS = float(
        os.environ.get("REAPER_DAEMON_CONSOLE_MAX_CAPTURE_SECONDS") or 8)
except ValueError:
    CONSOLE_MAX_CAPTURE_SECONDS = 8.0


def clamp_capture_seconds(seconds, default, console_mode=None, maximum=None):
    """(seconds, note_or_None) for a capture length under the console policy.

    Pure, and the note is not decoration: a silently shortened capture has the
    model reporting on 8 seconds of a section while saying it measured 30, which
    is the honesty failure AGENTS.md exists to prevent.
    """
    console_mode = CONSOLE_MODE if console_mode is None else console_mode
    maximum = CONSOLE_MAX_CAPTURE_SECONDS if maximum is None else maximum
    try:
        value = float(default if seconds is None else seconds)
    except (TypeError, ValueError):
        return seconds, None
    if not console_mode or value <= maximum:
        return seconds, None
    return maximum, (
        f"Capture shortened from {value:g}s to {maximum:g}s: the Daemon Console "
        f"runs inside REAPER and a capture freezes its UI for the whole render. "
        f"The numbers describe {maximum:g}s of audio, not {value:g}s. Say so when "
        f"you report them; ask before requesting a longer one.")


def _track_payload(args):
    """Shared track selector -> bridge payload fields."""
    return {
        "target_track_guid": args.get("target_track_guid"),
        "target_track_name": args.get("track"),
        "track_name_contains": args.get("track_contains"),
        "use_selected_track": True if args.get("use_selected_track") else None,
    }


# Supply one track selector. If several are given, the bridge uses the first
# present in this order and ignores the rest: target_track_guid, track,
# track_contains, use_selected_track.
TRACK_PROPS = {
    "target_track_guid": {"type": "string",
                          "description": "Stable REAPER track GUID; preferred when available. "
                                         "Wins over every other track selector."},
    "track": {"type": "string",
              "description": "Exact track name (case-insensitive); \"master\" targets the master track. "
                             "Used when no GUID is given; errors if two tracks share the name."},
    "track_contains": {"type": "string",
                       "description": "Case-insensitive substring; used only when no GUID or exact name is given. "
                                      "Errors if it matches more than one track."},
    "use_selected_track": {"type": "boolean",
                           "description": "Target the first selected track; ignored when any other track selector "
                                          "is given. Errors if nothing is selected."},
}
DRY_RUN_PROP = {
    "dry_run": {"type": "boolean",
                "description": "Preview: return what would run without changing the project."},
}


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------

def _forward(cmd_type, args, keys, timeout_ms=DEFAULT_TIMEOUT_MS,
             track=False, dry_run=False, extra=None):
    """Mechanical arg -> payload forwarding shared by the thin tool handlers.

    Copies each key verbatim from args (missing keys become None, which _send
    strips). `track` prepends the shared track-selector fields, `dry_run`
    forwards the tool's dry_run flag, and `extra` carries any per-tool
    computed values (defaults, validated fields).
    """
    payload = _track_payload(args) if track else {}
    for key in keys:
        payload[key] = args.get(key)
    if extra:
        payload.update(extra)
    return _reply_result(_send(cmd_type, payload, timeout_ms=timeout_ms,
                               dry_run=bool(args.get("dry_run")) if dry_run
                               else False))


# The bridge Lua is what setup/install.py points REAPER at, so its presence is
# what separates a cloned, installable folder from a wrong or missing one.
_BRIDGE_SCRIPT = os.path.join("bridge", "reaper_agent_bridge.lua")


def _install_problem():
    """(code, fix) when BRIDGE_ROOT is not a Reaper Daemon clone, else None.

    Checked before anything touches the folder: sending a command creates
    inbox/ under BRIDGE_ROOT, and a stray inbox/ in the default ~/reaper-daemon
    makes the README's git clone into that same folder fail."""
    readme = os.path.join(SERVER_DIR, "README.md")
    if not os.path.isdir(BRIDGE_ROOT):
        return ("NOT_INSTALLED",
                f"Reaper Daemon isn't installed at {BRIDGE_ROOT}. The plugin "
                "only carries the MCP server; REAPER needs the bridge from a "
                "clone of the reaper-daemon repository. Clone it into that "
                "folder, run setup/install.py from the clone, and restart "
                "REAPER (Install section of " + readme + "). If you cloned it "
                "somewhere else, set the plugin's Reaper Daemon folder to that "
                "path.")
    if not os.path.isfile(os.path.join(BRIDGE_ROOT, _BRIDGE_SCRIPT)):
        return ("WRONG_FOLDER",
                f"{BRIDGE_ROOT} exists but isn't a Reaper Daemon clone (no "
                f"{_BRIDGE_SCRIPT}). Set the plugin's Reaper Daemon folder to "
                "the folder you cloned and ran setup/install.py from, or clone "
                "it there (Install section of " + readme + ").")
    return None


def _not_installed_result(problem):
    code, fix = problem
    return _error_result(code, fix + " Nothing was sent to REAPER.")


def tool_get_status(args):
    problem = _install_problem()
    if problem:
        info = {"alive": False, "installed": False, "bridge_root": BRIDGE_ROOT,
                "problem": problem[0], "fix": problem[1]}
        return _text(json.dumps(info, indent=1), is_error=True)
    alive = reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True)
    info = {"alive": bool(alive), "installed": True, "bridge_root": BRIDGE_ROOT,
            "server_version": SERVER_INFO["version"], "style": _style_info()}
    hb_path = os.path.join(BRIDGE_ROOT, "bridge", "heartbeat.json")
    try:
        with open(hb_path, "r", encoding="utf-8") as f:
            hb = json.load(f)
        info["heartbeat"] = hb
        info["heartbeat_age_seconds"] = round(time.time() - os.path.getmtime(hb_path), 1)
    except (OSError, ValueError):
        info["heartbeat"] = None
    cfg_path = os.path.join(BRIDGE_ROOT, "bridge", "bridge_config.json")
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            raise ValueError("bridge_config.json is not a JSON object")
        info["allow_risk_level_3"] = bool(cfg.get("allow_risk_level_3"))
        # Resolved the way the bridge resolves them: a specific key wins, an
        # absent one falls back to allow_risk_level_3. Reported so a caller can
        # see that capture is open while save is shut, which is the normal
        # shape after the 2026-09-02 split.
        info["gates"] = {
            short: (cfg[key] if isinstance(cfg.get(key), bool)
                    else bool(cfg.get("allow_risk_level_3")))
            for short, key in (("audio_writes", "allow_audio_writes"),
                               ("project_save", "allow_project_save"),
                               ("preference_writes", "allow_preference_writes"))
        }
        # The script gate is strict: only its own key opens it (run_script).
        info["gates"]["script_execution"] = cfg.get("allow_script_execution") is True
    except (OSError, ValueError):
        info["allow_risk_level_3"] = None
        info["gates"] = None
    if alive and _version_hint():
        info["version_mismatch"] = _version_hint()
    if alive and (info["heartbeat"] or {}).get("config_error"):
        info["problem"] = "CONFIG_INVALID"
        info["fix"] = ("bridge/bridge_config.json cannot be read, so the bridge "
                       "refuses commands. Fix or delete the file, then send "
                       "reload_bridge.")
    if not alive:
        if info["heartbeat"] is None:
            # Cloned but the bridge has never written a heartbeat: either the
            # installer never ran or REAPER hasn't restarted since it did.
            running = reaperd.reaper_running()
            info["problem"] = "BRIDGE_NEVER_LOADED"
            info["fix"] = (
                "The bridge has never run from this folder. Run "
                f"setup/install.py in {BRIDGE_ROOT}, then "
                + ("restart REAPER." if running else "start REAPER."))
        else:
            info["problem"] = "BRIDGE_NOT_RESPONDING"
            info["fix"] = ("Start REAPER (the bridge auto-loads via "
                           "__startup.lua), or run the bridge action manually. "
                           "See README.")
    return _text(json.dumps(info, indent=1), is_error=not alive)


def tool_get_context(args):
    return _forward("get_context", args, (),
                    extra={"include_fx": args.get("include_fx", True)})


def tool_scan_fx(args):
    return _forward("scan_fx", args, (), track=True, timeout_ms=30000,
                    extra={"include_values": args.get("include_values", False)})


def tool_get_fx_parameters(args):
    base = _track_payload(args)
    for key in ("fx_name_contains", "fx_index", "fx_scope", "param_name_contains"):
        base[key] = args.get(key)
    base = {k: v for k, v in base.items() if v is not None}
    data, err = reaperd.scan_fx_parameter_data(
        base, BRIDGE_ROOT, include_values=args.get("include_values", True))
    if err:
        return _text(json.dumps({"ok": False, "error": err}, indent=1), is_error=True)
    return _text(json.dumps({"ok": True, **data}, indent=1))


def tool_get_track_routing(args):
    return _forward("get_track_routing", args, (), track=True)


_TRANSPORT_SIMPLE = {"play", "stop", "pause", "record"}


def tool_transport(args):
    action = args.get("action")
    if action in _TRANSPORT_SIMPLE:
        return _reply_result(_send(action, {}))
    if action == "set_cursor":
        return _reply_result(_send("set_cursor", {
            "position": args.get("position"),
            "seek_play": args.get("seek_play"),
        }))
    if action == "set_time_selection":
        return _reply_result(_send("set_time_selection", {
            "start": args.get("start"), "end": args.get("end"),
            "length_bars": args.get("length_bars"),
            "clear": args.get("clear"),
        }))
    if action == "set_tempo":
        return _reply_result(_send("set_tempo", {"bpm": args.get("bpm")}))
    if action == "get_tempo_markers":
        return _reply_result(_send("get_tempo_markers", {}))
    if action in ("set_tempo_marker", "delete_tempo_marker"):
        return _forward(action, args,
                        ("position", "index", "bpm", "numerator", "denominator", "linear"),
                        dry_run=True)
    return _text(f"unknown transport action: {action!r}", is_error=True)


_TRACK_ACTIONS = {
    "add": "add_track", "delete": "delete_track", "rename": "rename_track",
    "select": "select_track", "set_volume": "set_track_volume",
    "set_pan": "set_track_pan", "mute": "mute_track", "solo": "solo_track",
    "arm": "arm_track", "set_color": "set_track_color",
}


def tool_track(args):
    action = args.get("action")
    cmd_type = _TRACK_ACTIONS.get(action)
    if not cmd_type:
        return _text(f"unknown track action: {action!r}", is_error=True)
    dry_run = bool(args.get("dry_run"))
    if action == "add":
        return _reply_result(_send("add_track", {
            "name": args.get("name"), "index": args.get("index"),
            "color": args.get("color"), "select": args.get("select"),
        }, dry_run=dry_run))
    payload = _track_payload(args)
    payload.update({
        "new_name": args.get("new_name"), "volume_db": args.get("volume_db"),
        "pan": args.get("pan"), "mute": args.get("mute"),
        "solo": args.get("solo"), "armed": args.get("armed"),
        "color": args.get("color"), "exclusive": args.get("exclusive"),
        "select": args.get("select"),
    })
    return _reply_result(_send(cmd_type, payload, dry_run=dry_run))


_FX_ACTIONS = {"add": "add_fx", "remove": "remove_fx",
               "bypass": "bypass_fx", "move": "move_fx"}


def tool_fx(args):
    action = args.get("action")
    cmd_type = _FX_ACTIONS.get(action)
    if not cmd_type:
        return _text(f"unknown fx action: {action!r}", is_error=True)
    payload = _track_payload(args)
    payload.update({
        "fx_name": args.get("fx_name"),
        "fx_name_contains": args.get("fx_name_contains"),
        "fx_index": args.get("fx_index"), "fx_scope": args.get("fx_scope"),
        "bypass": args.get("bypass"), "to_index": args.get("to_index"),
        "show": args.get("show"),
    })
    return _reply_result(_send(cmd_type, payload, dry_run=bool(args.get("dry_run"))))


def tool_set_fx_param(args):
    return _forward("set_fx_param", args,
                    ("fx_name_contains", "fx_index", "fx_scope",
                     "param_name_contains", "param_index", "normalized_value",
                     "formatted_value", "relative"),
                    track=True, dry_run=True)


def tool_set_fx_file(args):
    return _forward("set_fx_file", args,
                    ("fx_name_contains", "fx_index", "fx_scope", "path",
                     "file_index"),
                    track=True, dry_run=True)


def tool_write_automation(args):
    return _forward("write_fx_param_automation", args,
                    ("fx_name_contains", "fx_index", "fx_scope",
                     "param_name_contains", "param_index", "points",
                     "ranges", "clear_existing_in_range"),
                    track=True, timeout_ms=30000, dry_run=True)


def tool_apply_automation_transaction(args):
    return _forward("apply_automation_transaction", args,
                    ("writes", "transaction_id"),
                    timeout_ms=30000, dry_run=True)


def tool_get_fx_param_automation(args):
    return _forward("get_fx_param_automation", args,
                    ("fx_guid", "fx_name_contains", "fx_index", "fx_scope",
                     "param_name_contains", "param_index", "start_time",
                     "end_time", "include_neighbors"),
                    track=True)


_MARKER_ACTIONS = {"add_marker", "add_region", "delete_marker"}


def tool_markers(args):
    action = args.get("action")
    if action not in _MARKER_ACTIONS:
        return _text(f"unknown markers action: {action!r}", is_error=True)
    return _forward(action, args,
                    ("position", "start", "end", "length_bars", "name",
                     "color", "marker_index", "is_region"),
                    dry_run=True)


def tool_insert_midi_file(args):
    return _forward("insert_midi_file", args,
                    ("midi_path", "length", "loop",
                     "replace_existing_in_range"),
                    track=True, timeout_ms=30000, dry_run=True,
                    extra={"position": args.get("position") or {"type": "cursor"}})


def tool_delete_items_in_range(args):
    return _forward("delete_items_in_range", args,
                    ("range", "length_bars", "length_seconds", "all_tracks"),
                    track=True, dry_run=True)


def tool_batch(args):
    return _forward("batch", args, ("commands", "undo_label", "return_partial_results"),
                    timeout_ms=60000, dry_run=True,
                    extra={"stop_on_error": args.get("stop_on_error", True)})


def tool_capture_track_audio(args):
    payload = _track_payload(args)
    seconds, clamp_note = clamp_capture_seconds(args.get("duration_seconds"), 30)
    if seconds is None:
        seconds = 30
    output = args.get("output_file")
    if not output:
        temp_dir = os.path.join(tempfile.gettempdir(), "reaper-mcp")
        os.makedirs(temp_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
        output = os.path.join(temp_dir, f"capture-{stamp}.wav")
    payload.update({"duration_seconds": seconds, "output_file": output,
                    "start_seconds": args.get("start_seconds")})
    return _reply_result(_send("capture_track_audio", payload,
                               timeout_ms=CAPTURE_TIMEOUT_MS), note=clamp_note)


def tool_raw_command(args):
    cmd_type = args.get("type")
    if not cmd_type:
        return _text("raw_command needs a 'type'", is_error=True)
    # Sanitize BEFORE sending: a bad timeout that blew up after the inbox
    # write would leave an orphaned command the bridge executes later.
    try:
        timeout_ms = int(args.get("timeout_ms") or DEFAULT_TIMEOUT_MS)
    except (TypeError, ValueError):
        return _text(f"timeout_ms must be an integer, got {args.get('timeout_ms')!r}",
                     is_error=True)
    if timeout_ms <= 0:
        timeout_ms = DEFAULT_TIMEOUT_MS
    return _reply_result(_send(
        cmd_type, args.get("payload") or {},
        timeout_ms=timeout_ms,
        dry_run=bool(args.get("dry_run"))))


def tool_list_actions(args):
    return _forward("list_actions", args, ("query", "section", "limit", "offset"),
                    timeout_ms=30000)


def tool_run_action(args):
    if args.get("command_id") is None and not args.get("named_id"):
        return _text("run_action needs command_id or named_id", is_error=True)
    return _forward("run_action", args, ("command_id", "named_id", "section"),
                    timeout_ms=60000, dry_run=True)


def tool_run_script(args):
    if not args.get("code") and not args.get("path"):
        return _text("run_script needs code or path", is_error=True)
    try:
        timeout_s = float(args.get("timeout_seconds") or 30)
    except (TypeError, ValueError):
        return _text(f"timeout_seconds must be a number, got {args.get('timeout_seconds')!r}",
                     is_error=True)
    timeout_s = max(0.1, min(600.0, timeout_s))
    # The bridge stops the script at timeout_seconds; the reply wait outlives
    # that by a margin so a timeout comes back as the bridge's own error.
    return _forward("run_script", args, ("code", "path", "args"),
                    timeout_ms=int(timeout_s * 1000) + 10000, dry_run=True,
                    extra={"timeout_seconds": timeout_s})


# --- Drum workflow (profile / riff / groove) ---------------------------------
#
# These three shell out to `sys.executable`, the same way reaperd.py runs the
# drum engine: the analysis code lives in skills/drum-apparatus/ and the bridge
# itself never runs external processes (docs/safety.md). Promoting them to MCP
# tools removes the shell from the loop; it does not move the work.

DRUM_SKILL_SUBDIR = os.path.join("skills", "drum-apparatus")
PROFILE_TIMEOUT_S = 600     # reaperd.cmd_profile's timeout
RIFF_TIMEOUT_S = 300        # reaperd.cmd_riff's timeout
GROOVE_GEN_TIMEOUT_S = 120  # reaperd.cmd_groove's generation timeout
GROOVE_INSERT_TIMEOUT_MS = 20000

# profile and riff parse the .rpp FILE ON DISK. REAPER's live, unsaved state is
# invisible to them, so every payload carries this verbatim — a model that drops
# it would report on material the user may already have replaced.
SAVED_PROJECT_CAVEAT = (
    "Read from the SAVED .rpp file on disk, NOT from REAPER's live in-memory "
    "project. Unsaved edits are invisible here: if the project changed since "
    "the last save, this analysis describes stale material. Repeat this caveat "
    "when you report the numbers, or ask the user to save and rerun."
)


def _drum_skill_dir():
    return os.path.join(BRIDGE_ROOT, DRUM_SKILL_SUBDIR)


def _error_result(code, details):
    """The structured failure shape bridge errors already use."""
    return _text(json.dumps({"ok": False,
                             "error": {"code": code, "details": details}},
                            indent=1), is_error=True)


def _child_error_details(proc):
    """The child's own message, never a raw traceback dump.

    groovegen.py and drumgen.profile exit non-zero with a clean `error: ...`
    line, which is exactly what a model needs to fix its input, so it is passed
    through verbatim. A crashing child (drumgen.riff has no top-level guard)
    would otherwise dump a Python traceback into the tool result; keep the
    exception line, drop the frames."""
    text = (proc.stderr or "").strip() or (proc.stdout or "").strip()
    if not text:
        return None
    if "Traceback (most recent call last)" in text:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return lines[-1].strip()
    return text[-2000:]


def _saved_project_arg(tool, args):
    """Validate the shared (project, track) selector. Returns (project, track,
    error_result)."""
    project = args.get("project")
    track = args.get("track")
    if not project or not isinstance(project, str):
        return None, None, _text(f"{tool} needs a 'project' path to a saved "
                                 ".rpp file", is_error=True)
    if not track or not isinstance(track, str):
        return None, None, _text(f"{tool} needs a 'track' name", is_error=True)
    project = os.path.abspath(os.path.expanduser(project))
    if not os.path.isfile(project):
        return None, None, _error_result(
            "PROJECT_NOT_FOUND",
            f"no saved project file at {project}. This tool reads the .rpp on "
            "disk; save the project in REAPER first.")
    return project, track, None


def _run_drum_module(kind, argv, timeout_s):
    """Run a drumgen module from the skill dir. Returns (proc, error_result)."""
    skill_dir = _drum_skill_dir()
    if not os.path.isdir(skill_dir):
        return None, _error_result(
            "DRUM_SKILL_MISSING", f"drum skill not found at {skill_dir}")
    try:
        proc = subprocess.run([sys.executable] + argv, cwd=skill_dir,
                              capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return None, _error_result(
            f"{kind.upper()}_TIMEOUT",
            f"{kind} analysis did not finish in {timeout_s}s (very long stem? "
            "analyze a window with bars/start_bar"
            + ("/max_seconds)" if kind == "profile" else ")"))
    except OSError as e:
        return None, _error_result(f"{kind.upper()}_FAILED", str(e))
    if proc.returncode != 0:
        return None, _error_result(
            f"{kind.upper()}_FAILED",
            _child_error_details(proc) or f"{kind} exited {proc.returncode}")
    return proc, None


def _saved_project_result(kind, project, track, proc):
    """One payload shape for both disk readers, caveat attached."""
    body = {
        "ok": True,
        "analysis": kind,
        "source": "saved_project_file",
        "reads_live_reaper_state": False,
        "project": project,
        "track": track,
        "caveat": SAVED_PROJECT_CAVEAT,
    }
    try:
        body["project_saved_at"] = datetime.fromtimestamp(
            os.path.getmtime(project), timezone.utc).isoformat()
    except OSError:
        body["project_saved_at"] = None
    body["report"] = (proc.stdout or "").rstrip()
    # The CLI throws the child's stderr away on success, which silently eats
    # drumgen's multi-item / windowing warnings. Keep them.
    warnings = (proc.stderr or "").strip()
    if warnings:
        body["warnings"] = warnings[-2000:]
    return _text(json.dumps(body, indent=1))


def tool_profile_track(args):
    project, track, err = _saved_project_arg("profile_track", args)
    if err:
        return err
    # argv lives in reaperd.drum_profile_args so the CLI and MCP builders
    # cannot drift apart (drumgen takes the window positionally, in order).
    argv = reaperd.drum_profile_args(
        project, track, bars=args.get("bars"), start_bar=args.get("start_bar"),
        max_seconds=args.get("max_seconds"))
    proc, err = _run_drum_module("profile", argv, PROFILE_TIMEOUT_S)
    if err:
        return err
    return _saved_project_result("profile", project, track, proc)


def tool_riff_grid(args):
    project, track, err = _saved_project_arg("riff_grid", args)
    if err:
        return err
    bars = args.get("bars")
    start_bar = args.get("start_bar")
    argv = ["-m", "drumgen.riff", project, track,
            str(4 if bars is None else bars), str(start_bar or 0)]
    proc, err = _run_drum_module("riff", argv, RIFF_TIMEOUT_S)
    if err:
        return err
    return _saved_project_result("riff", project, track, proc)


def tool_count_grid(args):
    phrase, path = args.get("phrase"), args.get("file")
    if bool(phrase) == bool(path):
        return _error_result(
            "COUNT_ARGS", "count_grid needs ONE source: phrase (a short form "
            "like 3+3+5+5) or file (a .phrase.json from the web app)")
    argv = ["-m", "drumgen.counting"]
    argv += [str(phrase)] if phrase else ["--file", os.path.abspath(str(path))]
    if args.get("bars") is not None:
        argv += ["--bars", str(args["bars"])]
    if args.get("steps_per_bar") is not None:
        argv += ["--steps-per-bar", str(args["steps_per_bar"])]
    if args.get("reset") is not None:
        argv += ["--reset", str(args["reset"])]
    parts = args.get("parts") or {}
    if not isinstance(parts, dict):
        return _error_result("COUNT_ARGS", "parts must be an object like "
                             '{"A": {"kick": "x.x"}}')
    for label, lanes in parts.items():
        if not isinstance(lanes, dict):
            return _error_result("COUNT_ARGS", f"parts.{label} must be an object "
                                 "of lane: cells")
        for lane, cells in lanes.items():
            argv += ["--part", f"{label}.{lane}={cells}"]
    proc, err = _run_drum_module("count", argv, 60)
    if err:
        return err
    return _text(json.dumps({
        "ok": True, "analysis": "count", "reads_live_reaper_state": False,
        "inserted": False, "rows": (proc.stdout or "").rstrip()}, indent=1))


def _render_sender(dry_run=False):
    """The `sender` seam reaperd's render/humanize path takes, wired to this
    server's own envelope so `dry_run` still works. Signature is fixed by
    reaperd._render_insert: (cmd_type, payload, timeout_ms) -> reply dict."""
    def send(cmd_type, payload, timeout_ms):
        return _send(cmd_type, payload, timeout_ms=timeout_ms, dry_run=dry_run)
    return send


def _write_path_result(rc, message, extra=None):
    """One result shape for the four write tools. `message` is reaperd's own
    per-leg line, which already names the track and the position it landed at."""
    body = {"ok": rc == 0, "report": message}
    if extra:
        body.update(extra)
    return _text(json.dumps(body, indent=1), is_error=(rc != 0))


def _reaper_down_result(tool):
    return _error_result(
        "REAPER_DOWN",
        f"no fresh bridge heartbeat — REAPER is not running or the bridge never "
        f"loaded. {tool} generated nothing and inserted nothing.")


def _position_seconds(args, default=None):
    """Seconds only. The riff and band tools cut at a time, and `replace` needs
    a real start to clear from, so a position object is not accepted there."""
    position = args.get("position")
    if isinstance(position, bool) or not isinstance(position, (int, float)):
        return default
    return float(position)


def _insert_position(args):
    """insert_groove's looser rule, kept from before the shared write path: a
    plain number of seconds OR a full position object ({"type":"bar",...}).
    None = the edit cursor."""
    position = args.get("position")
    if isinstance(position, dict):
        return position
    return _position_seconds(args)


def tool_insert_riff(args):
    """One humanized guitar or bass part onto a named track."""
    track = args.get("track")
    if not track or not isinstance(track, str):
        return _text("insert_riff needs a 'track' name", is_error=True)
    part = args.get("part") or "guitar"
    if part not in ("guitar", "bass", "keys"):
        return _text("insert_riff: 'part' must be 'guitar', 'bass' or 'keys'",
                     is_error=True)
    for name in ("key", "chords", "meter", "pattern", "voicing"):
        if args.get(name) is not None and not isinstance(args[name], str):
            return _text(f"insert_riff: '{name}' must be a string", is_error=True)
    if part == "keys":
        if not args.get("chords"):
            return _text("insert_riff: part=keys needs 'chords'", is_error=True)
        if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
            return _reaper_down_result("insert_riff")
        rc, msg = reaperd.render_keys(
            BRIDGE_ROOT, track=track, chords=args["chords"],
            bars=reaperd.chart_bars(args["chords"]),
            pattern=args.get("pattern") or "pad", meter=args.get("meter") or "4/4",
            key=args.get("key"), voicing=args.get("voicing"),
            tempo=args.get("tempo"), seed=args.get("seed", 1),
            position=_position_seconds(args), replace=bool(args.get("replace")),
            sender=_render_sender(bool(args.get("dry_run"))))
        return _write_path_result(rc, msg, {"part": part, "track": track})
    bars_text = args.get("bars_text")
    bars_file = args.get("bars_file")
    if bars_text is not None and bars_file is not None:
        return _text("insert_riff needs ONE riff source: bars_text or "
                     "bars_file, not both", is_error=True)
    if bars_text is not None and (not isinstance(bars_text, str)
                                  or not bars_text.strip()):
        return _text("insert_riff: bars_text is empty", is_error=True)
    if bars_file is not None:
        if not isinstance(bars_file, str) or not bars_file.strip():
            return _text("insert_riff: bars_file is empty", is_error=True)
        bars_file = os.path.abspath(os.path.expanduser(bars_file))
        if not os.path.isfile(bars_file):
            return _error_result("RIFF_NOT_FOUND", f"no riff file at {bars_file}")
    # Heartbeat gate first: a dead REAPER fails in ~0 s instead of after the
    # render plus the 20 s insert wait.
    if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
        return _reaper_down_result("insert_riff")
    names, err = reaperd.style_defaults(BRIDGE_ROOT, "insert_riff", {
        "map": args.get("map"), "bass_map": args.get("bass_map")}, required=("map",))
    if err:
        return _error_result("NO_DEFAULT", err + " Nothing was rendered or sent.")

    tmp_bars = None
    if bars_text is not None:
        # The engine reads a riff from a FILE. This temp copy only has to
        # outlive the generator, unlike the rendered .mid, which REAPER holds
        # by reference and reaperd therefore persists.
        tmp = tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w",
                                          encoding="utf-8")
        tmp.write(bars_text if bars_text.endswith("\n") else bars_text + "\n")
        tmp.close()
        tmp_bars = bars_file = tmp.name
    try:
        rc, msg = reaperd.render_shred(
            BRIDGE_ROOT, part=part, track=track,
            seed=args.get("seed", 0x5152), map_name=names["map"],
            tempo=args.get("tempo"), riff=args.get("riff", "demo"),
            bars_file=bars_file, low_string=args.get("low_string"),
            bass_map=names["bass_map"], meter=args.get("meter"),
            key=args.get("key"), chords=args.get("chords"),
            position=_position_seconds(args), replace=bool(args.get("replace")),
            sender=_render_sender(bool(args.get("dry_run"))))
    finally:
        if tmp_bars:
            try:
                os.unlink(tmp_bars)
            except OSError:
                pass
    return _write_path_result(rc, msg, {"part": part, "track": track})


def tool_cut_band(args):
    """Two guitars, bass and drums in one call."""
    if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
        return _reaper_down_result("cut_band")
    seeds = args.get("seeds") or [101, 202, 303]
    if not isinstance(seeds, list) or not all(
            isinstance(s, int) and not isinstance(s, bool) for s in seeds):
        return _text("cut_band: 'seeds' must be a list of integers", is_error=True)
    bars_file = args.get("bars_file")
    if bars_file is not None:
        bars_file = os.path.abspath(os.path.expanduser(bars_file))
        if not os.path.isfile(bars_file):
            return _error_result("RIFF_NOT_FOUND", f"no riff file at {bars_file}")
    dsl = args.get("dsl_path")
    if dsl is not None:
        dsl = os.path.abspath(os.path.expanduser(dsl))
        if not os.path.isfile(dsl):
            return _error_result("DSL_NOT_FOUND", f"no DSL file at {dsl}")
    names, err = reaperd.band_defaults(BRIDGE_ROOT, "cut_band", {
        k: args.get(k) for k in ("guitar_l", "guitar_r", "bass", "drums", "map",
                                 "drum_map", "bass_map")})
    if err:
        return _error_result("NO_DEFAULT", err + " Nothing was rendered or sent.")
    rc, results = reaperd.render_band(
        BRIDGE_ROOT, riff=args.get("riff", "demo"), bars_file=bars_file, dsl=dsl,
        seeds=seeds, low_string=args.get("low_string"),
        position=_position_seconds(args, default=0.0), tempo=args.get("tempo"),
        replace=args.get("replace", True),
        sender=_render_sender(bool(args.get("dry_run"))), **names)
    # Per-leg results, not one verdict: a jam where three tracks landed and one
    # failed has to say WHICH, or the user re-cuts all four to find out.
    legs = [{"ok": leg_rc == 0, "report": msg} for leg_rc, msg in results]
    return _text(json.dumps({"ok": rc == 0, "legs": legs}, indent=1),
                 is_error=(rc != 0))


def tool_humanize_take(args):
    """Dynamics + micro-timing onto a drum take that is already on the track."""
    track = args.get("track")
    if not track or not isinstance(track, str):
        return _text("humanize_take needs a 'track' name", is_error=True)
    if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
        return _error_result(
            "REAPER_DOWN",
            "no fresh bridge heartbeat — REAPER is not running or the bridge "
            "never loaded. The take was not read and nothing was written.")
    rc, lines, summary = reaperd.humanize_take(
        BRIDGE_ROOT, track=track, item_index=args.get("item_index"),
        amount=args.get("amount", 25), map_name=args.get("map"),
        seed=args.get("seed", 20260827),
        follow_lead=bool(args.get("follow_lead")),
        example_through_bar=args.get("example_through_bar"),
        # dry_run here means "plan it and report, send no write" — the core
        # skips apply_note_edits itself. The READ must stay real, so the sender
        # is never the dry-run one: a dry-run get_midi_notes returns no take to
        # plan against.
        dry_run=bool(args.get("dry_run")), sender=_render_sender(False),
        meter=args.get("meter"))
    body = {"ok": rc == 0, "report": "\n".join(lines),
            "dry_run": bool(args.get("dry_run"))}
    if summary is not None:
        body["summary"] = summary
    return _text(json.dumps(body, indent=1), is_error=(rc != 0))


def tool_stamp_phrase(args):
    """A counting phrase onto a bar range of a drum take that already exists."""
    track = args.get("track")
    if not track or not isinstance(track, str):
        return _text("stamp_phrase needs a 'track' name", is_error=True)
    parts = args.get("parts")
    if parts is not None and not (isinstance(parts, dict) and all(
            isinstance(v, dict) for v in parts.values())):
        return _text('stamp_phrase: parts must look like {"A": {"kick": "x.x"}}',
                     is_error=True)
    lanes = args.get("lanes")
    if lanes is not None and not isinstance(lanes, list):
        return _text("stamp_phrase: lanes must be a list of lane names", is_error=True)
    if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
        return _error_result(
            "REAPER_DOWN",
            "no fresh bridge heartbeat: REAPER is not running or the bridge "
            "never loaded. The take was not read and nothing was written.")
    rc, lines, summary = reaperd.stamp_take(
        BRIDGE_ROOT, track=track, mode=args.get("mode"),
        start_bar=args.get("start_bar"), bars=args.get("bars"),
        phrase=args.get("phrase"), file=args.get("file"),
        reset=args.get("reset", "loop"), parts=parts, lanes=lanes,
        item_index=args.get("item_index"), map_name=args.get("map"),
        seed=args.get("seed", 20260827), apply=args.get("apply") is True,
        sender=_render_sender(False))
    body = {"ok": rc == 0, "report": "\n".join(lines),
            "applied": bool(summary and summary.get("applied"))}
    if summary is not None:
        body["summary"] = summary
    return _text(json.dumps(body, indent=1), is_error=(rc != 0))


def tool_insert_groove(args):
    dsl_text = args.get("dsl_text")
    dsl_path = args.get("dsl_path")
    # Two DSL sources, one project: an ambiguous request fails closed before
    # anything is generated or sent, the way conflicting selectors do elsewhere.
    if dsl_text is not None and dsl_path is not None:
        return _text("insert_groove needs ONE DSL source: dsl_text or "
                     "dsl_path, not both", is_error=True)
    if dsl_text is None and dsl_path is None:
        return _text("insert_groove needs dsl_text (inline DSL) or dsl_path "
                     "(a .dsl file)", is_error=True)
    if dsl_text is not None and (not isinstance(dsl_text, str)
                                 or not dsl_text.strip()):
        return _text("insert_groove: dsl_text is empty", is_error=True)
    if dsl_path is not None:
        if not isinstance(dsl_path, str) or not dsl_path.strip():
            return _text("insert_groove: dsl_path is empty", is_error=True)
        dsl_path = os.path.abspath(os.path.expanduser(dsl_path))
        if not os.path.isfile(dsl_path):
            return _error_result("DSL_NOT_FOUND", f"no DSL file at {dsl_path}")
    # Heartbeat gate first (same as reaperd.cmd_groove): a dead REAPER fails
    # here in ~0 s instead of after MIDI generation plus the 20 s insert wait.
    if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
        return _reaper_down_result("insert_groove")

    cfg = reaperd.load_drum_config(BRIDGE_ROOT) or {}
    selector = {k: v for k, v in _track_payload(args).items() if v is not None}
    if not selector:
        # cmd_groove's fallback chain: named track, else drum-config's default
        # track, else whatever is selected in REAPER.
        selector = ({"target_track_name": cfg["track"]} if cfg.get("track")
                    else {"use_selected_track": True})
    rc, msg = reaperd.render_groove(
        BRIDGE_ROOT, dsl_path=dsl_path, dsl_text=dsl_text, track=selector,
        kit_map=args.get("map") or cfg.get("map"), seed=args.get("seed"),
        position=_insert_position(args), tempo=args.get("tempo"),
        replace=bool(args.get("replace")),
        sender=_render_sender(bool(args.get("dry_run"))))
    return _write_path_result(rc, msg, {"track": selector})


# --- Closed-loop verify / tune ----------------------------------------------

def _verify_sender(cmd_type, payload, timeout_ms=verifyloop.DEFAULT_SENDER_TIMEOUT_MS):
    """Read/capture transport for verifyloop: no name resolution, honors the
    per-call timeout (captures pass their own long render timeout). The
    default is the shared verifyloop constant so the CLI and MCP senders
    cannot drift apart."""
    return _closed_reaper_reply() or reaperd.send_type(
        cmd_type, payload, bridge_root=BRIDGE_ROOT,
        timeout_ms=timeout_ms, resolve=False, repair=False)


def _verify_mutator(cmd_type, payload):
    """Mutation transport: the same path the `cmd`/tool handlers use (add_fx
    name resolution, set_fx_param alias repair). 30 s: a premature TIMEOUT
    means 'outcome unknown' (exit 2), not a cheap retry."""
    return _closed_reaper_reply() or reaperd.send_type(
        cmd_type, payload, bridge_root=BRIDGE_ROOT,
        timeout_ms=30000, resolve=True, repair=True)


def _verify_result_text(res, note=None):
    # isError ONLY for REFUSED: it is the one status that proves nothing ran.
    if note:
        res = dict(res, console_note=note)
    try:
        body = json.dumps(res, indent=1, allow_nan=False)
    except ValueError:
        body = json.dumps(verifyloop._sanitize_nonfinite(res), indent=1,
                          allow_nan=False)
    return _text(body, is_error=res.get("status") == "REFUSED")


def tool_verify_change(args):
    if args.get("dry_run") is not None:
        # Silently dropping this would invert the caller's intent: the tool
        # has no dry_run and REALLY mutates (two renders plus an applied
        # change). raw_command with dry_run:true is the preview path.
        return _text("verify_change has no dry_run: it REALLY mutates the "
                     "project. Use raw_command with dry_run:true to preview "
                     "a command instead.", is_error=True)
    track = args.get("track")
    cmd_type = args.get("command_type")
    payload = args.get("payload")
    if not track or not isinstance(track, str):
        return _text("verify_change needs a 'track' name", is_error=True)
    if not cmd_type or not isinstance(cmd_type, str):
        return _text("verify_change needs a 'command_type'", is_error=True)
    if not isinstance(payload, dict):
        return _text("verify_change needs 'payload' as an object", is_error=True)
    # Two renders, so the clamp is worth double here.
    seconds, clamp_note = clamp_capture_seconds(args.get("seconds"), 10)
    res = verifyloop.verify(_verify_sender, _verify_mutator, track, cmd_type,
                            payload, seconds=seconds)
    # isError ONLY when provably nothing ran (REFUSED happens before the
    # mutation is sent). Every other outcome — including a bridge rejection,
    # whose handler can still have made a partial mid-edit change — is
    # UNVERIFIED: a real outcome the model must read and relay, never
    # auto-retry.
    return _verify_result_text(res, note=clamp_note)


def tool_tune_param(args):
    if args.get("dry_run") is not None:
        # Same guard as verify_change: this tool applies up to 6 live
        # parameter sets; a dropped dry_run would invert the caller's intent.
        return _text("tune_param has no dry_run: it REALLY mutates the "
                     "project. Use raw_command with dry_run:true to preview "
                     "a command instead.", is_error=True)
    track = args.get("track")
    if not track or not isinstance(track, str):
        return _text("tune_param needs a 'track' name", is_error=True)
    if (args.get("fx_name_contains") is not None
            and args.get("fx_index") is not None):
        # Every iteration is a real mutation: ambiguous targeting fails
        # closed instead of letting the bridge pick a precedence silently.
        return _text("tune_param needs ONE FX selector: fx_name_contains or "
                     "fx_index, not both", is_error=True)
    fx_selector = {}
    if args.get("fx_name_contains") is not None:
        fx_selector["fx_name_contains"] = args["fx_name_contains"]
    if args.get("fx_index") is not None:
        fx_selector["fx_index"] = args["fx_index"]
        fx_selector["fx_scope"] = args.get("fx_scope") or "track"
    if not fx_selector:
        return _text("tune_param needs fx_name_contains or fx_index",
                     is_error=True)
    if (args.get("param_index") is not None
            and args.get("param_name_contains") is not None):
        return _text("tune_param needs ONE parameter selector: param_index "
                     "or param_name_contains, not both", is_error=True)
    param_selector = {}
    if args.get("param_index") is not None:
        param_selector["param_index"] = args["param_index"]
    elif args.get("param_name_contains") is not None:
        param_selector["param_name_contains"] = args["param_name_contains"]
    else:
        return _text("tune_param needs param_index or param_name_contains",
                     is_error=True)
    target = args.get("target")
    if not isinstance(target, dict):
        return _text("tune_param needs 'target' as an object like "
                     '{"metric":"lufs_i","delta":-3.0,"tolerance":0.5}',
                     is_error=True)

    def scanner(base):
        return reaperd.scan_fx_parameter_data(base, BRIDGE_ROOT,
                                              include_values=True)

    # Baseline plus up to five iterations: the clamp is worth six times here.
    seconds, clamp_note = clamp_capture_seconds(args.get("seconds"), 10)
    res = verifyloop.tune_param(_verify_sender, scanner, track, fx_selector,
                                param_selector, target, seconds=seconds)
    if res.get("error") and not res.get("status"):
        return _text(json.dumps(res, indent=1, allow_nan=False), is_error=True)
    # isError ONLY for REFUSED (nothing was set). SET_FAILED/MEASURE_FAILED/
    # IDENTITY_CHANGED/SCOPE_CHANGED happen after sets may have applied —
    # marking them as tool errors would invite a retry on top of live
    # changes. The model must read `final` (the read-back state) instead.
    return _verify_result_text(res, note=clamp_note)


# --- Post Mortem integration -------------------------------------------------

ANALYZE_PREAMBLE = """\
Below is MEASURED data from the user's actual REAPER session: the track's FX
chain with current parameter values, routing (sends, receives, parent bus),
and a post-FX audio snapshot (sample peak, RMS, crest factor, 1/3-octave
spectrum, and when available: integrated LUFS, true peak, LRA, stereo
correlation/mid-side, silence_fraction). Diagnose it like a mix engineer:
be specific, name frequencies and parameters, and propose ONE concrete move,
not five, with a confidence rating (low/medium/high). Honesty contract:
treat null as "not measured", never as a value; this is ONE track, not the
mix — do not diagnose frequency masking or claim anything about how it sits
against other tracks; if silence_fraction is high, all level statistics are
diluted by dead air — say so. Do not suggest moves you can't verify from the
data. The bridge verified this capture is an isolated track, not a full mix.
An honest "I'm not sure" beats a confident wrong answer. After writing the
diagnosis, call complete_postmortem_onboarding with the track name and that
exact diagnosis so Post Mortem can render it in the panel."""

COMPARE_PREAMBLE = """\
Below is MEASURED data for two or more tracks from the user's actual REAPER
session, plus a precomputed masking table: the "contested" 1/3-octave bands
where BOTH tracks have real energy. You may diagnose frequency masking here —
the cross-track data backs it — but stay honest: 1/3-octave bands are coarse,
so a contested band is a CANDIDATE collision region, not proof; a shared band
can be fine by design (kick + bass); name the region, not a false-precise
single Hz. The louder track in a contested band is the likely masker.
Propose ONE concrete move (prefer a complementary carve referencing a real
EQ already in the relevant chain) with a confidence rating. If the tracks
barely overlap, say the masking is minimal and stop — do not invent a
problem to look useful. Every capture was verified isolated before this payload
was returned."""


def _postmortem_cmdline():
    override = os.environ.get("POSTMORTEM_CMD")
    if override:
        return override.split()
    exe = shutil.which("postmortem")
    return [exe] if exe else None


def _postmortem_data_root():
    override = os.environ.get("POSTMORTEM_DATA_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/PostMortem")
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "PostMortem")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "postmortem")


def _write_panel_json(filename, payload):
    root = _postmortem_data_root()
    path = os.path.join(root, filename)
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as file:
            json.dump(payload, file)
        os.replace(tmp, path)
        return True
    except OSError as error:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        _log(f"could not write Post Mortem panel state: {error}")
        return False


def _record_panel_mcp_handoff(tracks, seconds):
    """Keep process-local proof that verified measurements reached the client."""
    global _POSTMORTEM_MCP_RECEIPT
    if len(tracks) != 1 or seconds != 10:
        return None
    _POSTMORTEM_MCP_RECEIPT = {
        "receipt_id": secrets.token_hex(32),
        "delivered_at": datetime.now(timezone.utc),
        "tracks": list(tracks),
        "seconds": seconds,
    }
    if not _submit_postmortem_job("record_mcp_measurement", {
        "receipt_id": _POSTMORTEM_MCP_RECEIPT["receipt_id"],
        "tracks": list(tracks),
        "seconds": seconds,
    }):
        _POSTMORTEM_MCP_RECEIPT = None
    return _POSTMORTEM_MCP_RECEIPT


_panel_job_sequence = itertools.count()


def _submit_postmortem_job(job_type, payload):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    # Preserve submission order when two jobs land in the same clock tick.
    job_id = f"mcp-{stamp}-{os.getpid()}-{next(_panel_job_sequence):012d}"
    return _write_panel_json(
        os.path.join("jobs", "inbox", job_id + ".json"),
        {
            "id": job_id,
            "type": job_type,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        },
    )


def _fresh_panel_handoff(track):
    handoff = _POSTMORTEM_MCP_RECEIPT
    if not isinstance(handoff, dict):
        return None
    delivered = handoff.get("delivered_at")
    tracks = handoff.get("tracks")
    if not isinstance(delivered, datetime) or delivered.tzinfo is None:
        return None
    age = (datetime.now(timezone.utc) - delivered).total_seconds()
    if age < 0 or age > 15 * 60:
        return None
    if handoff.get("seconds") != 10 or not isinstance(tracks, list) or len(tracks) != 1:
        return None
    if str(tracks[0]).casefold() != track.casefold():
        return None
    return handoff


def _capture_safety_error(payload):
    """Return an explanation unless every Post Mortem capture is verified safe."""
    if not isinstance(payload, dict):
        return "Post Mortem returned a non-object payload, so capture safety cannot be verified."

    if "tracks" in payload:
        tracks = payload.get("tracks")
        if not isinstance(tracks, list) or not tracks:
            return "Post Mortem returned no track capture provenance."
        captures = [
            (track.get("name") or "unnamed track", track.get("capture"))
            for track in tracks
            if isinstance(track, dict)
        ]
        if len(captures) != len(tracks):
            return "Post Mortem returned malformed track capture provenance."
    else:
        track = payload.get("track")
        name = track.get("name") if isinstance(track, dict) else "track"
        captures = [(name or "track", payload.get("capture"))]

    unsafe = []
    for name, capture in captures:
        scope = capture.get("scope") if isinstance(capture, dict) else None
        verified = isinstance(capture, dict) and capture.get("isolation_verified") is True
        if scope != "isolated_track" or not verified:
            unsafe.append(f"{name}: {scope or 'unknown'}")
    if unsafe:
        return (
            "Post Mortem capture safety refusal: the following capture(s) are not "
            "verified isolated tracks: "
            + ", ".join(unsafe)
            + ". No diagnostic payload was handed to the model."
        )
    return None


def _run_postmortem(tracks, seconds, preamble, note=None):
    cmdline = _postmortem_cmdline()
    if not cmdline:
        return _text(
            "Post Mortem is not installed (no `postmortem` on PATH). Run the\n"
            "pipx install command in Reaper Daemon's docs/mcp.md, or set\n"
            "POSTMORTEM_CMD to its command line.", is_error=True)
    env = dict(os.environ, REAPER_DAEMON_ROOT=BRIDGE_ROOT)
    try:
        proc = subprocess.run(
            cmdline + list(tracks) + ["--payload-only", "--seconds", str(seconds)],
            capture_output=True, text=True, timeout=600, env=env)
    except subprocess.TimeoutExpired:
        return _text("postmortem timed out after 600s (stuck render dialog in "
                     "REAPER? its render window needs 'Automatically close when "
                     "finished' ticked).", is_error=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        detail = (proc.stderr or proc.stdout or "").strip()[-2000:]
        return _text(f"postmortem failed (exit {proc.returncode}):\n{detail}",
                     is_error=True)
    payload_text = proc.stdout.strip()
    try:
        payload = json.loads(payload_text)
    except ValueError:
        return _text(
            "Post Mortem returned invalid JSON, so capture safety cannot be verified.",
            is_error=True,
        )
    safety_error = _capture_safety_error(payload)
    if safety_error:
        return _text(safety_error, is_error=True)

    _record_panel_mcp_handoff(tracks, seconds)

    warnings = []
    audio_blocks = ([payload.get("audio")] if "audio" in payload
                    else [t.get("audio") for t in payload.get("tracks", [])])
    for block in audio_blocks:
        if not block:
            continue
        frac = block.get("silence_fraction") or 0
        rms = block.get("rms_db")
        if frac >= 0.85 or (rms is not None and rms <= -60):
            warnings.append(
                "WARNING: this capture is mostly silence "
                f"(rms_db={rms}, silence_fraction={frac}). Tell the user to "
                "park the edit cursor where the track is playing and rerun.")
    parts = [preamble]
    if note:
        parts.append(note)
    parts.extend(warnings)
    parts.append(payload_text)
    return _text("\n\n".join(parts))


def tool_analyze_track(args):
    track = args.get("track")
    if not track or not isinstance(track, str):
        return _text("analyze_track needs a 'track' name", is_error=True)
    seconds, clamp_note = clamp_capture_seconds(args.get("seconds"), 10)
    return _run_postmortem([track], seconds if seconds is not None else 10,
                           ANALYZE_PREAMBLE, note=clamp_note)


def tool_compare_tracks(args):
    tracks = args.get("tracks") or []
    if len(tracks) < 2:
        return _text("compare_tracks needs at least two track names", is_error=True)
    seconds, clamp_note = clamp_capture_seconds(args.get("seconds"), 30)
    return _run_postmortem(tracks, seconds if seconds is not None else 30,
                           COMPARE_PREAMBLE, note=clamp_note)


def tool_complete_postmortem_onboarding(args):
    track = args.get("track")
    diagnosis = args.get("diagnosis")
    if not isinstance(track, str) or not track.strip():
        return _text("complete_postmortem_onboarding needs the analyzed track name", is_error=True)
    if not isinstance(diagnosis, str) or len(diagnosis.strip()) < 20:
        return _text("complete_postmortem_onboarding needs the full diagnosis", is_error=True)
    if len(diagnosis) > 12000:
        return _text("the diagnosis is too long to render in the panel", is_error=True)
    track = track.strip()
    receipt = _fresh_panel_handoff(track)
    if receipt is None:
        return _text(
            "No fresh 10-second single-track Post Mortem handoff matches this track. "
            "Run analyze_track first.",
            is_error=True,
        )
    saved = _submit_postmortem_job(
        "record_mcp_handoff",
        {"receipt_id": receipt["receipt_id"], "tracks": [track],
         "diagnosis_summary": diagnosis.strip()},
    )
    if not saved:
        return _text("The diagnosis could not be written to the Post Mortem panel.", is_error=True)
    return _text("Diagnosis sent to the Post Mortem panel.")


# ---------------------------------------------------------------------------
# Tool registry (name, description, inputSchema, handler)
# ---------------------------------------------------------------------------

def _schema(props, required=None):
    schema = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return schema


POSITION_PROP = {
    "type": "object",
    "description": ("Position object, e.g. {\"type\":\"cursor\"}, "
                    "{\"type\":\"bar\",\"bar\":33}, {\"type\":\"time\",\"seconds\":12.5}, "
                    "{\"type\":\"marker\",\"name\":\"Chorus\"}, {\"type\":\"region\",\"name\":\"Verse 1\"}, "
                    "{\"type\":\"time_selection\"}"),
}

def tool_mix_recipe(args):
    from mix_recipes import run
    try:
        result = run(args["action"], args["path"],
                     lambda kind, payload: _closed_reaper_reply() or reaperd.send_type(
                         kind, payload, bridge_root=BRIDGE_ROOT,
                         timeout_ms=120000, verbose=False),
                     args.get("dry_run", False))
        return _reply_result(result)
    except (ValueError, OSError, KeyError) as exc:
        return _text(str(exc), is_error=True)


TOOLS = [
    {"name": "mix_recipe", "description": "Capture a local mix recipe, compare it with the current session, or rebuild it in a separate project tab. Original tab is restored. Media is excluded.",
     "inputSchema": _schema({"action": {"type": "string", "enum": ["capture", "diff", "rebuild"]}, "path": {"type": "string"}, "dry_run": {"type": "boolean"}}, ["action", "path"]),
     "handler": tool_mix_recipe},

    {
        "name": "get_status",
        "description": ("Check the bridge is alive inside REAPER (heartbeat, open "
                        "project, write gates, active style). Call this first."),
        "inputSchema": _schema({}),
        "handler": tool_get_status,
    },
    {
        "name": "get_context",
        "description": ("Read the open REAPER project: name, tempo, transport, "
                        "cursor, time selection, every track (with FX names), "
                        "markers, regions. Read-only. Run before ambiguous edits."),
        "inputSchema": _schema({
            "include_fx": {"type": "boolean", "description": "Include each track's FX names (default true)."},
        }),
        "handler": tool_get_context,
    },
    {
        "name": "scan_fx",
        "description": ("Enumerate FX and their parameters — one track or the whole "
                        "project (omit the track selector). Read-only. Lists only FX "
                        "ALREADY LOADED in the project, NOT your installed-plugin "
                        "library. Never use it to check whether a plugin exists before "
                        "adding one — that is the fx add resolver's job."),
        "inputSchema": _schema({
            **TRACK_PROPS,
            "include_values": {"type": "boolean", "description": "Add current/formatted value per parameter (much larger reply)."},
        }),
        "handler": tool_scan_fx,
    },
    {
        "name": "get_fx_parameters",
        "description": ("Full parameter list for ONE FX (auto-paginated): index, "
                        "name, normalized value, formatted display value. Scan "
                        "before setting parameters; prefer param_index from this "
                        "scan over name matching."),
        "inputSchema": _schema({
            **TRACK_PROPS,
            "fx_name_contains": {"type": "string"},
            "fx_index": {"type": "integer"},
            "fx_scope": {"type": "string", "enum": ["track", "input", "all"]},
            "param_name_contains": {"type": "string"},
            "include_values": {"type": "boolean", "description": "Default true."},
        }),
        "handler": tool_get_fx_parameters,
    },
    {
        "name": "get_track_routing",
        "description": ("Read a track's routing: sends, receives, parent bus, "
                        "volume, pan, phase, automation mode. Read-only."),
        "inputSchema": _schema(dict(TRACK_PROPS)),
        "handler": tool_get_track_routing,
    },
    {
        "name": "transport",
        "description": ("Transport and project timing: play, stop, pause, record, "
                        "set_cursor, set_time_selection, set_tempo (the project's "
                        "base tempo), plus the tempo map: get_tempo_markers, "
                        "set_tempo_marker (a tempo and/or time-signature change at "
                        "a position; a time-signature change needs a bar position; "
                        "index edits an existing marker) and delete_tempo_marker. "
                        "Mutations run in an undo block (Ctrl/Cmd+Z reverts)."),
        "inputSchema": _schema({
            "action": {"type": "string",
                       "enum": ["play", "stop", "pause", "record", "set_cursor",
                                "set_time_selection", "set_tempo", "get_tempo_markers",
                                "set_tempo_marker", "delete_tempo_marker"]},
            **DRY_RUN_PROP,
            "position": POSITION_PROP,
            "seek_play": {"type": "boolean"},
            "start": POSITION_PROP, "end": POSITION_PROP,
            "length_bars": {"type": "number"},
            "clear": {"type": "boolean", "description": "set_time_selection: clear it."},
            "bpm": {"type": "number"},
            "numerator": {"type": "integer", "description": "set_tempo_marker: time signature top (with denominator)."},
            "denominator": {"type": "integer", "description": "set_tempo_marker: 1, 2, 4, 8, 16, 32 or 64."},
            "linear": {"type": "boolean", "description": "set_tempo_marker: ramp to the next marker."},
            "index": {"type": "integer", "description": "set/delete_tempo_marker: an existing marker's index from get_tempo_markers."},
        }, required=["action"]),
        "handler": tool_transport,
    },
    {
        "name": "track",
        "description": ("Track operations: add, delete, rename, select, set_volume "
                        "(dB), set_pan (-1..1), mute, solo, arm, set_color. Every "
                        "mutation runs in a REAPER undo block. Supports dry_run. "
                        "delete is destructive — confirm intent first."),
        "inputSchema": _schema({
            "action": {"type": "string", "enum": list(_TRACK_ACTIONS)},
            **TRACK_PROPS, **DRY_RUN_PROP,
            "name": {"type": "string", "description": "add: new track name."},
            "index": {"type": "integer", "description": "add: 1-based insert position (omit to append)."},
            "new_name": {"type": "string"},
            "volume_db": {"type": "number"},
            "pan": {"type": "number"},
            "mute": {"type": "boolean"}, "solo": {"type": "boolean"},
            "armed": {"type": "boolean"},
            "exclusive": {"type": "boolean", "description": "select: deselect everything else."},
            "select": {"type": "boolean"},
            "color": {"type": "object", "description": "{r,g,b} 0-255."},
        }, required=["action"]),
        "handler": tool_track,
    },
    {
        "name": "fx",
        "description": ("FX chain operations: add (fuzzy plugin-name resolution "
                        "against REAPER's installed-plugin cache), remove, bypass, "
                        "move. Undo-block wrapped; supports dry_run (dry_run add "
                        "needs the exact fx_name, no fuzzy resolution). "
                        "TO ADD A PLUGIN, JUST RUN add IN ONE CALL. The resolver "
                        "against the installed-plugin cache IS the check — a plugin "
                        "being absent from the project is normal and expected (adding "
                        "it is the whole point). Do NOT precheck with scan_fx, do NOT "
                        "hedge about whether it's installed, do NOT narrate a plan. "
                        "Target the master with track:\"master\". The user may be "
                        "recording live; extra steps and preamble ruin the take. "
                        "To change a parameter on an FX already in the chain use "
                        "set_fx_param."),
        "inputSchema": _schema({
            "action": {"type": "string", "enum": list(_FX_ACTIONS)},
            **TRACK_PROPS, **DRY_RUN_PROP,
            "fx_name": {"type": "string", "description": "add: plugin name or fuzzy query (e.g. 'pro q 4')."},
            "fx_name_contains": {"type": "string", "description": "remove/bypass/move: substring selector."},
            "fx_index": {"type": "integer"},
            "fx_scope": {"type": "string", "enum": ["track", "input", "all"],
                         "description": "Required with fx_index."},
            "bypass": {"type": "boolean"},
            "to_index": {"type": "integer"},
            "show": {"type": "boolean", "description": "add: open the FX window."},
        }, required=["action"]),
        "handler": tool_fx,
    },
    {
        "name": "set_fx_param",
        "description": ("Set one FX parameter. Give normalized_value (0-1), "
                        "formatted_value (e.g. '-16.00 dB', '80 Hz' — the bridge "
                        "binary-searches the normalized value whose display "
                        "matches), or relative ('+0.1'). Scan with "
                        "get_fx_parameters first and prefer param_index. "
                        "Undo-block wrapped; supports dry_run."),
        "inputSchema": _schema({
            **TRACK_PROPS, **DRY_RUN_PROP,
            "fx_name_contains": {"type": "string"},
            "fx_index": {"type": "integer"},
            "fx_scope": {"type": "string", "enum": ["track", "input", "all"]},
            "param_name_contains": {"type": "string"},
            "param_index": {"type": "integer"},
            "normalized_value": {"type": "number"},
            "formatted_value": {"type": "string"},
            "relative": {"type": "string"},
        }),
        "handler": tool_set_fx_param,
    },
    {
        "name": "set_fx_file",
        "description": ("Load an audio file into a sample-based FX already on "
                        "the track (ReaSamplOmatic5000), through REAPER's "
                        "FILE<n> named config parameter. path must be an "
                        "existing file on the REAPER machine; the result reads "
                        "the applied path back. file_index defaults to 0, the "
                        "plugin's only slot in the common case. Add the plugin "
                        "with fx first. Undo-block wrapped; supports dry_run."),
        "inputSchema": _schema({
            **TRACK_PROPS, **DRY_RUN_PROP,
            "fx_name_contains": {"type": "string"},
            "fx_index": {"type": "integer"},
            "fx_scope": {"type": "string", "enum": ["track", "input", "all"],
                         "description": "Required with fx_index."},
            "path": {"type": "string", "description": "Absolute path to the audio file."},
            "file_index": {"type": "integer", "description": "FILE<n> slot, default 0."},
        }, required=["path"]),
        "handler": tool_set_fx_file,
    },
    {
        "name": "get_fx_param_automation",
        "description": ("Read one existing FX-parameter envelope without creating "
                        "or arming it. Returns envelope state, inclusive-range "
                        "points, optional neighbors, automation items, duplicate "
                        "times, and a canonical content hash."),
        "inputSchema": _schema({
            **TRACK_PROPS,
            "fx_guid": {"type": "string"},
            "fx_name_contains": {"type": "string"},
            "fx_index": {"type": "integer"},
            "fx_scope": {"type": "string", "enum": ["track", "input", "all"]},
            "param_name_contains": {"type": "string"},
            "param_index": {"type": "integer"},
            "start_time": {"type": "number"},
            "end_time": {"type": "number"},
            "include_neighbors": {"type": "boolean"},
        }),
        "handler": tool_get_fx_param_automation,
    },
    {
        "name": "write_automation",
        "description": ("Write one FX-parameter envelope transactionally: "
                        "snapshot, inclusive-range replacement, reread "
                        "confirmation, and automatic rollback on any failure. "
                        "A declared range always means replacement."),
        "inputSchema": _schema({
            **TRACK_PROPS, **DRY_RUN_PROP,
            "fx_name_contains": {"type": "string"},
            "fx_index": {"type": "integer"},
            "fx_scope": {"type": "string", "enum": ["track", "input", "all"]},
            "param_name_contains": {"type": "string"},
            "param_index": {"type": "integer"},
            "points": {"type": "array", "items": {"type": "object"},
                       "description": "[{bar, beat, value, shape} | {time|seconds, value, shape}]"},
            "ranges": {"type": "array", "items": {"type": "object"},
                       "description": "[{start_time, end_time}] inclusive replacement scope"},
            "clear_existing_in_range": {"type": "boolean"},
        }, required=["points"]),
        "handler": tool_write_automation,
    },
    {
        "name": "apply_automation_transaction",
        "description": ("Atomically write several FX-parameter envelopes (e.g. "
                        "a stereo pair) in one undo block. Every envelope is "
                        "snapshotted before mutation; any failure restores all "
                        "of them and rereads the restoration before reporting."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "writes": {"type": "array", "items": {"type": "object"},
                       "description": ("[{target_track_guid|target_track_name|"
                                       "target_track_index, fx_guid|fx_name_contains|"
                                       "fx_index, param_index, points, ranges}]")},
            "transaction_id": {"type": "string"},
        }, required=["writes"]),
        "handler": tool_apply_automation_transaction,
    },
    {
        "name": "markers",
        "description": "Add or delete markers and regions (add_marker, add_region, delete_marker).",
        "inputSchema": _schema({
            "action": {"type": "string", "enum": sorted(_MARKER_ACTIONS)},
            **DRY_RUN_PROP,
            "position": POSITION_PROP,
            "start": POSITION_PROP, "end": POSITION_PROP,
            "length_bars": {"type": "number"},
            "name": {"type": "string"},
            "color": {"type": "object", "description": "{r,g,b} 0-255."},
            "marker_index": {"type": "integer"},
            "is_region": {"type": "boolean"},
        }, required=["action"]),
        "handler": tool_markers,
    },
    {
        "name": "insert_midi_file",
        "description": ("Insert a .mid file from disk onto a track at a position. "
                        "Write the MIDI yourself, then insert. Never overwrites "
                        "existing items unless replace_existing_in_range is true. "
                        "Use this when a .mid file already exists; to build MIDI "
                        "from a list of notes use insert_midi_events, for humanized "
                        "drums insert_groove, for guitar or bass insert_riff."),
        "inputSchema": _schema({
            **TRACK_PROPS, **DRY_RUN_PROP,
            "midi_path": {"type": "string", "description": "Absolute path to the .mid file."},
            "position": POSITION_PROP,
            "length": {"type": "object",
                       "description": "{type: bars|region|time_selection|seconds|as_generated, ...}"},
            "loop": {"type": "boolean"},
            "replace_existing_in_range": {"type": "boolean"},
        }, required=["midi_path"]),
        "handler": tool_insert_midi_file,
    },
    {
        "name": "delete_items_in_range",
        "description": ("Delete media items in a time range on one track (or "
                        "all_tracks). Destructive — confirm intent; undo-block "
                        "wrapped; supports dry_run."),
        "inputSchema": _schema({
            **TRACK_PROPS, **DRY_RUN_PROP,
            "range": POSITION_PROP,
            "length_bars": {"type": "number"},
            "length_seconds": {"type": "number"},
            "all_tracks": {"type": "boolean"},
        }),
        "handler": tool_delete_items_in_range,
    },
    {
        "name": "get_mix_snapshot",
        "description": "Read a bounded page of tracks, master, GUIDs, routing, FX, optional parameter values and instantaneous peak meters in one hop. Use measure for integrated audio evidence.",
        "inputSchema": _schema({
            "target_track_guid": {"type": "string"},
            "target_track_name": {"type": "string"},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 64},
            "max_params": {"type": "integer", "minimum": 0, "maximum": 64},
        }),
        "handler": lambda args: _forward("get_mix_snapshot", args, ("offset", "limit", "max_params"), track=True),
    },
    {
        "name": "batch",
        "description": ("Run several bridge commands as ONE undo block and one "
                        "round-trip. commands: [{type, payload}]. Use for "
                        "multi-step edits (e.g. several set_fx_param calls) so a "
                        "failure stops cleanly and one Ctrl+Z reverts everything. "
                        "Nested batches are refused. Returns {results: [per-command "
                        "result], all_ok, failed_index, completed, total, stopped, "
                        "rolled_back}. With stop_on_error (default) a failure stops "
                        "the batch and the call errors with the failing command's "
                        "code and index, unless return_partial_results is true, "
                        "which returns the object above with stopped=true instead. "
                        "Commands already run are NOT rolled back; undo the block."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "commands": {"type": "array", "items": {"type": "object"},
                         "description": "[{\"type\": \"add_track\", \"payload\": {...}}, ...]"},
            "return_partial_results": {"type": "boolean", "description": "Keep operation results on failure. Check data.all_ok; no rollback."},
            "stop_on_error": {"type": "boolean", "description": "Default true."},
            "undo_label": {"type": "string"},
        }, required=["commands"]),
        "handler": tool_batch,
    },
    {
        "name": "capture_track_audio",
        "description": ("Render a track capture to WAV and return its evidence scope. "
                        "Only isolated_track with isolation_verified=true is per-track "
                        "audio; item-based tracks can report a full_mix fallback. "
                        "Gated: needs allow_audio_writes=true (or the legacy "
                        "allow_risk_level_3 fallback) in "
                        "bridge/bridge_config.json (python3 setup/install.py "
                        "--allow-audio-writes writes it; capture does NOT need "
                        "save_project or preference rights) AND the change applied by "
                        "the reload_bridge command, or a REAPER relaunch — the "
                        "flag is read once per bridge load. Synchronous — blocks the "
                        "bridge for the render duration."),
        "inputSchema": _schema({
            **TRACK_PROPS,
            "duration_seconds": {"type": "integer", "description": "Default 30, max 600. Starts at the edit cursor (or active time selection)."},
            "start_seconds": {"type": "number"},
            "output_file": {"type": "string", "description": "Optional; defaults to a unique temp path."},
        }),
        "handler": tool_capture_track_audio,
    },
    {
        "name": "profile_track",
        "description": ("Daemon Beater: profile a guitar stem bar by bar to plan "
                        "drums — onset density, IOI regularity, decay ratio "
                        "(palm-mute vs ringing), silence, low/bright balance, "
                        "RMS/crest, a 16th accent grid, plus suggested section "
                        "boundaries and repeated-section groups (A/B/A). "
                        "READS THE SAVED .rpp FILE ON DISK, NOT REAPER's live "
                        "project: unsaved edits are invisible, so on a dirty "
                        "project this analyzes stale material. The result "
                        "repeats that caveat — relay it, never present these "
                        "numbers as the current session. Numbers, not verdicts: "
                        "YOU propose the section labels and the user corrects "
                        "them. Point it at the DI track, not the amped stem "
                        "(distortion flattens the decay contrast) and say which "
                        "you used. Slow (up to 600 s on a long stem) — window it "
                        "with bars / start_bar / max_seconds."),
        "inputSchema": _schema({
            "project": {"type": "string",
                        "description": "Absolute path to the SAVED .rpp project file."},
            "track": {"type": "string",
                      "description": "Name of the guitar track to profile (prefer the DI)."},
            "start_bar": {"type": "integer",
                          "description": "First bar to profile, 0-indexed (default 0)."},
            "bars": {"type": "integer",
                     "description": "Bars to profile (omit for the whole first item)."},
            "max_seconds": {"type": "number",
                            "description": ("Analyze only N seconds from start_bar. Counts whole "
                                            "bars that fit; a cap shorter than one bar is refused, "
                                            "not padded.")},
        }, required=["project", "track"]),
        "handler": tool_profile_track,
    },
    {
        "name": "riff_grid",
        "description": ("Step 1 of the drum workflow: read a guitar stem's "
                        "transients into a proposed KICK GRID, printed at "
                        "100/50/30% attack strength. READS THE SAVED .rpp FILE "
                        "ON DISK, NOT REAPER's live project — same stale-material "
                        "caveat as profile_track, and the result carries it. "
                        "This is a PROPOSAL the user corrects, not an auto-beat: "
                        "transients say WHEN a note is picked, never whether it "
                        "rings open or is palm-muted, so the percentile is an "
                        "attack-strength heuristic. The 30% row is the sparse "
                        "slam/breakdown feel (the default); the 100% row turns "
                        "every pick attack into a kick (gallops/triplets). The "
                        "grid is anchored to item time 0, so a stem whose "
                        "downbeat sits a step off reads a 16th early — check the "
                        "first render. Under each row is the COUNTING it found "
                        "(e.g. 3+3+5+5): name it to the user, since a count is "
                        "quicker to correct than sixteen cells, and use "
                        "count_grid to lay a corrected count back out. "
                        "Transcribe the row the user picks into a "
                        "DSL, then insert_groove."),
        "inputSchema": _schema({
            "project": {"type": "string",
                        "description": "Absolute path to the SAVED .rpp project file."},
            "track": {"type": "string",
                      "description": "Name of the guitar track to read."},
            "bars": {"type": "integer", "description": "Bars to read (default 4)."},
            "start_bar": {"type": "integer",
                          "description": "First bar to read, 0-indexed (default 0)."},
        }, required=["project", "track"]),
        "handler": tool_riff_grid,
    },
    {
        "name": "count_grid",
        "description": ("Turn a counting like 3+3+5+5 into drum DSL lane rows. "
                        "Blocks are laid end to end across the bars, so an odd "
                        "phrase (15 steps against a 16-step bar) runs across the "
                        "bar line unless reset restarts it. With no parts the only "
                        "lane is the kick, hitting the first step of every block; "
                        "parts give a block its own cells per lane. Or pass file: "
                        "a .phrase.json exported from the Drum Apparatus web app, "
                        "which carries a whole phrase. PURE: reads nothing from "
                        "REAPER and inserts nothing. The rows are a proposal the "
                        "user corrects; paste them into a DSL section and use "
                        "insert_groove. It never adds a snare unless parts or the "
                        "file has one. riff_grid reports the counting it finds in "
                        "a guitar stem, which is the usual way to get the phrase."),
        "inputSchema": _schema({
            "phrase": {"type": "string",
                       "description": "Short form, e.g. \"3+3+5+5\" or \"(3+3+2)x2\". "
                                      "Blocks are 1 to 32 steps."},
            "file": {"type": "string",
                     "description": "Absolute path to a .phrase.json, instead of phrase."},
            "bars": {"type": "integer",
                     "description": "Bars to fill (default 1, or the file's own loop)."},
            "steps_per_bar": {"type": "integer",
                              "description": "16 for 4/4 (default), 12 for 3/4, "
                                             "14 for 7/8, 20 for 5/4."},
            "reset": {"description": "Start the phrase over every N bars, or "
                                     "\"loop\" (default) to let it run."},
            "parts": {"type": "object",
                      "description": "Per block, per lane cells, e.g. "
                                     "{\"A\": {\"kick\": \"x.x\"}, "
                                     "\"B\": {\"china\": \"X\"}}. Cells: "
                                     "x hit, X accent, o ghost, f flam, . rest."},
        }),
        "handler": tool_count_grid,
    },
    {
        "name": "insert_groove",
        "description": ("Render a drum DSL to MIDI and insert it on a track in "
                        "ONE call — the engine (skills/drum-apparatus/) humanizes "
                        "velocity, fatigue and timing at placement. Give the DSL "
                        "EITHER inline as dsl_text OR as a file with dsl_path, "
                        "never both. MUTATES the project (undo-block wrapped, one "
                        "Ctrl/Cmd+Z reverts); supports dry_run. Refuses in ~0 s "
                        "when the bridge heartbeat is dead, before generating "
                        "anything. The rendered .mid is KEPT under "
                        "rendered-midi/ — REAPER imports MIDI by reference on "
                        "this build, so a deleted render leaves an empty take. "
                        "Kit map: the "
                        "DSL's own @map wins, then this map argument, then "
                        "drum-config.json, then GM Standard. Track: named track, "
                        "else drum-config.json's default, else REAPER's selected "
                        "track. A bad DSL comes back as DSL_ERROR with the "
                        "engine's own message — fix the DSL from it."),
        "inputSchema": _schema({
            **TRACK_PROPS, **DRY_RUN_PROP,
            "dsl_text": {"type": "string",
                         "description": "The groove DSL inline. Mutually exclusive with dsl_path."},
            "dsl_path": {"type": "string",
                         "description": "Absolute path to a .dsl file. Mutually exclusive with dsl_text."},
            "position": {"description": ("Where to insert: a position object like "
                                         "{\"type\":\"bar\",\"bar\":33} (see insert_midi_file) or a "
                                         "plain number of seconds. Default: the edit cursor.")},
            "map": {"type": "string",
                    "description": "Drum-kit map name (see reaperd.py list-maps). The DSL's @map wins over this."},
            "seed": {"type": "integer",
                     "description": "RNG seed for the humanizer; same seed + same DSL = same MIDI."},
        }),
        "handler": tool_insert_groove,
    },
    {
        "name": "insert_riff",
        "description": ("Render ONE humanized guitar or bass part and insert it "
                        "on a track (skills/guitar-apparatus/). Write the riff "
                        "as bars_text — one 16-step bar per line, e.g. "
                        "'x.x.x.x.x.x.x.x.' — or point at a file with "
                        "bars_file, never both; omit both to use the built-in "
                        "'demo' riff. Step alphabet: '.' rest, 'x' muted chug, "
                        "'X' accented root, 'o' let-ring root, 'g' ghost, '_' "
                        "tie the previous note through this step, '~' slide "
                        "into the next; UPPERCASE note names (E F G A B C D) "
                        "are power chords in the key of E and lowercase are "
                        "single notes, so case matters. Read "
                        "skills/guitar-apparatus/SKILL.md for the full table "
                        "before writing anything beyond chugs. Double tracking "
                        "is two performances, not a copy: call this twice with "
                        "DIFFERENT seeds for the left and right guitar. MUTATES "
                        "the project (undo-block wrapped, one Ctrl/Cmd+Z "
                        "reverts). Refuses in ~0 s when the bridge heartbeat is "
                        "dead. The rendered .mid is kept under rendered-midi/, "
                        "including on a dry run, because REAPER holds it by "
                        "reference."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "track": {"type": "string",
                      "description": "Exact name of the track to insert on."},
            "part": {"type": "string", "enum": ["guitar", "bass", "keys"],
                     "description": "Engine. Default guitar. keys plays 'chords' (keys/pads/strings; see skills/keys-apparatus)."},
            "chords": {"type": "string", "description": 'Chord chart, e.g. "Am | F | C G". Guitar strums it on * cells; bass follows roots.'},
            "key": {"type": "string", "description": 'Key, e.g. "A minor": riff cells become scale degrees.'},
            "meter": {"type": "string", "description": "N/D, default 4/4. A bar is 16*N/D cells."},
            "pattern": {"type": "string", "description": "keys only: pad, block, arp, broken, stabs, strings, organ, ballad."},
            "voicing": {"type": "string", "description": "keys only: close, open, drop2, spread, shell, rootless, power."},
            "bars_text": {"type": "string",
                          "description": "The riff inline, one bar per line. Mutually exclusive with bars_file."},
            "bars_file": {"type": "string",
                          "description": "Absolute path to a riff text file. Mutually exclusive with bars_text."},
            "riff": {"type": "string",
                     "description": "Built-in riff when neither bars source is given: 'demo' or 'probe'."},
            "map": {"type": "string",
                    "description": "Guitar tuning map (argent_e, argent_csharp). Default: the active style's."},
            "bass_map": {"type": "string",
                         "description": "Bass map for part=bass. Default: the guitar map's pair."},
            "seed": {"type": "integer",
                     "description": "RNG seed. Same riff + same seed = the same performance."},
            "low_string": {"type": "integer",
                           "description": "Override the map's low-string MIDI note (e.g. 52 to lift a lead into register)."},
            "position": {"type": "number",
                         "description": "Seconds from project start. Default: the edit cursor."},
            "tempo": {"type": "integer", "description": "Project tempo override (BPM)."},
            "replace": {"type": "boolean",
                        "description": "Clear the span being written first, so a re-cut does not stack takes. Needs a numeric position."},
        }, ["track"]),
        "handler": tool_insert_riff,
    },
    {
        "name": "cut_band",
        "description": ("Lay down or re-cut a whole four-track jam in ONE call: "
                        "two double-tracked guitars, a bass locked to them, and "
                        "drums. The two guitars get different seeds "
                        "automatically, so the width is two performances rather "
                        "than a stereo copy. By default it REPLACES what is on "
                        "those four tracks over the span it writes; pass replace=false "
                        "to append instead. Every leg is attempted even if an "
                        "earlier one fails, and the result reports each leg "
                        "separately, so a partial cut says which tracks landed. "
                        "Track and map names left out come from the active "
                        "style (get_status). MUTATES the project (undo-block "
                        "wrapped). Refuses in ~0 s when the bridge heartbeat is dead."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "guitar_l": {"type": "string", "description": "Left guitar track name."},
            "guitar_r": {"type": "string", "description": "Right guitar track name."},
            "bass": {"type": "string", "description": "Bass track name."},
            "drums": {"type": "string", "description": "Drum track name."},
            "bars_file": {"type": "string",
                          "description": "Absolute path to a riff text file for all three string parts."},
            "riff": {"type": "string",
                     "description": "Built-in riff when bars_file is absent: 'demo' or 'probe'."},
            "dsl_path": {"type": "string",
                         "description": "Absolute path to the drum DSL. Default: the bundled examples/jam-e.dsl."},
            "map": {"type": "string", "description": "Guitar tuning map."},
            "bass_map": {"type": "string", "description": "Bass map. Default: the guitar map's pair."},
            "drum_map": {"type": "string", "description": "Drum-kit map. Without one: the DSL's @map."},
            "seeds": {"type": "array", "items": {"type": "integer"},
                      "description": "Seeds for [guitar_l, guitar_r, bass]. Default [101, 202, 303]."},
            "low_string": {"type": "integer", "description": "Override the map's low-string MIDI note."},
            "position": {"type": "number", "description": "Seconds from project start. Default 0 (bar 1)."},
            "tempo": {"type": "integer", "description": "Project tempo override (BPM)."},
            "replace": {"type": "boolean",
                        "description": "Clear the span being written on each track first. Default true."},
        }),
        "handler": tool_cut_band,
    },
    {
        "name": "humanize_take",
        "description": ("Put a dynamic contour and micro-timing into a drum "
                        "take that is ALREADY on a track — the take is read, "
                        "planned, and written back in place through "
                        "index-addressed note edits, so stacked hits (flams, "
                        "double triggers) are humanized too. The contour is "
                        "always applied; `amount` only scales the random spread "
                        "and timing looseness on top of it. Fills build as a "
                        "crescendo peaking at the resolve, and the golden rule "
                        "is enforced: no drum hits the same velocity twice in a "
                        "row. Use follow_lead when the user has already "
                        "humanized the opening bars BY HAND and wants that hand "
                        "carried across the rest — it learns from their bars "
                        "instead of applying the shared taste model, and fails "
                        "if there is no flat region left to follow into. Prefer "
                        "dry_run first: it plans and returns the full summary "
                        "without writing. MUTATES the project (undo-block "
                        "wrapped, one Ctrl/Cmd+Z reverts the whole pass)."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "track": {"type": "string", "description": "Exact name of the drum track."},
            "item_index": {"type": "integer",
                           "description": "Which item on the track. Default: the only item."},
            "amount": {"type": "integer",
                       "description": "0-100 random spread and timing looseness. Default 25."},
            "map": {"type": "string",
                    "description": "Drum-kit map for exact per-role velocity bands. Default: infer roles from the take's MIDI note names."},
            "seed": {"type": "integer", "description": "RNG seed; a run is reproducible."},
            "meter": {"type": "string", "description": 'Time signature for accents, e.g. "7/8 2+2+3". Default 4/4.'},
            "follow_lead": {"type": "boolean",
                            "description": "Learn the velocity hand from the bars the user humanized and carry it across the rest."},
            "example_through_bar": {"type": "integer",
                                    "description": "With follow_lead: the last bar the user humanized (1-based). Default: auto-detect the first flat bar."},
        }, ["track"]),
        "handler": tool_humanize_take,
    },
    {
        "name": "stamp_phrase",
        "description": ("Write a counting phrase (3+3+5+5, or a .phrase.json from "
                        "the Drum Apparatus web app) onto a bar range of a drum "
                        "take that is ALREADY on a track. Three modes, no default: "
                        "replace (remove the lane's notes in range, write the "
                        "phrase), merge (keep them, add the phrase on empty "
                        "steps), gate (keep only notes that land on the phrase, "
                        "add nothing). Each lane touches only its own drum, only "
                        "inside the range; other drums, CC data and everything "
                        "outside stay as they are. New notes are humanized by the "
                        "shared model and separated from their neighbours by the "
                        "golden rule; notes the user already has are NEVER "
                        "re-velocitied or moved. WITHOUT apply:true IT ONLY "
                        "PREVIEWS: it returns each bar before and after and "
                        "writes nothing. Show the user that preview and get a yes "
                        "before calling again with apply:true. Use it only when "
                        "the user asks to stamp a named take and range: once kick "
                        "and snare are down the backbone is locked, and this is "
                        "how the USER reopens it. With apply it MUTATES the "
                        "project (one undo step). It never saves the project."),
        "inputSchema": _schema({
            "track": {"type": "string", "description": "Exact name of the drum track."},
            "mode": {"type": "string", "enum": ["replace", "merge", "gate"],
                     "description": "Required. Ask the user if they did not say."},
            "start_bar": {"type": "integer",
                          "description": "First bar, 1-based as REAPER shows it."},
            "bars": {"type": "integer", "description": "How many bars."},
            "phrase": {"type": "string", "description": "Short form, e.g. \"3+3+5+5\"."},
            "file": {"type": "string",
                     "description": "Absolute path to a .phrase.json, instead of phrase."},
            "reset": {"description": "Start the phrase over every N bars, or "
                                     "\"loop\" (default)."},
            "parts": {"type": "object",
                      "description": "Per block, per lane cells, e.g. "
                                     "{\"A\": {\"kick\": \"x.x\"}, "
                                     "\"B\": {\"china\": \"X\"}}."},
            "lanes": {"type": "array", "items": {"type": "string"},
                      "description": "Which of the phrase's lanes to stamp. "
                                     "Default: all it has."},
            "item_index": {"type": "integer",
                           "description": "Which item on the track. Default: the only item."},
            "map": {"type": "string",
                    "description": "Drum-kit map. Default: the take's own MIDI note names."},
            "seed": {"type": "integer", "description": "RNG seed; a run is reproducible."},
            "apply": {"type": "boolean",
                      "description": "true writes it. Omitted or false previews only."},
        }, ["track", "mode", "start_bar", "bars"]),
        "handler": tool_stamp_phrase,
    },
    {
        "name": "verify_change",
        "description": ("Run ONE mutating bridge command with MEASURED proof: "
                        "capture the track, apply the command, capture the "
                        "same frozen window again (track pinned by GUID), and "
                        "report audio deltas (LUFS-I always; spectrum/peak/"
                        "stereo with Post Mortem). This REALLY mutates the "
                        "project (undo-block wrapped; one Ctrl/Cmd+Z reverts) "
                        "— confirm intent first for destructive command types "
                        "(delete_track, delete_items_in_range, remove_fx). "
                        "Costs TWO renders; each blocks REAPER's UI for the "
                        "capture duration. Statuses: VERIFIED (deltas are "
                        "real measurements); REFUSED (refused before the "
                        "mutation was sent, no mutation ran); UNVERIFIED "
                        "(the project MAY have changed: applied, partial "
                        "batch, rejected by the bridge with a possible "
                        "mid-edit partial change, or unknown outcome; not "
                        "measured either way; NOT rolled back; do NOT retry "
                        "blindly). Relay the "
                        "status honestly; never present UNVERIFIED as "
                        "success. Needs allow_audio_writes (see "
                        "capture_track_audio)."),
        "inputSchema": _schema({
            "track": {"type": "string",
                      "description": "Exact track name (case-insensitive) or 'master'."},
            "command_type": {"type": "string",
                             "description": "Bridge command to run (set_fx_param, set_track_volume, batch, ...)."},
            "payload": {"type": "object",
                        "description": "The command's payload, as for raw_command."},
            "seconds": {"type": "number",
                        "description": "Capture length 1-60 (default 10)."},
        }, required=["track", "command_type", "payload"]),
        "handler": tool_verify_change,
    },
    {
        "name": "tune_param",
        "description": ("Outcome-driven parameter search: iteratively set ONE "
                        "FX parameter and re-measure until a target audio "
                        "outcome is hit (e.g. bass LUFS-I down 3 dB), then "
                        "report the measured result. Target: {\"metric\": "
                        "\"lufs_i\"|\"band_db\", \"delta\": -3.0, "
                        "\"tolerance\": 0.5, \"band_hz\": [lo,hi] for "
                        "band_db (needs Post Mortem)}. delta is relative to "
                        "the baseline measurement. ASSUMES the metric moves "
                        "monotonically with the parameter (gain-like params); "
                        "stops with NON_MONOTONE and restores the initial "
                        "value when that is violated. EXPENSIVE: baseline + "
                        "up to 5 iterations, each a render that blocks "
                        "REAPER's UI — warn the user before calling. Each "
                        "set is one undo point. On UNCONVERGED/UNREACHABLE "
                        "the best-observed value stays applied and the "
                        "result says so honestly; `final` always carries the "
                        "READ-BACK live parameter state. Requires ONE FX "
                        "selector (fx_name_contains or fx_index) AND one "
                        "parameter selector (param_index or "
                        "param_name_contains). Needs allow_audio_writes."),
        "inputSchema": _schema({
            "track": {"type": "string",
                      "description": "Exact track name (case-insensitive)."},
            "fx_name_contains": {"type": "string",
                                 "description": "FX selector by substring."},
            "fx_index": {"type": "integer",
                         "description": "FX selector by index (with fx_scope)."},
            "fx_scope": {"type": "string", "enum": ["track", "input"],
                         "description": "Required meaning for fx_index (default track)."},
            "param_index": {"type": "integer",
                            "description": "Parameter index (preferred; scan first)."},
            "param_name_contains": {"type": "string",
                                    "description": "Parameter by unique substring."},
            "target": {
                "type": "object",
                "description": ("The measured outcome to hit, relative to "
                                "the baseline capture."),
                "properties": {
                    "metric": {"type": "string",
                               "enum": ["lufs_i", "band_db"]},
                    "delta": {"type": "number",
                              "description": "Nonzero change vs baseline (e.g. -3.0)."},
                    "tolerance": {"type": "number",
                                  "description": "Convergence window (default 0.5)."},
                    "band_hz": {"type": "array",
                                "items": {"type": "number"},
                                "minItems": 2, "maxItems": 2,
                                "description": "[low, high] Hz — required for band_db."},
                },
                "required": ["metric", "delta"],
            },
            "seconds": {"type": "number",
                        "description": "Capture length 1-60 (default 10)."},
        }, required=["track", "target"]),
        "handler": tool_tune_param,
    },
    {
        "name": "analyze_track",
        "description": ("Post Mortem (the separate post-mortem audio-analysis "
                        "CLI that renders a track and measures it): capture one "
                        "verified-isolated track and "
                        "return MEASURED mix data (FX chain with values, routing, "
                        "LUFS, true peak, crest, 1/3-octave spectrum, stereo "
                        "image, silence fraction) for YOU to diagnose. Requires "
                        "Post Mortem installed and capture enabled (see "
                        "capture_track_audio gating). Full-mix fallbacks are refused. "
                        "Park the edit cursor where "
                        "the track is playing first."),
        "inputSchema": _schema({
            "track": {"type": "string", "description": "Track name (case-insensitive, unique substring ok)."},
            "seconds": {"type": "integer", "description": "Capture length, default 10."},
        }, required=["track"]),
        "handler": tool_analyze_track,
    },
    {
        "name": "compare_tracks",
        "description": ("Post Mortem cross-track masking: capture 2+ verified-isolated "
                        "tracks "
                        "and return their spectra plus a contested-band masking "
                        "table for YOU to diagnose. Full-mix fallbacks are refused. "
                        "Same requirements as "
                        "analyze_track. Use analyze_track for one track's own mix "
                        "problems; use this when two parts fight for the same "
                        "frequencies."),
        "inputSchema": _schema({
            "tracks": {"type": "array", "items": {"type": "string"},
                       "description": "Two or more track names."},
            "seconds": {"type": "integer", "description": "Capture length per track, default 30."},
        }, required=["tracks"]),
        "handler": tool_compare_tracks,
    },
    {
        "name": "complete_postmortem_onboarding",
        "description": ("After analyze_track, send the exact diagnosis you wrote "
                        "to the Post Mortem panel. Requires a fresh matching "
                        "10-second single-track handoff; comparisons cannot complete "
                        "first-run onboarding."),
        "inputSchema": _schema({
            "track": {"type": "string", "description": "The track analyzed by analyze_track."},
            "diagnosis": {"type": "string", "description": "The full diagnosis to render in the panel."},
        }, required=["track", "diagnosis"]),
        "handler": tool_complete_postmortem_onboarding,
    },
    {
        "name": "raw_command",
        "description": ("Escape hatch: send any bridge command by type + payload "
                        "(full reference: bridge/command_schema.md). Use when no "
                        "dedicated tool covers it."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "type": {"type": "string"},
            "payload": {"type": "object"},
            "timeout_ms": {"type": "integer"},
        }, required=["type"]),
        "handler": tool_raw_command,
    },
    {
        "name": "list_actions",
        "description": ("Search REAPER's action list: every word in query must "
                        "appear in the action name or its _SWS/_RS id. Returns "
                        "command_id, name, named_id and toggle_state per match, "
                        "paged by limit/offset. Sections: main (default), main_alt, "
                        "midi_editor, midi_event_list, midi_inline, media_explorer."),
        "inputSchema": _schema({
            "query": {"type": "string"},
            "section": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            "offset": {"type": "integer", "minimum": 0},
        }),
        "annotations": {"readOnlyHint": True},
        "handler": tool_list_actions,
    },
    {
        "name": "run_action",
        "description": ("Run one REAPER action by command_id (a number from "
                        "list_actions) or named_id (an _SWS_... / _RS... string), in "
                        "the main section or a MIDI editor section. Runs in an undo "
                        "block. Save and render actions obey the same gates as "
                        "save_project and render; Quit is refused. An action that "
                        "opens a dialog will block the bridge until it is closed."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "command_id": {"type": "integer"},
            "named_id": {"type": "string"},
            "section": {"type": "string"},
        }),
        "handler": tool_run_action,
    },
    {
        "name": "run_script",
        "description": ("Run Lua inside REAPER with the full ReaScript API: pass "
                        "code (source text) or path (a .lua file; relative paths "
                        "resolve under the daemon folder, then REAPER's Scripts "
                        "folder). The script's return value and anything it "
                        "printed with ShowConsoleMsg come back in the reply; "
                        "reaper.defer is not available (the script must finish in "
                        "one pass) and it is stopped after timeout_seconds (default "
                        "30). Project changes land in one undo block. Off until "
                        "allow_script_execution is true in bridge_config.json "
                        "(python3 setup/install.py --allow-script-execution)."),
        "inputSchema": _schema({
            **DRY_RUN_PROP,
            "code": {"type": "string"},
            "path": {"type": "string"},
            "args": {"type": "object", "description": "Passed to the chunk as ... and as the global args."},
            "timeout_seconds": {"type": "number", "minimum": 0.1, "maximum": 600},
        }),
        "handler": tool_run_script,
    },
]

# Performance operations share the same bridge handlers as reaperd.py cmd.
FX_PROPS = {
    "fx_guid": {"type": "string",
                "description": "Stable FX GUID; wins over fx_index and fx_name_contains."},
    "fx_index": {"type": "integer",
                 "description": "0-based position in the chain; requires fx_scope \"track\" or \"input\". "
                                "Used when no fx_guid is given."},
    "fx_name_contains": {"type": "string",
                         "description": "Case-insensitive FX name substring; used only when neither fx_guid nor "
                                        "fx_index is given. Errors if it matches more than one FX."},
    "fx_scope": {"type": "string", "enum": ["all", "track", "input"],
                 "description": "Which chain to search: \"track\" (normal FX), \"input\" (record-input FX) "
                                "or \"all\" (default for GUID and name searches)."},
}

# (name, description, props, required, targets_track, targets_fx, mutates)
for _name, _description, _props, _required, _track, _fx, _mutates in [
    ("link_fx_midi_cc", "Map MIDI CC to a scanned FX parameter and verify native parameter-link readback.",
     {"param_index": {"type": "integer"}, "controller": {"type": "integer"}, "channel": {"type": "integer"}, "scale": {"type": "number"}, "offset": {"type": "number"}}, ["param_index", "controller"], True, True, True),
    ("get_midi_inputs",
     ("Read-only: list the MIDI input devices REAPER can see. Takes no arguments. Returns "
      "{inputs: [{index, name, available, configurable}], all_devices: 63, virtual_keyboard: 62}. "
      "Call this before configure_midi_input to find a device index; configurable is false for "
      "indices above 63, which configure_midi_input cannot set."),
     {}, [], False, False, False),
    ("configure_midi_input",
     ("Set one track's record input to a MIDI device and channel, optionally record-arm it and "
      "turn input monitoring on or off, then read the values back. Omitted arm/monitor are left "
      "unchanged; the record input is always set (device 63, channel 0 when omitted). Returns "
      "{track_guid, input, armed, monitoring}, where input is REAPER's I_RECINPUT code "
      "(4096 + device*32 + channel). Errors: NO_MIDI_INPUT (device index not present), BAD_PAYLOAD "
      "(value out of range), VERIFY_FAILED (REAPER did not keep the setting), NO_TARGET_TRACK / "
      "AMBIGUOUS_TARGET_TRACK. Undoable. Use get_midi_inputs first to find the device index."),
     {"device": {"type": "integer", "minimum": 0, "maximum": 63,
                 "description": "Device index from get_midi_inputs; 62 = virtual MIDI keyboard, 63 = all devices (default)."},
      "channel": {"type": "integer", "minimum": 0, "maximum": 16,
                  "description": "MIDI channel to record: 0 = all channels (default), 1..16 = that channel only."},
      "arm": {"type": "boolean", "description": "true arms the track for recording, false disarms; omit to leave as is."},
      "monitor": {"type": "boolean", "description": "true turns input monitoring on, false off; omit to leave as is."}},
     [], True, False, True),
    ("insert_midi_events",
     ("Create a new MIDI item on one track from a list of raw events (notes, CC, pitch bend, "
      "program change), with no humanizing. Use this for exact, hand-specified MIDI; use "
      "insert_midi_file when a .mid already exists, insert_groove for humanized drums, "
      "insert_riff for humanized guitar or bass, cut_band for a whole four-track jam. Two "
      "timing units. Default time_unit \"seconds\": start_seconds + length_seconds, event time "
      "and duration in seconds from the item start. time_unit \"beats\" (use this to write "
      "music): start_bar (1-based) or start_beats (project quarter notes), length_beats, and "
      "event time and duration in quarter notes from the item start, so notes follow the tempo "
      "map. Mixing units is refused. For drums, keep the golden rule yourself: no drum hits the "
      "same velocity twice in a row. Returns {track_guid, notes, controls, time_unit, "
      "start_seconds, length_seconds} plus start_bar/start_beats/length_beats in beats mode. "
      "Errors: BAD_PAYLOAD (an event or the timing is out of range; nothing is written), "
      "INSERT_FAILED / VERIFY_FAILED (the new item is deleted again). Undoable."),
     {"time_unit": {"type": "string", "enum": ["seconds", "beats"],
                    "description": "Default seconds. beats = quarter notes, tempo-map aware."},
      "start_seconds": {"type": "number", "minimum": 0,
                        "description": "seconds mode: project time where the new item starts."},
      "length_seconds": {"type": "number", "minimum": 0.001, "maximum": 86400,
                         "description": "seconds mode: item length; every event must fit inside it."},
      "start_bar": {"type": "integer", "minimum": 1,
                    "description": "beats mode: 1-based bar the item starts on (or use start_beats)."},
      "start_beats": {"type": "number", "minimum": 0,
                      "description": "beats mode: project quarter-note position the item starts on."},
      "length_beats": {"type": "number", "exclusiveMinimum": 0,
                       "description": "beats mode: item length in quarter notes (4 = one 4/4 bar)."},
      "events": {"type": "array", "minItems": 1, "maxItems": 10000,
                 "description": "1..10000 events. Each needs type and time; the other fields depend on type.",
                 "items": {"type": "object", "required": ["type", "time"], "properties": {
                     "type": {"type": "string", "enum": ["note", "cc", "pitch_bend", "program_change"]},
                     "time": {"type": "number", "minimum": 0, "description": "From item start, in the payload's time_unit."},
                     "channel": {"type": "integer", "minimum": 0, "maximum": 15, "description": "0-based MIDI channel, default 0."},
                     "pitch": {"type": "integer", "minimum": 0, "maximum": 127, "description": "note only: MIDI note number (60 = middle C)."},
                     "velocity": {"type": "integer", "minimum": 1, "maximum": 127, "description": "note only."},
                     "duration": {"type": "number", "description": "note only: in the payload's time_unit; must end inside the item."},
                     "controller": {"type": "integer", "minimum": 0, "maximum": 127, "description": "cc only: controller number."},
                     "value": {"type": "integer", "minimum": 0, "maximum": 16383,
                               "description": "cc and program_change: 0..127. pitch_bend: 0..16383, 8192 = centre."}}}}},
     ["events"], True, False, True),
    ("save_project_as", "Save to a NEW absolute .rpp path, or export explicitly named tracks as a media-free .RTrackTemplate. Existing files are refused. Requires project save gate.",
     {"path": {"type": "string"}, "template": {"type": "boolean"}, "track_guids": {"type": "array", "items": {"type": "string"}}}, ["path"], True, True, True),
    ("get_fx_preset",
     ("Read-only: report which REAPER host preset is loaded on one FX. Pick the track with one "
      "track selector and the FX with one FX selector (fx_guid, else fx_index + fx_scope, else "
      "fx_name_contains). Returns {name, valid, index, count, scope}; valid is false when the "
      "plugin reports no named preset. Only sees REAPER host presets, not a plugin's own "
      "preset browser. Errors: NO_FX / AMBIGUOUS_FX / AMBIGUOUS_SCOPE / NO_FX_SELECTOR, "
      "NO_TARGET_TRACK / AMBIGUOUS_TARGET_TRACK. Use set_fx_preset to change it."),
     {}, [], True, True, False),
    ("set_fx_preset", "Load an exact REAPER host preset name and verify readback. Proprietary preset files may require plugin UI; saved chains use add_fx_chain.", {"name": {"type": "string"}}, ["name"], True, True, True),
]:
    if _fx:
        _props = {**_props, **FX_PROPS}
    _schema_props = {**(TRACK_PROPS if _track else {}), **(DRY_RUN_PROP if _mutates else {}), **_props}
    _tool = {"name": _name, "description": _description,
             "inputSchema": _schema(_schema_props, _required),
             "handler": lambda args, name=_name, keys=tuple(_props), track=_track, dry_run=_mutates:
                 _forward(name, args, keys, track=track, dry_run=dry_run)}
    if not _mutates:
        _tool["annotations"] = {"readOnlyHint": True}
    TOOLS.append(_tool)


def tool_instrument_inventory(args):
    from instrument_inventory import inventory
    try:
        return _text(json.dumps(inventory(content_roots=args.get("content_roots", []),
                                         query=args.get("query", ""), limit=args.get("limit", 200))))
    except (OSError, ValueError) as exc:
        return _text(str(exc), is_error=True)


TOOLS.append({"name": "instrument_inventory", "description": "Discover plugin cache entries and local preset files. Results do not prove plugins load or samples are available.",
              "inputSchema": _schema({"query": {"type": "string"}, "content_roots": {"type": "array", "items": {"type": "string"}}, "limit": {"type": "integer"}}),
              "handler": tool_instrument_inventory})



def tool_insert_performance_audition(args):
    from performance_audition import payload
    try:
        data = payload(args["target_track_guid"], args.get("start_seconds", 0), args.get("pitch", 69))
        return _reply_result(_send("insert_midi_events", data, dry_run=bool(args.get("dry_run"))))
    except (KeyError, ValueError) as exc:
        return _text(str(exc), is_error=True)


TOOLS.append({"name": "insert_performance_audition", "description": "Insert a repeatable 15-second melodic test of expression, modulation, sustain and octave range. Use a separate audition project. Render with capture_track_audio and audition; MIDI success does not prove controller response.",
              "inputSchema": _schema({"target_track_guid": {"type": "string"}, "start_seconds": {"type": "number"}, "pitch": {"type": "integer"}, **DRY_RUN_PROP}, ["target_track_guid"]),
              "handler": tool_insert_performance_audition})


def _instrument_sender(kind, payload, **_):
    return _send(kind, payload, timeout_ms=30000)


def tool_instruments(args):
    """Named instrument library: list/show (read-only), save, load, remove."""
    import instruments as inst
    action = args.get("action")
    try:
        if action == "list":
            rows = inst.find(inst.load_library(BRIDGE_ROOT), role=args.get("role"),
                             tag=args.get("tag"))
            return _text(json.dumps(rows, indent=1))
        if action == "show":
            lib = inst.load_library(BRIDGE_ROOT)
            if args.get("name") not in lib:
                return _text(f"no instrument named {args.get('name')!r}", is_error=True)
            return _text(json.dumps(lib[args["name"]], indent=1))
        if action == "remove":
            inst.remove(BRIDGE_ROOT, args.get("name"))
            return _text(json.dumps({"ok": True, "removed": args.get("name")}))
        if action not in ("save", "save_rig", "load"):
            return _text(f"unknown instruments action: {action!r}", is_error=True)
        entry0 = inst.load_library(BRIDGE_ROOT).get(args.get("name") or "", {})
        needed = ("name",) if action == "load" and entry0.get("rig") else ("name", "track")
        for key in needed:
            if not args.get(key):
                return _text(f"instruments {action} needs '{key}'", is_error=True)
        if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
            return _reaper_down_result("instruments")
        if action == "save_rig":
            if not args.get("role"):
                return _text("instruments save_rig needs 'role'", is_error=True)
            entry, names = inst.save_rig(
                BRIDGE_ROOT, _instrument_sender, args["name"], args["track"], args["role"],
                library=args.get("library"), maps=args.get("maps"), tags=args.get("tags"),
                notes=args.get("notes"), overwrite=bool(args.get("overwrite")))
            return _text(json.dumps({"ok": True, "saved_rig": args["name"],
                                     "tracks": names}, indent=1))
        if action == "load" and entry0.get("rig"):
            entry, added, play = inst.load_rig(BRIDGE_ROOT, _instrument_sender, args["name"])
            return _text(json.dumps({"ok": True, "loaded_rig": args["name"], "added": added,
                                     "play_track_guid": play, "maps": entry.get("maps")},
                                    indent=1))
        if action == "save":
            if not args.get("role"):
                return _text("instruments save needs 'role'", is_error=True)
            entry, data = inst.save_from_track(
                BRIDGE_ROOT, _instrument_sender, args["name"], args["track"], args["role"],
                library=args.get("library"), maps=args.get("maps"), range_=args.get("range"),
                articulations=args.get("articulations"), tags=args.get("tags"),
                notes=args.get("notes"), overwrite=bool(args.get("overwrite")))
            return _text(json.dumps({"ok": True, "saved": dict(entry, name=args["name"]),
                                     "chain": data.get("chain")}, indent=1))
        entry, data = inst.load_onto_track(BRIDGE_ROOT, _instrument_sender, args["name"],
                                           args["track"],
                                           allow_existing_fx=bool(args.get("allow_existing_fx")))
        return _text(json.dumps({"ok": True, "loaded": args["name"], "track": args["track"],
                                 "fx": data.get("fx"), "maps": entry.get("maps")}, indent=1))
    except (inst.InstrumentError, ValueError) as exc:
        return _text(str(exc), is_error=True)


TOOLS.append({
    "name": "instruments",
    "description": (
        "Named instrument library, so a sound is picked by name instead of by plugin index. "
        "list/show: read-only; each entry has role, library, note maps (guitar/bass/drums map "
        "names the generators use), playable range, tags, and the saved chain name or none. "
        "save: the user has loaded a sound by hand on 'track' (any Kontakt library or Serum "
        "preset); this saves that track's FX chain, plugin state included, as "
        "FXChains/instrument-<name> and registers it. load: splice a saved instrument onto an "
        "EMPTY track (refused if the track has FX unless allow_existing_fx) and verify the FX "
        "landed; use the entry's maps when writing notes. remove: drop a user entry (shipped "
        "catalog entries stay). save_rig: for a multi-output instrument (a Kontakt kit "
        "feeding Kick/Snare/room tracks), save the instrument track plus every track its "
        "sends and folders reach as a track template; load of a rig adds all those tracks "
        "and returns play_track_guid, where the MIDI goes. Errors name the problem; "
        "nothing is half-registered."),
    "inputSchema": _schema({
        "action": {"type": "string", "enum": ["list", "show", "save", "save_rig", "load",
                                              "remove"]},
        "name": {"type": "string", "description": "lowercase name, e.g. dark-pad"},
        "track": {"type": "string", "description": "exact track name (save: source, load: destination)"},
        "role": {"type": "string", "enum": ["guitar", "bass", "drums", "synth", "keys",
                                            "orchestral", "vocal", "other"]},
        "tag": {"type": "string", "description": "list: filter by one tag"},
        "library": {"type": "string", "description": "save: what the sound is, e.g. 'Serum 2: PD - Dark Matter'"},
        "maps": {"type": "object", "description": "save: {guitar|bass|drums: map name}"},
        "range": {"type": "array", "items": {"type": "integer"}, "description": "save: [low, high] MIDI notes"},
        "articulations": {"type": "object", "description": "save: {articulation: keyswitch MIDI note}"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
        "overwrite": {"type": "boolean", "description": "save: replace an existing saved chain"},
        "allow_existing_fx": {"type": "boolean", "description": "load: append to a track that has FX"},
    }, required=["action"]),
    "handler": tool_instruments,
})


def tool_song_plan(args):
    """Song planner over one sheet file: check/show (read-only), approve, draft."""
    import songplan as sp
    action, path = args.get("action"), args.get("sheet")
    if not path or not isinstance(path, str):
        return _text("song_plan needs 'sheet' (path to the sheet JSON)", is_error=True)
    path = os.path.abspath(os.path.expanduser(path))
    try:
        sheet = sp.load(path)
        if action == "show":
            return _text(sp.render_text(sheet))
        problems = sp.check(sheet, BRIDGE_ROOT)
        if action == "check" or problems:
            return _text(json.dumps({"ok": not problems, "problems": problems,
                                     "approved": sp.is_approved(sheet)}, indent=1),
                         is_error=bool(problems))
        if action == "approve":
            sp.save(path, sp.approve(sheet))
            return _text(json.dumps({"ok": True, "approved": path}))
        if action != "draft":
            return _text(f"unknown song_plan action: {action!r}", is_error=True)
        if not sp.is_approved(sheet):
            return _text(json.dumps({"ok": False, "problems": [
                "the sheet is not approved (or changed after approval); show it, get a "
                "yes, then approve it"]}, indent=1), is_error=True)
        if not reaperd.status_ok(bridge_root=BRIDGE_ROOT, quiet=True):
            return _reaper_down_result("song_plan")
        report = sp.draft(sheet, BRIDGE_ROOT, _instrument_sender,
                          seed=int(args.get("seed") or 101))
        return _text(json.dumps(report, indent=1), is_error=not report["ok"])
    except sp.SheetError as exc:
        return _text(json.dumps({"ok": False, "problems": exc.problems}, indent=1),
                     is_error=True)
    except (OSError, ValueError) as exc:
        return _text(str(exc), is_error=True)


TOOLS.append({
    "name": "song_plan",
    "description": (
        "Song planner. A sheet JSON (see docs/song-planner.md and skills/song-planner) "
        "holds title, tempo, meter (N/D), key, parts (instrument-library names) and sections "
        "with bars, energy, drum lanes, riff bars, chord-chart parts (keys, pad, strings...) "
        "and layer notes. check: every problem at once. "
        "show: the readable sheet to put in front of the person. approve: ONLY after the "
        "person explicitly said yes to the whole sheet; any later edit cancels it. draft: "
        "refuses an unapproved sheet, then opens a NEW project tab and writes tempo, tracks, "
        "saved sounds, a region per section and every part, each step reported separately. "
        "One tempo per song. Never saves the project."),
    "inputSchema": _schema({
        "action": {"type": "string", "enum": ["check", "show", "approve", "draft"]},
        "sheet": {"type": "string", "description": "path to the sheet JSON"},
        "seed": {"type": "integer", "description": "draft: humanizing seed"},
    }, required=["action", "sheet"]),
    "handler": tool_song_plan,
})

def tool_transcribe_drums(args):
    import drum_transcription as transcription
    try:
        data = transcription.start(BRIDGE_ROOT, _send, source_track=args.get("source_track"),
                                   item_index=args.get("item_index"), source_item_guid=args.get("source_item_guid"),
                                   separate=args.get("separate", True), device=args.get("device", "cpu"),
                                   threads=args.get("threads", 4))
        return _reply_result({"ok": True, "data": data})
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        return _reply_result({"ok": False, "error": {"code": "TRANSCRIPTION_FAILED", "details": str(exc)}})


def tool_get_drum_transcription(args):
    import drum_transcription as transcription
    try:
        data = transcription.status(BRIDGE_ROOT, args["job_id"])
        return _reply_result({"ok": True, "data": data})
    except (OSError, ValueError, KeyError) as exc:
        return _reply_result({"ok": False, "error": {"code": "TRANSCRIPTION_FAILED", "details": str(exc)}})


def tool_insert_drum_transcription(args):
    import drum_transcription as transcription
    try:
        data = transcription.insert(BRIDGE_ROOT, lambda kind, payload: _send(kind, payload, timeout_ms=60000),
                                    args["job_id"], track=args["track"], map_name=args.get("map_name"),
                                    dry_run=bool(args.get("dry_run", False)))
        return _reply_result({"ok": True, "data": data})
    except (OSError, ValueError, KeyError) as exc:
        return _reply_result({"ok": False, "error": {"code": "TRANSCRIPTION_FAILED", "details": str(exc)}})


TOOLS.extend([
    {"name": "transcribe_drums",
     "description": "Start local audio-to-drum-MIDI analysis in a background worker. Uses one selected audio item or a named source track/item. Returns a job_id; poll get_drum_transcription, then use insert_drum_transcription. Needs the optional transcription environment and ffmpeg. May download model weights on first use; audio stays local. Does not change the project. Tom and cymbal articulations are estimates.",
     "inputSchema": _schema({"source_track": {"type": "string"}, "source_item_guid": {"type": "string"},
                              "item_index": {"type": "integer", "minimum": 0}, "separate": {"type": "boolean", "default": True},
                              "device": {"type": "string", "enum": ["cpu", "cuda"]},
                              "threads": {"type": "integer", "minimum": 1, "maximum": 16}}),
     "handler": tool_transcribe_drums},
    {"name": "get_drum_transcription", "description": "Read a drum transcription job's progress, failure, output files and insertion receipt. A completed analysis has not inserted anything into REAPER.",
     "inputSchema": _schema({"job_id": {"type": "string"}}, ["job_id"]),
     "annotations": {"readOnlyHint": True}, "handler": tool_get_drum_transcription},
    {"name": "insert_drum_transcription", "description": "Map a completed transcription to a drum kit and insert verified notes into REAPER. Requires the original source item and an empty destination range. Refuses source changes, duplicate jobs and active transport. Auto-discovers note names or accepts a catalog map_name. dry_run validates without writing. Keeps original audio, track mute state and project tempo unchanged. One undo reverts insertion.",
     "inputSchema": _schema({"job_id": {"type": "string"}, "track": {"type": "string"},
                              "map_name": {"type": "string"}, **DRY_RUN_PROP}, ["job_id", "track"]),
     "handler": tool_insert_drum_transcription},
])

def tool_drum_workshop(args):
    from drum_workshop import run
    try:
        result = run(args.get("action"), args.get("path"),
                     args.get("output"), args.get("feedback"))
        return _text(json.dumps(result), is_error=not result["ok"])
    except (ValueError, OSError, TypeError, KeyError) as exc:
        return _text(json.dumps({"ok": False, "error": str(exc)}), is_error=True)


TOOLS.append({
    "name": "drum_workshop",
    "description": "Prepare separate composition requests, compare authored drum DSL candidates, export MIDI, or record explicit user audition feedback. Local files only; never changes REAPER. Fresh and wildcard requests omit reference patterns. The calling agent writes candidate.dsl and intent.json before evaluate. Comparisons measure structural similarity, not musical quality. No model is invoked and no winner is selected.",
    "inputSchema": _schema({
        "action": {"type": "string", "enum": ["prepare", "evaluate", "feedback"]},
        "path": {"type": "string", "description": "Brief JSON for prepare; workshop folder otherwise"},
        "output": {"type": "string", "description": "New workshop folder for prepare"},
        "feedback": {"type": "object", "description": "Explicit user feedback: candidate_id, report, usefulness, novelty, reason, optional scope and confirmed"},
    }, ["action", "path"]),
    "handler": tool_drum_workshop,
})

def tool_diagnose_mix(args):
    try:
        from mix_diagnosis import diagnose
        report, _ = diagnose(_send, args.get("tracks"), seconds=args.get("seconds", 8),
                             refresh=args.get("refresh", False), say=_log)
        return _text(json.dumps({"ok": True, "data": report}, allow_nan=False))
    except (ImportError, ValueError, OSError, RuntimeError) as error:
        return _text(json.dumps({"ok": False, "error": str(error)}), is_error=True)


TOOLS.append({
    "name": "diagnose_mix",
    "description": "With explicit render permission, measure the stopped time selection on the master and up to three selected or named tracks. Warn first. Each capture can freeze REAPER for up to eight seconds. Returns measurements, not a listening verdict. Shared bands do not establish masking. Requires NumPy, SoundFile and bridge 3.27.",
    "inputSchema": _schema({
        "tracks": {"type": "array", "maxItems": 3, "items": {"type": "string"},
                   "description": "Exact names or GUIDs. Omit for selected tracks, [] for master only."},
        "seconds": {"type": "number", "minimum": 1, "maximum": 8},
        "refresh": {"type": "boolean", "description": "Force new renders even on an unchanged revision."},
    }),
    "handler": tool_diagnose_mix,
})

_TOOL_BY_NAME = {t["name"]: t for t in TOOLS}

# Tools that never read or write the bridge folder, so they work before the
# clone exists. get_status reports the install problem itself.
_NO_BRIDGE_TOOLS = {"get_status", "drum_workshop", "instrument_inventory",
                    "complete_postmortem_onboarding"}


# ---------------------------------------------------------------------------
# JSON-RPC over stdio
# ---------------------------------------------------------------------------

def _rpc_result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _rpc_error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle_message(msg):
    """One parsed JSON-RPC message -> response dict, or None (notification)."""
    method = msg.get("method")
    mid = msg.get("id")

    # A notification (no id) must never get a response — and never executes,
    # so a malformed fire-and-forget tools/call can't silently mutate the
    # project with nobody reading the result.
    if "id" not in msg:
        return None
    # Malformed shapes get an error reply. They used to raise outside any
    # handler and end the server process.
    # Defaults apply only to an omitted field: params false or [] is malformed.
    if not isinstance(msg.get("params", {}), dict):
        return _rpc_error(mid, -32602, "params must be an object")

    if method == "initialize":
        requested = (msg.get("params") or {}).get("protocolVersion")
        version = (requested if isinstance(requested, str)
                   and requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL)
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
        # Blind tests (e.g. model composing challenges) must not hand the
        # model the composing guide, so the instructions can be switched off.
        instructions = _server_instructions()
        if instructions and not os.environ.get("REAPER_MCP_NO_INSTRUCTIONS"):
            result["instructions"] = instructions
        return _rpc_result(mid, result)
    if method == "ping":
        return _rpc_result(mid, {})
    if method == "tools/list":
        tools = [{"name": t["name"], "description": t["description"],
                  "inputSchema": t["inputSchema"],
                  **({"annotations": t["annotations"]} if "annotations" in t else {})}
                 for t in TOOLS]
        return _rpc_result(mid, {"tools": tools})
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        tool = _TOOL_BY_NAME.get(name) if isinstance(name, str) else None
        if tool is None:
            return _rpc_error(mid, -32602, f"unknown tool: {params.get('name')!r}")
        args = params.get("arguments", {})   # omitted is {}; null is malformed
        if not isinstance(args, dict):
            return _rpc_error(mid, -32602, "arguments must be an object")
        if tool["name"] not in _NO_BRIDGE_TOOLS:
            problem = _install_problem()
            if problem:
                return _rpc_result(mid, _not_installed_result(problem))
        try:
            return _rpc_result(mid, tool["handler"](args))
        except Exception as e:  # tool bug -> tool-level error, keep serving
            _log(f"tool {params.get('name')} crashed: {e!r}")
            return _rpc_result(mid, _text(f"tool error: {e!r}", is_error=True))
    return _rpc_error(mid, -32601, f"method not found: {method!r}")


def main():
    # JSON-RPC frames must be clean UTF-8 lines; logs go to stderr only.
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    _log(f"serving bridge root {BRIDGE_ROOT}")
    while True:
        line = sys.stdin.readline()
        if not line:  # EOF: client is gone
            return 0
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            response = _rpc_error(None, -32700, "parse error")
        else:
            if not isinstance(msg, dict):
                response = _rpc_error(None, -32600, "invalid request")
            else:
                started = time.time()
                response = handle_message(msg)
                _session_log(msg, response, started, time.time())
        if response is not None:
            sys.stdout.write(json.dumps(response, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
