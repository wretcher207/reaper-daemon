-- Self-check for the bridge's pure/atomic helpers. No live REAPER, and the only
-- shell calls (mkdir/rm of a throwaway temp sandbox) are OS-branched, so it runs
-- identically on macOS, Linux, and Windows CI. The Windows run is the one that
-- proves the atomic-write fix (C1): its rename() can't replace an existing file.
--   Run:  lua bridge/test_bridge.lua

local sep = package.config:sub(1, 1)
local win = sep == "\\"
local function join(...) return table.concat({ ... }, sep) end
local function mkdirp(p)
  if win then os.execute('mkdir "' .. p .. '" 2>nul')
  else os.execute("mkdir -p '" .. p .. "'") end
end
local function rmrf(p)
  if win then os.execute('rmdir /s /q "' .. p .. '" 2>nul')
  else os.execute("rm -rf '" .. p .. "'") end
end

local here = (arg[0] or ""):match("^(.*)[/\\][^/\\]+$") or "."
local bridge_file = join(here, "reaper_agent_bridge.lua")
local tmp = os.getenv("TMPDIR") or os.getenv("TEMP") or os.getenv("TMP") or "/tmp"
local sandbox = join(tmp, "reaper_bridge_selftest")
mkdirp(join(sandbox, "bridge"))

-- Load the bridge in selftest mode. Resolve its `require "json"` from the real
-- bridge dir (no file copy) while pointing the bridge root at the sandbox; stub
-- only what the load path touches before the selftest seam returns.
package.path = join(here, "?.lua") .. ";" .. package.path
_G.reaper = {
  get_action_context = function() return true, bridge_file end,
  RecursiveCreateDirectory = function(p) mkdirp(p) end,
  EnumerateFiles = function() return nil end,
  time_precise = function() return 0 end,
}
_G.REAPER_AGENT_BRIDGE_DIR = join(sandbox, "bridge")
_G.REAPER_BRIDGE_SELFTEST = true

local B = assert(dofile(bridge_file), "bridge did not return its selftest table")
local json = require("json")

local checks = 0
local function eq(got, want, label)
  assert(got == want, ("%s: got %s, want %s"):format(label, tostring(got), tostring(want)))
  checks = checks + 1
end
local function ok(cond, label)
  assert(cond, label)
  checks = checks + 1
end

-- H4: kHz must scale to Hz, else "1.20 kHz" (1.2) never matches target "1200 Hz".
local pdn = B.parse_display_number
eq(pdn("1.20 kHz"), 1200, "kHz display scales")
eq(pdn("1200 Hz"), 1200, "Hz target")
eq(pdn("80 Hz"), 80, "plain Hz, no false kHz")
eq(pdn("-3.0 dB"), -3.0, "signed dB")
eq(pdn("50 %"), 50, "percent")
eq(pdn("inf"), 1e30, "inf endpoint")
eq(pdn("-inf"), -1e30, "-inf endpoint")
eq(pdn("Bell"), nil, "enum/string rejected")

-- Pro-C 3's Release prints "944.9 ms" low and "1.151 sec" high. Parsing those
-- as 944.9 and 1.151 made the search read the parameter as descending and
-- refuse every real target as out of range. Time scales to ms, frequency to Hz.
eq(pdn("944.9 ms"), 944.9, "ms stays ms")
eq(pdn("1.151 sec"), 1151, "sec scales to ms")
eq(pdn("2.500 sec"), 2500, "sec at the top of Pro-C Release")
eq(pdn("1 s"), 1000, "bare s is seconds")
eq(pdn("500 us"), 0.5, "microseconds scale down")
eq(pdn("500 " .. string.char(194, 181) .. "s"), 0.5, "the real micro sign, not an ascii u")
-- A unit only counts when it is attached to the number, or Pro-C's pan display
-- ("Side") reads as seconds and a 0 dB pan becomes 0 ms of something.
eq(pdn("Mid: 0 dB / Side: 0 dB"), 0, "a later word is not a unit")
eq(pdn("100%, 50% S>M"), 100, "compound stereo-link display takes the first number")
eq(pdn("1/4 Note"), 1, "no unit, no scaling")
eq(pdn("3.50:1"), 3.5, "ratio")

-- numeric_bracket: a parameter that goes non-numeric at one end is still
-- searchable over the rest. Pro-Q 4's band Threshold reads "Auto" at 1.0.
local nb = B.numeric_bracket
local function proq_threshold(n) -- dB above 0.2, "Auto" at the very top
  if n >= 0.999 then return nil end
  return 60 * (n - 1)
end
local lo, hi, lo_num, hi_num = nb(proq_threshold)
eq(lo, 0.0, "live bottom end is kept")
ok(hi < 0.999 and hi > 0.995, "dead top end narrows to just under the boundary")
eq(lo_num, -60, "bottom reads its real number")
ok(hi_num < 0 and hi_num > -0.5, "narrowed top still reads a number")

local function dead_bottom(n)
  if n <= 0.05 then return nil end
  return n * 100
end
local blo, bhi, blo_num, bhi_num = nb(dead_bottom)
ok(blo > 0.05 and blo < 0.06, "dead bottom end narrows upward")
eq(bhi, 1.0, "live top end is kept")
ok(blo_num > 5 and blo_num < 6, "narrowed bottom reads a number")
eq(bhi_num, 100, "top reads its real number")

eq(nb(function() return nil end), nil, "a genuinely non-numeric param is still refused")
eq(nb(function(n) return n end), 0.0, "both ends numeric: no probing, bracket is 0..1")
local _, whole_hi = nb(function(n) return n end)
eq(whole_hi, 1.0, "both ends numeric: top stays 1.0")

-- P1-001: discovery responses use REAPER's real FX GUID and keep the display
-- index separate from the encoded API index used for input FX.
local fx_guid_calls = {}
_G.reaper.TrackFX_GetFXGUID = function(track, api_index)
  fx_guid_calls[#fx_guid_calls + 1] = { track = track, api_index = api_index }
  return "{FX-GUID-" .. tostring(api_index) .. "}"
end
local fxs = B.fx_summary("track-object", 0x1000002, 2, "input", "VST3: Test", {
  parameter_count = 37,
})
eq(fxs.index, 2, "FX summary keeps display index")
eq(fxs.api_index, 0x1000002, "FX summary keeps encoded API index")
eq(fxs.scope, "input", "FX summary keeps scope")
eq(fxs.name, "VST3: Test", "FX summary keeps name")
eq(fxs.guid, "{FX-GUID-16777218}", "FX summary uses real REAPER GUID")
eq(fxs.parameter_count, 37, "FX summary keeps extra fields")
eq(fx_guid_calls[1].track, "track-object", "FX GUID receives the real track")
eq(fx_guid_calls[1].api_index, 0x1000002, "FX GUID receives encoded API index")

-- Stable FX GUIDs are first-class selectors for readback. This must span track
-- and input FX without forcing a caller back to a movable index.
_G.reaper.GetMasterTrack = function() return "master-object" end
_G.reaper.CountTracks = function() return 1 end
_G.reaper.GetTrack = function(_, index) return index == 0 and "track-object" or nil end
_G.reaper.GetTrackGUID = function(track)
  if track == "track-object" then return "{TRACK-GUID}" end
  if track == "master-object" then return "{MASTER-GUID}" end
end
_G.reaper.TrackFX_GetCount = function() return 1 end
_G.reaper.TrackFX_GetRecCount = function() return 1 end
_G.reaper.TrackFX_GetFXName = function(_, api_index)
  return true, api_index >= 0x1000000 and "Input Test" or "Track Test"
end
_G.reaper.TrackFX_GetFXGUID = function(_, api_index)
  return api_index >= 0x1000000 and "{INPUT-FX}" or "{TRACK-FX}"
end
local found_track, found_track_index, found_api_index, found_name, found_scope, found_index =
  B.find_fx({ target_track_guid = "{TRACK-GUID}", fx_guid = "{INPUT-FX}" })
eq(found_track, "track-object", "FX GUID lookup keeps the resolved track")
eq(found_track_index, 1, "FX GUID lookup keeps the track index")
eq(found_api_index, 0x1000000, "FX GUID lookup resolves encoded input-FX index")
eq(found_name, "Input Test", "FX GUID lookup reports the resolved plugin name")
eq(found_scope, "input", "FX GUID lookup reports input scope")
eq(found_index, 0, "FX GUID lookup reports display index")

-- A set result must carry the same stable FX identity. The console cannot
-- safely restore by an index that may now point at a different plugin.
_G.reaper.TrackFX_GetFXGUID = function(_, api_index)
  return "{FX-GUID-" .. tostring(api_index) .. "}"
end
_G.reaper.GetTrackGUID = function(track)
  return track == "track-object" and "{TRACK-GUID}" or nil
end
local set_result = B.set_fx_param_result(
  "track-object", 2, "Track 2", 1, 1, "track", "VST3: Test",
  { normalized_value = 0.64 }, { normalized_value = 0.60 })
eq(set_result.track.guid, "{TRACK-GUID}", "set result carries track GUID")
eq(set_result.fx.guid, "{FX-GUID-1}", "set result carries FX GUID")
eq(set_result.fx.api_index, 1, "set result carries FX API index")
eq(set_result.parameter.before.normalized_value, 0.64,
   "set result carries exact before value")
eq(set_result.parameter.after.normalized_value, 0.60,
   "set result carries exact after value")

-- Live GUID smoke testing exposed a Lua truthiness trap in batch results:
-- `ok and nil or tostring(data)` always selected tostring(data), so successful
-- subcommands carried a fake `error: table: ...`. Success and failure fields
-- must be mutually exclusive.
local br_ok = B.batch_result(3, "scan_fx", true, { fx_count = 1 })
eq(br_ok.ok, true, "batch success stays successful")
eq(br_ok.data.fx_count, 1, "batch success carries data")
eq(br_ok.error, nil, "batch success omits error")
local br_fail = B.batch_result(4, "get_fx_parameters", false, "NO_FX: missing")
eq(br_fail.ok, false, "batch failure stays failed")
eq(br_fail.data, nil, "batch failure omits data")
eq(br_fail.error, "NO_FX: missing", "batch failure carries error")

-- C1: writing the same path twice must succeed (this is what froze on Windows).
local p = join(sandbox, "aw_test.json")
B.atomic_write_json(p, { a = 1 })
B.atomic_write_json(p, { a = 2 })
local f = assert(io.open(p, "rb")); local body = f:read("*a"); f:close()
eq(json.decode(body).a, 2, "atomic_write_json overwrites in place")

-- M1: chunk splicer. Classify lines the way splice_fx_chain does so the tests
-- assert structural truth (is the new FX a DIRECT child of FXCHAIN?), not string
-- positions. balanced() + container_depth_of() are what a corrupt splice breaks.
local function classify(line)
  local t = line:match("^%s*(.-)%s*$")
  local opens = t:sub(1, 1) == "<"
  return opens, opens and t:sub(-1) == ">", t == ">"
end
local function balanced(lines)
  local depth = 0
  for _, line in ipairs(lines) do
    local opens, single, closes = classify(line)
    if opens and not single then depth = depth + 1 elseif closes then depth = depth - 1 end
    if depth < 0 then return false end
  end
  return depth == 0
end
local function container_depth_of(lines, needle)  -- depth of blocks enclosing the line
  local depth = 0
  for _, line in ipairs(lines) do
    if line:find(needle, 1, true) then return depth end
    local opens, single, closes = classify(line)
    if opens and not single then depth = depth + 1 elseif closes then depth = depth - 1 end
  end
  return nil
end

local splice = B.splice_fx_chain
local fxbody = { '<VST "SENTINEL_NEW"', "  newdata", ">" }

-- existing FXCHAIN: new FX lands as a direct child (depth 2: TRACK>FXCHAIN)
local c1 = B.split_lines(table.concat({
  "<TRACK", 'NAME "Drums"', "<FXCHAIN", '<VST "Existing"', "  data", ">", ">", ">",
}, "\n"))
local m1 = splice(c1, fxbody, "FXCHAIN")
ok(m1 and balanced(m1), "splice into existing FXCHAIN stays balanced")
eq(container_depth_of(m1, "SENTINEL_NEW"), 2, "new FX is a direct child of FXCHAIN")

-- no FX yet: a fresh FXCHAIN is wrapped as a child of TRACK
local c2 = B.split_lines(table.concat({ "<TRACK", 'NAME "Bass"', ">" }, "\n"))
local m2 = splice(c2, fxbody, "FXCHAIN")
ok(m2 and balanced(m2), "wrap-new stays balanced")
eq(container_depth_of(m2, "<FXCHAIN"), 1, "wrapped FXCHAIN is a child of TRACK")
eq(container_depth_of(m2, "SENTINEL_NEW"), 2, "new FX nested under the wrapped FXCHAIN")

-- single-line node '<INLINE foo>' (net-zero) is exactly what skewed the old
-- line-counter: it must NOT move the splice point off FXCHAIN.
local c3 = B.split_lines(table.concat({
  "<TRACK", "<FXCHAIN", '<VST "A"', "  data", "<INLINE foo>", "  more", ">", ">", ">",
}, "\n"))
local m3 = splice(c3, fxbody, "FXCHAIN")
ok(m3 and balanced(m3), "single-line node: merged stays balanced")
eq(container_depth_of(m3, "SENTINEL_NEW"), 2, "single-line node didn't skew the splice")

-- malformed chunk (no track close) fails loud rather than corrupting
local m4, err4 = splice(B.split_lines("DATA only\nMORE"), fxbody, "FXCHAIN")
ok(m4 == nil and err4 == "CHUNK_NO_TRACK_CLOSE", "malformed chunk returns an error code")

;(function()
  -- save_fx_chain: extract_fx_chain is the splicer's inverse. It must keep the
  -- per-FX sequence REAPER's own "Save FX chain" keeps (BYPASS, the FX block with
  -- its state, PRESETNAME, WAK), drop project-local lines (window geometry, FXID,
  -- the chain UI header) and drop parameter envelopes, and count FX blocks so the
  -- handler can refuse a file that disagrees with TrackFX_GetCount.
  local extract = B.extract_fx_chain
  local track_chunk = B.split_lines(table.concat({
    "<TRACK {GUID}", 'NAME "bass"', "VOLPAN 1 0 -1 -1 1",
    "<FXCHAIN", "WNDRECT 1976 87 1147 398", "SHOW 0", "LASTSEL 2", "DOCKED 0",
    "BYPASS 0 0 0",
    '<VST "VST3: CLA-76 Stereo (Waves)" "WaveShell1.vst3" 0 "" 1424951490{ABC} ""',
    "  AAAAAAAA", "  BBBB",
    ">",
    "FLOATPOS 2589 132 755 332", "FXID {DC7F33E0-3FCE-4940-95CA-D6AFF6EF3849}", "WAK 0 0",
    "BYPASS 0 0 0",
    '<VST "VST: Decapitator (x86) (SoundToys)" Decapitator.dll 0 "" 1400128611<DEF> ""',
    "  MDsN",
    ">",
    'PRESETNAME Default', "FLOATPOS 0 0 0 0", "FXID {A7A6A9EA}", "WAK 0 0",
    "<PARMENV 3 0 1 0.5", "  PT 0 0.5 0", ">",
    ">",
    "<ITEM", "POSITION 0", "<SOURCE WAVE", 'FILE "x.wav"', ">", ">",
    ">",
  }, "\n"))
  local body, n = extract(track_chunk, "FXCHAIN")
  ok(body ~= nil, "extract: FXCHAIN found")
  eq(n, 2, "extract: counts both FX blocks")
  eq(body and balanced(body), true, "extract: body stays balanced")
  eq(body[1], "BYPASS 0 0 0", "extract: first line is the first FX's BYPASS")
  eq(body[#body], "WAK 0 0", "extract: last line is the last FX's WAK")
  local joined = table.concat(body or {}, "\n")
  ok(joined:find("AAAAAAAA", 1, true) and joined:find("MDsN", 1, true), "extract: plugin state blobs kept")
  ok(joined:find("PRESETNAME Default", 1, true), "extract: PRESETNAME kept")
  ok(not joined:find("FXID", 1, true), "extract: per-instance FXID dropped")
  ok(not joined:find("FLOATPOS", 1, true) and not joined:find("WNDRECT", 1, true), "extract: window geometry dropped")
  ok(not joined:find("SHOW 0", 1, true) and not joined:find("LASTSEL", 1, true) and not joined:find("DOCKED", 1, true), "extract: chain UI header dropped")
  ok(not joined:find("PARMENV", 1, true) and not joined:find("PT 0", 1, true), "extract: parameter envelope dropped")
  ok(not joined:find("ITEM", 1, true) and not joined:find("x.wav", 1, true), "extract: nothing outside FXCHAIN leaks")
  
  -- round trip: what extract lifts, splice puts back as direct children of FXCHAIN
  local bare = B.split_lines(table.concat({ "<TRACK", 'NAME "scratch"', ">" }, "\n"))
  local merged = splice(bare, body, "FXCHAIN")
  ok(merged and balanced(merged), "extract->splice: merged chunk balanced")
  local body2, n2 = extract(merged, "FXCHAIN")
  eq(n2, 2, "extract->splice->extract: FX count preserved")
  eq(table.concat(body2 or {}, "\n"), joined, "extract->splice->extract: body byte-identical")
  
  -- container detection: the chunk decides, not the track type
  local cin = B.fx_chain_container_in
  eq(cin(track_chunk), "FXCHAIN", "container_in: regular track chunk")
  eq(cin({ "<TRACK", "<MASTERFXLIST", ">", ">" }), "MASTERFXLIST", "container_in: MASTERFXLIST chunk")
  eq(cin({ "<TRACK", "NAME x", "<ITEM", "<FXCHAIN", ">", ">", ">" }), nil, "container_in: nested FXCHAIN at depth 2 is not the track's")
  eq(cin({ "<TRACK", "NAME x", ">" }), nil, "container_in: no FX block yet")

  -- master uses MASTERFXLIST; the wrong container name is not found
  local master_chunk = B.split_lines(table.concat({
    "<MASTERTRACK", "<MASTERFXLIST", "SHOW 0", "BYPASS 0 0 0", '<JS "utility/volume" ""', "  0", ">", "WAK 0 0", ">", ">",
  }, "\n"))
  local mb, mn = extract(master_chunk, "MASTERFXLIST")
  eq(mn, 1, "extract: MASTERFXLIST parsed with JS counted")
  local nb, nerr = extract(master_chunk, "FXCHAIN")
  ok(nb == nil and nerr == "CHUNK_NO_FX_CONTAINER", "extract: missing container is an error code")
  -- a chain that never closes fails loud
  local open_chunk = B.split_lines(table.concat({ "<TRACK", "<FXCHAIN", "BYPASS 0 0 0" }, "\n"))
  local ob, oerr = extract(open_chunk, "FXCHAIN")
  ok(ob == nil and oerr == "CHUNK_UNCLOSED_CONTAINER", "extract: unclosed container is an error code")
  -- an FX block containing a single-line node must not skew the count or depth
  local inline_chunk = B.split_lines(table.concat({
    "<TRACK", "<FXCHAIN", "BYPASS 0 0 0", '<VST "A"', "  data", "<INLINE foo>", "  more", ">", "WAK 0 0", ">", ">",
  }, "\n"))
  local ib, inum = extract(inline_chunk, "FXCHAIN")
  eq(inum, 1, "extract: single-line node inside FX does not add an FX")
  ok(ib and table.concat(ib, "\n"):find("<INLINE foo>", 1, true), "extract: single-line node kept verbatim")
end)()

-- Fix 1 (2026-07-02 review): startup requeue triage. A stranded processing/
-- file must NOT re-run when it already executed (reply/archive exists) or when
-- it is stale (its CLI reported TIMEOUT long ago); a fresh crash still re-runs.
local rd = B.requeue_decision
eq(rd('{"type":"keep_audition"}',false,false,1), "discard", "never replay Keep")
eq(rd('{"type":"audition_change"}',false,false,1), "discard", "never replay preview")
local pca = B.parse_created_at
local tnow = os.time()
local fresh_cmd = '{"id":"a","created_at":"'
  .. os.date("%Y-%m-%dT%H:%M:%S", tnow - 60) .. '-04:00"}'
local stale_cmd = '{"id":"b","created_at":"'
  .. os.date("%Y-%m-%dT%H:%M:%S", tnow - 3600) .. '-04:00"}'
eq(rd(fresh_cmd, false, false, tnow), "requeue", "fresh crash re-runs")
eq(rd(stale_cmd, false, false, tnow), "discard", "stale command discarded")
eq(rd(fresh_cmd, true, false, tnow), "skip", "existing outbox reply skips requeue")
eq(rd(stale_cmd, false, true, tnow), "skip", "archive entry skips requeue")
eq(rd('{"id":"c"}', false, false, tnow), "requeue", "unknown age keeps old behavior")
eq(rd(nil, false, false, tnow), "requeue", "unreadable file keeps old behavior")
-- 2026-12-11: a command that takes REAPER down used to re-run at every launch.
eq(rd(fresh_cmd, false, false, tnow, true), "discard", "a second stranding is not re-run")
eq(rd('{"id":"c"}', false, false, tnow, true), "discard", "no created_at no longer means forever")
eq(rd(fresh_cmd, true, false, tnow, true), "skip", "an existing reply still wins over the retry mark")
ok(pca(fresh_cmd) ~= nil, "created_at parses")
ok(math.abs(pca(fresh_cmd) - (tnow - 60)) <= 1, "created_at epoch is faithful")
eq(pca('{"id":"c"}'), nil, "missing created_at is nil")

-- Fix 10 (2026-07-02 review): error-code extraction vs Windows drive letters.
-- "C:\...\bridge.lua:559: NO_FX: x" used to decode as code "C".
local ecf = B.error_code_from
eq(ecf("C:\\Users\\d\\bridge.lua:559: NO_FX: no such fx", "COMMAND_FAILED"),
   "NO_FX", "Windows path does not eat the code")
eq(ecf("/u/bridge.lua:12: BAD_JSON: eof", "COMMAND_FAILED"),
   "BAD_JSON", "POSIX path still decodes")
eq(ecf("D:\\x.lua:3: AUTH_FAILED: missing token", "BATCH_FAILED"),
   "AUTH_FAILED", "underscore codes decode")
eq(ecf("something exploded with no code", "COMMAND_FAILED"),
   "COMMAND_FAILED", "no code falls back")

-- Fix 13 (2026-07-02 review): command.id names the outbox reply file, so a
-- hostile/malformed id must fall back to the inbox filename stem.
local sid = B.safe_id
eq(sid("agent-2026-07-02T10-00-00-abcd", "fb"), "agent-2026-07-02T10-00-00-abcd",
   "normal id kept")
eq(sid("../bridge/heartbeat", "fb"), "fb", "path traversal rejected")
eq(sid("a/b", "fb"), "fb", "separator rejected")
eq(sid("x..y", "fb"), "fb", "dot-dot anywhere rejected")
eq(sid(42, "fb"), "fb", "non-string rejected")
eq(sid(nil, "fb"), "fb", "missing id falls back")

-- Capture provenance is a machine-readable contract. Callers must be able to
-- distinguish a verified isolated track from a master/full-mix fallback without
-- parsing a human-facing note.
local cp = B.capture_provenance
local isolated = cp(true, false)
eq(isolated.capture_scope, "isolated_track", "isolated capture scope")
eq(isolated.isolation_verified, true, "isolated capture verified")

local full_mix = cp(false, false)
eq(full_mix.capture_scope, "full_mix", "item-track fallback scope")
eq(full_mix.isolation_verified, false, "full-mix fallback is unverified")

local master = cp(false, true)
eq(master.capture_scope, "master_output", "master capture scope")
eq(master.isolation_verified, false, "master output is not an isolated track")

-- Fix 12 (2026-07-02 review): render locks reclaim after a generous bound.
local lv = B.lock_verdict
local lnow = os.time()
eq(lv(nil, lnow), nil, "no lock proceeds")
ok(lv({ started = lnow - 30, busy = "none" }, lnow) ~= nil, "fresh lock refuses")
eq(lv({ started = lnow - 120, busy = "none" }, lnow), nil, "stale lock reclaimed")
ok(lv({ started = lnow - 3600, busy = "render" }, lnow) ~= nil,
   "hour-old render lock still refuses (long renders are real)")
eq(lv({ started = lnow - 7 * 3600, busy = "render" }, lnow), nil,
   "ancient render lock reclaimed (power loss no longer bricks the bridge)")

-- Render-dialog-hang fix: force both required renderclosewhendone preferences
-- for a render, restore the user's setting after, and fail closed when SWS
-- cannot guarantee that no first-run modal will block the bridge.
local ear = B.ensure_render_autoclose
local rar = B.restore_render_autoclose
local rpe = B.render_preferences_error

-- No SWS -> cannot force auto-close; degrade to "not guaranteed" (caller warns).
_G.reaper.SNM_GetIntConfigVar = nil
_G.reaper.SNM_SetIntConfigVar = nil
local tok = ear()
eq(tok.guaranteed, false, "no SWS -> not guaranteed")
ok(tok.restore == nil, "no SWS -> nothing to restore")
-- 2026-12-11: the old remediation (tick two boxes in the render window)
-- could never work, since without SWS the bridge cannot read those settings.
ok(tok.reason:find("SWS extension not installed", 1, true) ~= nil,
   "no SWS reason says SWS is missing")
ok(tok.reason:find("sws-extension.org", 1, true) ~= nil,
   "no SWS reason says where to get it")
ok(rpe(tok):find("RENDER_PREFERENCES_UNSAFE", 1, true) ~= nil,
   "no SWS capture refuses before opening the render window")
eq(rar(tok), true, "no SWS restore is a harmless no-op")

-- SWS present: back the config var with a table so get/set round-trips.
local store = { renderclosewhendone = 2097156 } -- real on-disk value: bit0 clear (auto-close OFF)
_G.reaper.SNM_GetIntConfigVar = function(name, errval)
  local v = store[name]; if v == nil then return errval end; return v
end
_G.reaper.SNM_SetIntConfigVar = function(name, val) store[name] = val; return true end

-- bit0 clear -> force it on, return the original for restore, preserve other bits.
tok = ear()
eq(tok.guaranteed, true, "SWS + bit clear -> guaranteed")
eq(tok.restore, 2097156, "original value captured for restore")
eq(store.renderclosewhendone & 1, 1, "auto-close bit forced on for the render")
eq(store.renderclosewhendone, 2097157, "only bit0 flipped, other bits preserved")
rar(tok)
eq(store.renderclosewhendone, 2097156, "user's setting restored after render")

-- A fresh REAPER 7.75+ install can already auto-close but still has the new
-- save-render-statistics preference off. RENDER_STATS then opens a modal after
-- the render and blocks the bridge. Force that bit for the same bounded render.
store.renderclosewhendone = 5
tok = ear()
eq(tok.guaranteed, true, "fresh config -> render preferences guaranteed")
eq(tok.restore, 5, "fresh config captured for restore")
eq(store.renderclosewhendone, 2097157,
   "save-render-statistics and auto-close enabled together")
rar(tok)
eq(store.renderclosewhendone, 5, "fresh render preferences restored")

-- A failed SWS setter must never be reported as safe.
store.renderclosewhendone = 5
_G.reaper.SNM_SetIntConfigVar = function() return false end
tok = ear()
eq(tok.guaranteed, false, "failed render preference write is not guaranteed")
ok(rpe(tok):find("could not enable", 1, true) ~= nil,
   "failed render preference write refuses capture")

-- A failed exact restore is surfaced to the caller instead of silently
-- leaving the user's preferences changed.
store.renderclosewhendone = 5
_G.reaper.SNM_SetIntConfigVar = function(name, val)
  if val == 5 then return false end
  store[name] = val
  return true
end
tok = ear()
eq(tok.guaranteed, true, "preference write succeeds before restore failure")
local restored, restore_error = rar(tok)
eq(restored, false, "failed preference restore is reported")
ok(restore_error:find("restore", 1, true) ~= nil,
   "failed preference restore explains the invariant violation")

_G.reaper.SNM_SetIntConfigVar = function(name, val) store[name] = val; return true end

-- Both required bits already set -> leave the setting alone, nothing to restore.
store.renderclosewhendone = 2097157
tok = ear()
eq(tok.guaranteed, true, "SWS + required bits already set -> guaranteed")
ok(tok.restore == nil, "render preferences already safe -> no restore needed")
eq(store.renderclosewhendone, 2097157, "already-on value untouched")

-- config var missing (SNM returns the error sentinel) -> degrade, don't touch.
store.renderclosewhendone = nil
tok = ear()
eq(tok.guaranteed, false, "missing config var -> not guaranteed")
ok(tok.restore == nil, "missing config var -> nothing to restore")

-- P2-001: snapshot shape validation fails closed on anything malformed.
local sv = B.snapshot_validate
local good = {
  schema_version = 1,
  track = { guid = "{TRACK-A}", name = "Kick" },
  values = {
    volume = 0.5, pan = 0.0,
    fx = {
      { guid = "{FX-1}", api_index = 0, scope = "track", name = "EQ",
        enabled = true,
        parameters = { { index = 17, name = "Gain", normalized_value = 0.5 } } },
    },
  },
}
eq(sv(good), nil, "valid snapshot accepted")
ok(sv(nil) ~= nil, "nil snapshot rejected")
ok(sv({ schema_version = 2, track = good.track, values = good.values }) ~= nil,
   "unknown schema_version rejected")
ok(sv({ schema_version = 1, values = good.values }) ~= nil,
   "missing track.guid rejected")
ok(sv({ schema_version = 1, track = good.track }) ~= nil, "missing values rejected")
ok(sv({ schema_version = 1, track = good.track,
        values = { fx = { { name = "no guid" } } } }) ~= nil,
   "fx entry without guid rejected")
ok(sv({ schema_version = 1, track = good.track,
        values = { fx = { { guid = "{FX-1}",
                            parameters = { { index = 1 } } } } } }) ~= nil,
   "parameter without normalized_value rejected")

-- P2-001: restore planning restores what resolves, reports what does not, and
-- refuses a snapshot taken from a different track.
local rp = B.restore_plan
local live = {
  track_guid = "{TRACK-A}",
  fx_by_guid = { ["{FX-1}"] = { api_index = 5 } },
}
local plan = rp(good, live)
eq(#plan.unrestored, 0, "all snapshot state resolves")
eq(plan.ops[1].kind, "volume", "volume restore planned")
eq(plan.ops[1].value, 0.5, "raw D_VOL value round-trips")
eq(plan.ops[2].kind, "pan", "pan restore planned")
eq(plan.ops[3].kind, "fx_enabled", "fx enabled restore planned")
eq(plan.ops[3].api_index, 5, "restore targets the LIVE api index, not the recorded one")
eq(plan.ops[4].kind, "fx_param", "parameter restore planned")
eq(plan.ops[4].parameter_index, 17, "parameter index carried")
eq(plan.ops[4].value, 0.5, "parameter normalized value carried")

local missing_fx = rp(good, { track_guid = "{TRACK-A}", fx_by_guid = {} })
eq(#missing_fx.ops, 2, "volume and pan still restore when the FX is gone")
eq(#missing_fx.unrestored, 1, "missing FX is reported, not silently dropped")
eq(missing_fx.unrestored[1].reason, "FX_NOT_FOUND", "missing FX carries a typed reason")

local wrong_track, wrong_err = rp(good, { track_guid = "{TRACK-B}", fx_by_guid = {} })
ok(wrong_track == nil and wrong_err:find("SNAPSHOT_TRACK_MISMATCH", 1, true),
   "snapshot for another track refuses to plan")

-- A snapshot with no volume/pan recorded must not invent writes for them.
local sparse = {
  schema_version = 1,
  track = { guid = "{TRACK-A}" },
  values = { fx = {} },
}
eq(sv(sparse), nil, "sparse snapshot is valid")
local sparse_plan = rp(sparse, live)
eq(#sparse_plan.ops, 0, "nothing recorded, nothing written")
eq(#sparse_plan.unrestored, 0, "nothing recorded, nothing to report")

-- P2-002: preview state verdicts drive the whole lifecycle (active refusal,
-- token gating, expiry recovery).
local psv = B.preview_state_verdict
local pstate = { preview_token = "pv-1", expires_epoch = 1000 }
eq(psv(nil, nil, 500), "none", "no state file means no preview")
eq(psv({}, nil, 500), "none", "state without a token is no preview")
eq(psv(pstate, nil, 500), "active", "live preview with no token supplied is active")
eq(psv(pstate, "pv-1", 500), "active", "matching token is active")
eq(psv(pstate, "pv-2", 500), "token_mismatch", "wrong token is typed, not ignored")
eq(psv(pstate, "pv-1", 1001), "expired", "past expires_epoch is expired")
eq(psv(pstate, "pv-2", 1001), "expired", "expiry outranks token mismatch (restore first)")

-- P2-002: every identity field the diagnosis supplied must still match, or
-- the preview refuses with STALE_IDENTITY and mutates nothing.
local ptv = B.preview_target_verdict
local target = {
  track_guid = "{T}", track_name = "Kick",
  fx_guid = "{F}", fx_index = 2, fx_scope = "track", fx_name = "EQ",
  parameter_index = 17, parameter_name = "Gain",
}
local live_ok = {
  track_name = "Kick",
  fx = { index = 2, scope = "track", name = "EQ" },
  parameter_name = "Gain",
}
eq(ptv(target, live_ok), nil, "matching identities pass")
ok(ptv(target, { track_name = "Kick Copy", fx = live_ok.fx, parameter_name = "Gain" })
     :find("STALE_IDENTITY", 1, true),
   "renamed track refuses")
ok(ptv(target, { track_name = "Kick", fx = nil }):find("STALE_IDENTITY", 1, true),
   "deleted FX refuses")
ok(ptv(target, { track_name = "Kick",
                 fx = { index = 3, scope = "track", name = "EQ" },
                 parameter_name = "Gain" }):find("STALE_IDENTITY", 1, true),
   "moved FX refuses")
ok(ptv(target, { track_name = "Kick",
                 fx = { index = 2, scope = "input", name = "EQ" },
                 parameter_name = "Gain" }):find("STALE_IDENTITY", 1, true),
   "scope change refuses")
ok(ptv(target, { track_name = "Kick",
                 fx = { index = 2, scope = "track", name = "Compressor" },
                 parameter_name = "Gain" }):find("STALE_IDENTITY", 1, true),
   "renamed FX refuses")
ok(ptv(target, { track_name = "Kick", fx = live_ok.fx, parameter_name = "Q" })
     :find("STALE_IDENTITY", 1, true),
   "renamed parameter refuses")
local volume_target = { track_guid = "{T}", track_name = "Kick" }
eq(ptv(volume_target, { track_name = "Kick" }), nil,
   "track-level target needs no FX identity")

-- P2-002: commit restores the baseline value from the snapshot, then
-- re-applies inside one undo block; the baseline lookup is pure.
local btv = B.baseline_target_value
local snap = {
  values = {
    volume = 0.5, pan = -0.1,
    fx = {
      { guid = "{F}", enabled = true,
        parameters = { { index = 17, normalized_value = 0.44 } } },
    },
  },
}
eq(btv(snap, {}, "set_track_volume"), 0.5, "volume baseline from raw D_VOL")
eq(btv(snap, {}, "set_track_pan"), -0.1, "pan baseline")
eq(btv(snap, { fx_guid = "{F}" }, "set_fx_bypass"), true, "bypass baseline is enabled state")
eq(btv(snap, { fx_guid = "{F}", parameter_index = 17 }, "set_fx_param"), 0.44,
   "parameter baseline by fx guid + index")
local missing_param, mp_err = btv(snap, { fx_guid = "{F}", parameter_index = 3 }, "set_fx_param")
ok(missing_param == nil and mp_err:find("SNAPSHOT_MISSING_TARGET", 1, true),
   "unrecorded parameter refuses to commit")
local missing_fx2, mf_err = btv(snap, { fx_guid = "{GONE}" }, "set_fx_bypass")
ok(missing_fx2 == nil and mf_err:find("SNAPSHOT_MISSING_TARGET", 1, true),
   "unrecorded FX refuses to commit")

-- P3-002: expected_capture_scope mirrors command_capture_track_audio's
-- isolate decision (isolate = non-master with zero media items).
local ecs = B.expected_capture_scope
eq(ecs(true, 0), "master_output", "master is master_output regardless of items")
eq(ecs(true, 5), "master_output", "master with items still master_output")
eq(ecs(false, 0), "isolated_track", "item-less routing track isolates")
eq(ecs(false, nil), "isolated_track", "nil item count treated as zero")
eq(ecs(false, 3), "full_mix", "item track renders the full mix")

-- Simulate a render exception after the temporary write.
;(function()
  local api, old_gate = reaper, B.config.allow_audio_writes
  B.config.allow_audio_writes = true
  local journal=""
  local value, writes, undo = .5, 0, 0
  local top, previous = "Prior edit", .5
  _G.reaper = {
    GetExtState=function() return journal end, SetExtState=function(_,_,s) journal=s end,
    DeleteExtState=function() journal="" end,
    EnumProjects=function() return "p" end, GetProjectStateChangeCount=function() return 4 end,
    GetPlayState=function() return 0 end, GetMasterTrack=function() return "m" end,
    GetTrackGUID=function(t) return t end, CountTracks=function() return 1 end,
    GetTrack=function() return "t" end, GetTrackName=function() return true,"Bass" end,
    TrackFX_GetCount=function() return 1 end, TrackFX_GetFXName=function() return true,"EQ" end,
    TrackFX_GetFXGUID=function() return "f" end, TrackFX_GetEnabled=function() return true end,
    TrackFX_GetOffline=function() return false end, TrackFX_GetNumParams=function() return 1 end,
    TrackFX_GetParamName=function() return true,"Gain" end, GetFXEnvelope=function() end,
    TrackFX_GetParamNormalized=function() return value end,
    TrackFX_SetParamNormalized=function(_,_,_,v) writes=writes+1 value=v return true end,
    TrackFX_EndParamEdit=function() end,
    genGuid=function() return "fixture" end,
    Undo_OnStateChangeEx=function() previous=value end,
    Undo_CanUndo2=function() return top end,
    Undo_DoUndo2=function()
      eq(top,"Preview audition: fixture","only undo the preview")
      value,top,undo=previous,"Prior edit",undo-1
      return 1
    end,
    TrackFX_GetFormattedParamValue=function() return true,tostring(value) end,
    CountMediaItems=function() error("render failed") end,
    Undo_BeginBlock=function() undo=undo+1 end, Undo_EndBlock=function(label) top=label end,
  }
  local p={expected_project="p",expected_revision=4, expected_session=B.loaded_at,
    target_track_name="master",listening=true,start_seconds=0,duration_seconds=1,
    output_file="test.wav",before=.5,proposed_value=.6,
    target={track_guid="t",track_name="Bass",fx_guid="f",fx_index=0,fx_scope="track",
            fx_name="EQ",parameter_index=0,parameter_name="Gain"}}
  local success, err=pcall(B.handlers.audition_change,{payload=p})
  ok(not success and tostring(err):find("render failed"),tostring(err))
  eq(value,.5,"baseline after failure")
  eq(writes,1,"native undo restored the plugin without another write")
  eq(undo,0,"no remaining preview undo")
  eq(top,"Prior edit","prior entry preserved")
  local finish=reaper.Undo_EndBlock
  reaper.Undo_EndBlock=function() undo=undo-1 end
  ok(not pcall(B.handlers.audition_change,{payload=p}),"render failure without undo entry")
  eq(top,"Prior edit","never undo a different edit")
  eq(value,.5,"manual restoration if undo unavailable")
  reaper.Undo_EndBlock=finish
  eq(journal,"","rollback clears journal")
  journal=json.encode(p)
  value=.6
  B.recover_audition()
  eq(value,.5,"recover after interruption")
  eq(journal,"","recovery cleared")
  p.expires=os.time()+60
  value=.7
  ok(not pcall(B.handlers.keep_audition,{payload=p}),"refuse intervening edit")
  eq(value,.7,"preserve intervening edit")
  value=.5
  p.expected_revision=4
  B.handlers.keep_audition({payload=p})
  eq(value,.6,"verified Keep")
  eq(top,"Keep audition: Bass / Gain","named Keep entry")
  eq(undo,1,"single undo")
  ok(not pcall(B.handlers.keep_audition,{payload=p}),"refuse duplicate Keep")
  value=.5
  p.expires=1
  ok(not pcall(B.handlers.keep_audition,{payload=p}),"expired")
  eq(undo,1,"no extra undo")
  _G.reaper, B.config.allow_audio_writes = api, old_gate
end)()

-- Strict listening must reject a stale project and unresolved sources before
-- adjusting any solo, FX or render preference. Exercise recovery in one tick.
;(function()
  local api, old_gate = reaper, B.config.allow_audio_writes
  local revision, online, attempts = 1, false, 0
  B.config.allow_audio_writes = true
  _G.reaper = {
    GetMasterTrack = function() return "m" end,
    GetPlayState = function() return 0 end,
    GetProjectStateChangeCount = function() return revision end,
    EnumProjects = function() return "p" end,
    CountMediaItems = function() return 2 end,
    GetMediaItem = function(_,i) return i end,
    GetActiveTake = function(i) return i end,
    TakeIsMIDI = function(i) return i == 1 end,
    GetMediaItemTake_Source = function() return "wave" end,
    GetMediaSourceSampleRate = function() return online and 48000 or 0 end,
    Main_OnCommand = function(id)
      eq(id,40101,"only media recovery permitted before capture")
      attempts = attempts+1
      if attempts==2 then online = true end
    end,
    GetSetProjectInfo = function() error("REACHED_RENDER_SETUP") end,
  }
  local payload={target_track_name="master",start_seconds=0,duration_seconds=8,
    output_file="listen.wav",listening=true,expected_revision=2,expected_project="p"}
  local function refuse(code)
    local success, detail = pcall(B.handlers.capture_track_audio, {payload=payload})
    ok(not success and tostring(detail):find(code,1,true), "expected "..code.." got "..tostring(detail))
  end
  refuse("LISTEN_STALE")
  eq(attempts,0,"stale identity causes no action")
  revision=2
  refuse("MEDIA_OFFLINE")
  refuse("REACHED_RENDER_SETUP")
  refuse("REACHED_RENDER_SETUP")
  eq(attempts,2,"no reconnect needed for loaded media or MIDI")
  local mute = 0
  reaper.GetTrackGUID = function(t) return t end
  reaper.CountTracks = function() return 1 end
  reaper.GetTrack = function() return "bass" end
  reaper.CountTrackEnvelopes = function() return 0 end
  reaper.GetMediaTrackInfo_Value = function() return mute end
  reaper.SetMediaTrackInfo_Value = function(_,_,v) mute = v end
  payload.exclude_guid = "bass"
  payload.expected_session = B.loaded_at
  local success, detail = pcall(B.handlers.capture_without, {payload=payload})
  ok(not success and tostring(detail):find("REACHED_RENDER_SETUP",1,true), tostring(detail))
  eq(mute,0,"mix-minus restores after render failure")
  payload.duration_seconds=9
  refuse("LISTEN_BLOCKED")
  _G.reaper, B.config.allow_audio_writes = api, old_gate
end)()

-- The three-way gate split (2026-09-02). Precedence is the contract: a
-- specific key wins in BOTH directions, and an absent one falls back to
-- allow_risk_level_3 so every config written before the split behaves as it
-- always did.
;(function()
local saved = {}
for _, k in ipairs({ "allow_risk_level_3", "allow_audio_writes",
                     "allow_project_save", "allow_preference_writes" }) do
  saved[k] = B.config[k]
  B.config[k] = nil
end

B.config.allow_risk_level_3 = true
ok(B.gate.allows("allow_audio_writes"), "legacy key still opens audio writes")
ok(B.gate.allows("allow_project_save"), "legacy key still opens project save")
B.config.allow_risk_level_3 = false
ok(not B.gate.allows("allow_audio_writes"), "legacy key off still closes it")

-- The case David asked for: measure without granting project overwrites.
B.config.allow_audio_writes = true
ok(B.gate.allows("allow_audio_writes"), "capture can be allowed on its own")
ok(not B.gate.allows("allow_project_save"),
   "...without opening save_project")
ok(not B.gate.allows("allow_preference_writes"),
   "...or preference writes")

-- And the reverse: one gate closed on an otherwise-open config.
B.config.allow_risk_level_3 = true
B.config.allow_audio_writes = nil
B.config.allow_project_save = false
ok(B.gate.allows("allow_audio_writes"), "fallback still opens the others")
ok(not B.gate.allows("allow_project_save"),
   "a specific false overrides an open fallback")

-- Only booleans count. A string "true" in hand-edited JSON must not read as
-- permission; it falls through to the fallback instead.
B.config.allow_project_save = "true"
ok(B.gate.allows("allow_project_save"),
   "a non-boolean falls back rather than being coerced")
B.config.allow_risk_level_3 = false
ok(not B.gate.allows("allow_project_save"),
   "...and the fallback is what decides it")

ok(B.gate.hint("allow_audio_writes"):find('"allow_audio_writes": true', 1, true) ~= nil,
   "the hint also names the config edit, for installs without setup/install.py (ReaPack)")
ok(B.gate.hint("allow_audio_writes"):find("--allow-audio-writes", 1, true) ~= nil,
   "the refusal hint names the installer flag that fixes it")

for k, v in pairs(saved) do B.config[k] = v end
end)()

-- P3-002: preflight verdict covers every gate combination.
local pv = B.preflight_verdict
local v = pv(false, true, true)
eq(v.capture_allowed, false, "risk gate off blocks capture")
eq(v.blockers[1].code, "capture_gated", "risk gate blocker is typed")
-- The message used to say "restart REAPER (there is no reload command)", which
-- was wrong: reload_bridge re-reads bridge_config.json. Users acted on it.
ok(v.blockers[1].message:find("reload_bridge", 1, true) ~= nil,
   "the gate blocker points at reload_bridge, not only a REAPER restart")
eq(#v.warnings, 0, "autoclose on: no warning")
v = pv(true, true, true)
eq(v.capture_allowed, true, "all green allows capture")
eq(#v.blockers, 0, "all green: no blockers")
eq(#v.warnings, 0, "all green: no warnings")
v = pv(true, true, false)
eq(v.capture_allowed, true, "SWS can force autoclose: allowed")
eq(#v.warnings, 0, "SWS can force autoclose: no hang warning")
v = pv(true, false, nil)
eq(v.capture_allowed, false, "no SWS fails closed before capture")
eq(v.blockers[1].code, "render_preferences_unavailable",
   "no SWS reports the render preference blocker")
v = pv(true, true, nil)
eq(v.capture_allowed, false, "unreadable render preferences fail closed")
eq(v.blockers[1].code, "render_preferences_unavailable",
   "unreadable render preferences report a blocker")
v = pv(false, false, nil)
eq(v.capture_allowed, false, "gated + no SWS: blocked")
ok(#v.blockers == 2 and #v.warnings == 0, "gated + no SWS: both blockers")

-- offlineinact (2026-09-01). REAPER unloading media when it loses focus makes
-- every backgrounded read see unloaded sources -- and EVERY bridge command is
-- backgrounded, because the CLI, the MCP server and the console sidecar are
-- all other processes. It warns rather than blocks: it is proven to affect
-- reads, not proven to break a render.
v = pv(true, true, true, true)
eq(v.capture_allowed, true, "offline-when-inactive warns, it does not block")
eq(v.warnings[1].code, "media_offline_when_inactive",
   "offline-when-inactive warning is typed")
v = pv(true, true, true, false)
eq(#v.warnings, 0, "preference off: no warning")
-- Unreadable must not masquerade as off. nil is 'we do not know', and a
-- reassuring silence there is exactly the failure this field exists to stop.
v = pv(true, true, true, nil)
eq(#v.warnings, 0, "unknown preference stays silent rather than guessing")
-- The warning survives alongside a blocker; it is not swallowed by one.
v = pv(false, true, true, true)
eq(v.capture_allowed, false, "a blocker still blocks with the warning present")
eq(v.warnings[1].code, "media_offline_when_inactive",
   "the warning is reported even when capture is blocked")

-- Folder subtree resolution. A folder parent has zero media items, so it takes
-- the item-less isolation path; soloing it ALONE mutes the children that feed
-- it and the bus renders digital silence at every cursor position. Measured on
-- god-knows.rpp 2026-08-11: "Geets" (a folder over two guitar takes) captured
-- RMS -156 dB at bar 6 and byte-identically at bar 44.
local fd = B.folder_descendants

-- The real project that exposed this: Geets opens a folder over tracks 2 and 3,
-- track 3 closes it; Drum Buss opens over 6..13, track 13 closes it.
local god_knows = { 1, 0, -1, 0, 1, 0, 0, 0, 0, 0, 0, 0, -1 }
local geets = fd(god_knows, 1)
eq(#geets, 2, "Geets has two children")
eq(geets[1], 2, "first guitar take")
eq(geets[2], 3, "second guitar take, which also closes the folder")

local drums = fd(god_knows, 5)
eq(#drums, 8, "Drum Buss holds eight children")
eq(drums[1], 6, "Drum Buss starts at Kick")
eq(drums[8], 13, "Drum Buss ends at the track that closes it")

-- Not a folder: an ordinary track and a closing track own nobody.
eq(#fd(god_knows, 2), 0, "an ordinary track has no descendants")
eq(#fd(god_knows, 3), 0, "a closing track has no descendants")
eq(#fd(god_knows, 4), 0, "a standalone track has no descendants")

-- Nesting: one closer can shut several levels at once, which is why the walk
-- accumulates depth instead of counting a single matching close.
local nested = { 1, 1, 0, -2, 0 }
local outer = fd(nested, 1)
eq(#outer, 3, "outer folder owns the inner folder and everything in it")
eq(outer[3], 4, "the multi-level closer belongs to the outer folder")
eq(#fd(nested, 2), 2, "inner folder owns only its own children")
ok(fd(nested, 2)[2] == 4, "the shared closer also ends the inner folder")

-- A folder left open at the end of the project must not run off the array.
local unterminated = { 1, 0, 0 }
eq(#fd(unterminated, 1), 2, "an unclosed folder stops at the last track")
eq(#fd({}, 1), 0, "an empty project is not an error")
eq(#fd(god_knows, 99), 0, "an out-of-range index is not an error")

-- The provenance note must say WHICH kind of isolation happened. A folder
-- capture includes the children's FX by definition; a Kontakt-style routing
-- stem does not have children at all.
local folder_capture = cp(true, false, 2)
eq(folder_capture.capture_scope, "isolated_track", "folder capture is isolated")
eq(folder_capture.isolation_verified, true, "folder capture is verified")
eq(folder_capture.folder_children, 2, "folder capture reports its child count")
ok(folder_capture.note:find("FOLDER", 1, true) ~= nil,
   "folder capture note names the folder case")
ok(cp(true, false, 0).note:find("Kontakt", 1, true) ~= nil,
   "a childless routing stem keeps the original note")

-- MIDI velocity editing. Notes are addressed by (ppq, pitch) precisely so a
-- request built against a stale read fails loudly instead of writing a
-- velocity onto whatever note happens to sit at that index now.
local vp = B.velocity_plan
local take = {
  { index = 0, ppq = 0, pitch = 24, velocity = 127 },
  { index = 1, ppq = 0, pitch = 54, velocity = 127 },
  { index = 2, ppq = 480, pitch = 24, velocity = 127 },
}

local clean = vp(take, { { ppq = 0, pitch = 24, velocity = 112 },
                         { ppq = 480, pitch = 24, velocity = 107 } })
eq(#clean.plan, 2, "both requested notes resolve")
eq(#clean.missing, 0, "nothing missing")
eq(clean.plan[1].index, 0, "the plan carries the take index, not the row number")
eq(clean.plan[1].from, 127, "the plan records what the note was")
eq(clean.plan[2].index, 2, "the second row resolves to its own note")

-- The whole point of position addressing: a note that moved is a miss, and a
-- miss names the row so the caller can see WHICH note went.
local moved = vp(take, { { ppq = 0, pitch = 24, velocity = 112 },
                         { ppq = 481, pitch = 24, velocity = 107 } })
eq(#moved.plan, 1, "the note that is still there still resolves")
eq(#moved.missing, 1, "the moved note is a miss, not a silent skip")
eq(moved.missing[1].row, 2, "the miss names its row")
eq(moved.missing[1].ppq, 481, "the miss names the tick it looked at")

-- Pitch is half the key: same tick, wrong drum, is a miss too.
eq(#vp(take, { { ppq = 0, pitch = 26, velocity = 100 } }).missing, 1,
   "the right tick on the wrong pitch is still a miss")

-- Stacked notes are refused, not picked between. Writing to one of two notes
-- the caller never distinguished is a silent wrong answer.
local stacked = { { index = 0, ppq = 0, pitch = 24, velocity = 127 },
                  { index = 1, ppq = 0, pitch = 24, velocity = 90 } }
local amb = vp(stacked, { { ppq = 0, pitch = 24, velocity = 110 } })
eq(#amb.plan, 0, "a stacked pair produces no plan")
eq(#amb.ambiguous, 1, "a stacked pair is reported as ambiguous")

-- Two rows aiming at one note is the same failure from the other direction.
local twice = vp(take, { { ppq = 0, pitch = 24, velocity = 110 },
                         { ppq = 0, pitch = 24, velocity = 96 } })
eq(#twice.plan, 1, "the first row claims the note")
eq(#twice.ambiguous, 1, "the second row is refused rather than overwriting it")

-- MIDI velocity 0 is a note-off, not a quiet note.
local bad = vp(take, { { ppq = 0, pitch = 24, velocity = 0 },
                       { ppq = 0, pitch = 54, velocity = 128 },
                       { ppq = 480, pitch = 24, velocity = "loud" } })
eq(#bad.invalid, 3, "0, 128 and a non-number are all refused")
eq(#bad.plan, 0, "an out-of-range velocity contributes nothing to the plan")

eq(#vp(take, {}).plan, 0, "an empty request is not an error")
eq(#vp({}, { { ppq = 0, pitch = 24, velocity = 100 } }).missing, 1,
   "an empty take misses everything rather than erroring")

-- The summary is what makes a 400-note edit readable, so it has to be right
-- about the numbers it collapses.
local vs = B.velocity_summary
local summary = vs({
  { pitch = 26, velocity = 100 },
  { pitch = 24, velocity = 112 },
  { pitch = 24, velocity = 108 },
  { pitch = 24, velocity = 107 },
})
eq(#summary, 2, "one row per pitch")
eq(summary[1].pitch, 24, "rows are sorted by pitch, not by first appearance")
eq(summary[1].count, 3, "the count is the number of hits on that pitch")
eq(summary[1].min, 107, "min")
eq(summary[1].max, 112, "max")
eq(summary[1].mean, 109, "mean")
eq(summary[2].count, 1, "a single hit summarises as itself")
eq(summary[2].min, summary[2].max, "and its min equals its max")
eq(#vs({}), 0, "an empty take summarises to nothing")

-- position_plan: the timing engine's write path. Moving notes rewrites the very
-- key notes are addressed by, so this bucketing carries a hazard velocity
-- writes do not, and the destination-collision cases below are the point.
local pp = B.position_plan
local function take(...)
  local out = {}
  for i, n in ipairs({ ... }) do
    out[i] = { index = i - 1, ppq = n[1], pitch = n[2], end_ppq = n[3] or (n[1] + 120),
               velocity = n[4] or 100 }
  end
  return out
end

local base = take({ 0, 24 }, { 480, 24 }, { 960, 38 })

local r = pp(base, {
  { ppq = 0,   pitch = 24, new_ppq = 5,   new_end_ppq = 125 },
  { ppq = 480, pitch = 24, new_ppq = 474, new_end_ppq = 594 },
})
eq(#r.plan, 2, "both addressable notes resolve")
eq(#r.missing + #r.ambiguous + #r.invalid + #r.collisions, 0, "and nothing else fires")
eq(r.plan[1].index, 0, "the plan carries the take index, not the row number")
eq(r.plan[1].to_ppq, 5, "the requested start is kept")
eq(r.plan[1].to_end_ppq, 125, "and so is the requested end")
eq(r.plan[2].ppq, 480, "the source key is kept so the caller can report the move")

-- A note the take does not hold is missing, not silently skipped: the caller
-- refuses the whole pass on it, because a partial timing pass drifts in and
-- out of feel.
r = pp(base, { { ppq = 7, pitch = 24, new_ppq = 8, new_end_ppq = 128 } })
eq(#r.missing, 1, "an unmatched source lands in missing")
eq(#r.plan, 0, "and contributes nothing to the plan")

-- Two notes stacked on one tick and pitch cannot be told apart, so neither is
-- guessed at. Same stance as velocity_plan.
local stacked = take({ 0, 24 }, { 0, 24 })
r = pp(stacked, { { ppq = 0, pitch = 24, new_ppq = 10, new_end_ppq = 130 } })
eq(#r.ambiguous, 1, "a doubled source tick+pitch is ambiguous")
eq(#r.plan, 0, "and is never moved on a guess")

-- Addressing the same note twice is the caller contradicting itself.
r = pp(base, {
  { ppq = 0, pitch = 24, new_ppq = 5,  new_end_ppq = 125 },
  { ppq = 0, pitch = 24, new_ppq = 9,  new_end_ppq = 129 },
})
eq(#r.ambiguous, 1, "the second row addressing one note is ambiguous")
eq(#r.plan, 1, "the first row still planned")

-- Geometry the take cannot hold.
r = pp(base, { { ppq = 0, pitch = 24, new_ppq = -1, new_end_ppq = 100 } })
eq(#r.invalid, 1, "a negative destination is invalid")
r = pp(base, { { ppq = 0, pitch = 24, new_ppq = 100, new_end_ppq = 100 } })
eq(#r.invalid, 1, "a zero-length note is invalid")
r = pp(base, { { ppq = 0, pitch = 24, new_ppq = 100, new_end_ppq = 50 } })
eq(#r.invalid, 1, "an end before its start is invalid")
r = pp(base, { { ppq = 0, pitch = 24, new_ppq = nil, new_end_ppq = 50 } })
eq(#r.invalid, 1, "a missing destination is invalid")

-- The collision guard. Two moved notes converging on one tick would leave a
-- take no later read can address, which is exactly how a timing pass poisons
-- the next one.
r = pp(base, {
  { ppq = 0,   pitch = 24, new_ppq = 240, new_end_ppq = 360 },
  { ppq = 480, pitch = 24, new_ppq = 240, new_end_ppq = 360 },
})
eq(#r.collisions, 1, "two moved notes landing on one tick+pitch collide")

-- A moved note landing on a note the request left alone is the same hazard
-- wearing the other face, and is caught even though no row mentions the victim.
r = pp(base, { { ppq = 0, pitch = 24, new_ppq = 480, new_end_ppq = 600 } })
eq(#r.collisions, 1, "moving onto an untouched note collides")

-- Two untouched notes already stacked on one tick and pitch are a pre-existing
-- condition, not a hazard this request created. A write that leaves them alone
-- must not be refused over them: a take carrying stacked duplicates would
-- otherwise reject every timing pass, including ones that never go near them.
local with_stack = take({ 0, 24 }, { 0, 24 }, { 480, 24 }, { 960, 38 })
r = pp(with_stack, { { ppq = 960, pitch = 38, new_ppq = 950, new_end_ppq = 1070 } })
eq(#r.collisions, 0, "an untouched stacked pair never collides with itself")
eq(#r.plan, 1, "and the unrelated move plans normally")

-- But the stack is still a protected destination: a moved note landing on it
-- collides, once per note it would bury.
r = pp(with_stack, { { ppq = 480, pitch = 24, new_ppq = 0, new_end_ppq = 120 } })
eq(#r.collisions, 2, "moving onto a stacked pair collides with each buried note")
eq(#r.plan, 1, "the move itself still plans; the caller refuses on the collisions")

-- Same tick, different pitch is a chord, not a collision: a kick and a crash
-- share the downbeat on every heavy record ever made.
r = pp(base, { { ppq = 960, pitch = 38, new_ppq = 0, new_end_ppq = 120 } })
eq(#r.collisions, 0, "a different pitch on the same tick is a chord, not a collision")
eq(#r.plan, 1, "and it plans normally")

-- Swapping two notes past each other is legal: neither destination is occupied
-- once both moves are taken together.
r = pp(base, {
  { ppq = 0,   pitch = 24, new_ppq = 480, new_end_ppq = 600 },
  { ppq = 480, pitch = 24, new_ppq = 0,   new_end_ppq = 120 },
})
eq(#r.collisions, 0, "two notes trading places do not collide")
eq(#r.plan, 2, "and both are planned")

eq(#pp(base, {}).plan, 0, "an empty request plans nothing")

-- Send modes go over the wire as names because REAPER's ints skip 2; anything
-- unnamed must come back nil so create_send can refuse it rather than sending
-- post-fader by accident.
local smv = B.send_mode_value
eq(smv("post_fader"), 0, "post_fader is REAPER's 0")
eq(smv("pre_fx"), 1, "pre_fx is REAPER's 1")
eq(smv("pre_fader"), 3, "pre_fader is REAPER's 3, not 2")
eq(smv("prefader"), nil, "an unnamed mode is rejected, not guessed at")

-- get_track_routing reads the same modes back by name. Two tables holding one
-- fact drift, so assert they are exact inverses rather than trusting the eye.
local smn = B.send_mode_names
for _, name in ipairs({ "post_fader", "pre_fx", "pre_fader" }) do
  eq(smn[smv(name)], name, name .. " survives the write/read round trip")
end
local named = 0
for value, name in pairs(smn) do
  eq(smv(name), value, "the read table's " .. name .. " matches the write path")
  named = named + 1
end
eq(named, 3, "exactly three modes are named on both sides")
eq(smn[2], nil, "REAPER's unused 2 is named on neither side")

-- save_project refuses a project with no file rather than letting REAPER open a
-- Save As dialog, which would block the defer loop until a human clicked it.
-- Refusing is the whole point, so the empty cases must not fall through.
local ste = B.save_target_error
eq(ste("C:\\media\\song.rpp"), nil, "a real project path saves")
eq(ste("/home/d/song.rpp"), nil, "a POSIX project path saves")
ok(ste(""):find("SAVE_UNSAFE", 1, true) ~= nil,
   "an empty path refuses before REAPER can open a dialog")
ok(ste(nil):find("SAVE_UNSAFE", 1, true) ~= nil, "a nil path refuses too")
ok(ste(nil):find("save it once", 1, true) ~= nil,
   "the refusal says how to make it saveable")

-- RENDER_FILE is the directory and RENDER_PATTERN the filename. render used to
-- write the whole path into RENDER_FILE and never set the pattern, so it
-- reported a path REAPER had not written. Both callers now split the same way.
local srt = B.split_render_target
local d1, p1 = srt("/tmp/renders/mix_take3.wav")
eq(d1, "/tmp/renders", "a full path yields its directory")
eq(p1, "mix_take3", "and its filename, stripped of .wav")
local d2, p2 = srt("mix_take3.wav")
eq(d2, "", "a bare filename has no directory")
eq(p2, "mix_take3", "and still strips .wav")
local d3, p3 = srt([[C:\media\working\smoke.wav]])
eq(d3, [[C:\media\working]], "a Windows path splits on the backslash")
eq(p3, "smoke", "and strips .wav there too")
-- The extension comes from the sink format, so a pattern that kept .wav would
-- render "name.wav.wav"; anything else is left alone.
eq(select(2, srt("/tmp/stem.flac")), "stem.flac", "a non-wav extension is left intact")
eq(select(2, srt("/tmp/no_extension")), "no_extension", "an extensionless name is unchanged")

-- Parity with the split capture ran inline before the helper existed. Capture
-- is the one path already proven against live renders, so the helper is only
-- safe if it still agrees with it on every shape.
local function old_capture_split(output_file)
  local dir, name = output_file:match("^(.*)[/\\]([^/\\]+)$")
  if not dir then dir, name = "", output_file end
  return dir, (name:gsub("%.wav$", ""))
end
for _, sample in ipairs({
  "/tmp/renders/mix_take3.wav", "mix_take3.wav", [[C:\media\working\smoke.wav]],
  "/tmp/stem.flac", "/tmp/no_extension", "bare",
}) do
  local od, op = old_capture_split(sample)
  local nd, np = srt(sample)
  eq(nd, od, "helper matches capture's old directory for " .. sample)
  eq(np, op, "helper matches capture's old pattern for " .. sample)
end

-- reload_bridge: the refusal logic is pure and must fail toward keeping the
-- running bridge. A compile failure refuses (handing over to a broken file
-- kills the bridge for a typo); an active preview refuses (the fresh
-- instance's startup recovery would silently cancel it).
local rv = B.reload_verdict
eq(rv(true, nil, false), nil, "clean compile, no preview: reload may proceed")
local compile_refusal = rv(false, "bridge.lua:12: '=' expected near 'end'", false)
ok(compile_refusal:find("^RELOAD_COMPILE_FAILED") ~= nil, "compile failure refuses")
ok(compile_refusal:find("'=' expected", 1, true) ~= nil,
   "refusal carries the compiler's own message")
local preview_refusal = rv(true, nil, true)
ok(preview_refusal:find("^RELOAD_BLOCKED") ~= nil, "active preview refuses")
ok(preview_refusal:find("cancel_preview", 1, true) ~= nil,
   "preview refusal names the way out")
ok(rv(false, "err", true):find("^RELOAD_BLOCKED") ~= nil,
   "preview refusal wins over compile: resolve the preview first")
eq(B.error_code_from(compile_refusal, "COMMAND_FAILED"), "RELOAD_COMPILE_FAILED",
   "compile refusal parses into a structured error code")
eq(B.error_code_from(preview_refusal, "COMMAND_FAILED"), "RELOAD_BLOCKED",
   "preview refusal parses into a structured error code")

-- Musical automation phase 1: inclusive boundaries and independent neighbors
-- are pure, so prove them without creating an envelope in REAPER.
local auto = B.automation
local envelope_points = {
  { time = 9, value = 0.1, shape = 0, tension = 0, selected = false, enumeration_order = 1 },
  { time = 10, value = 0.2, shape = 0, tension = 0, selected = false, enumeration_order = 2 },
  { time = 15, value = 0.3, shape = 1, tension = 0, selected = true, enumeration_order = 3 },
  { time = 20, value = 0.4, shape = 0, tension = 0, selected = false, enumeration_order = 4 },
  { time = 21, value = 0.5, shape = 0, tension = 0, selected = false, enumeration_order = 5 },
}
local in_range, neighbor_before, neighbor_after = auto.select_range(
  envelope_points, 10, 20, true)
eq(#in_range, 3, "automation range includes both exact boundaries")
eq(in_range[1].time, 10, "inclusive automation start is retained")
eq(in_range[3].time, 20, "inclusive automation end is retained")
eq(neighbor_before.time, 9, "nearest point before range is reported")
eq(neighbor_after.time, 21, "nearest point after range is reported")

local drifted_boundary = {
  { time = 20 + 1.4e-9, value = 0.4, shape = 0, tension = 0,
    selected = false, enumeration_order = 1 },
  { time = 20 + 1e-5, value = 0.5, shape = 0, tension = 0,
    selected = false, enumeration_order = 2 },
}
local drifted_inside, _, drifted_after = auto.select_range(
  drifted_boundary, 10, 20, true)
eq(#drifted_inside, 1, "nanosecond marker/envelope drift stays on inclusive boundary")
eq(drifted_after.time, 20 + 1e-5, "a materially later point remains an outside neighbor")

local duplicate_points = {
  { time = 4, value = 0.2000000001, shape = 0, tension = 0,
    selected = false, enumeration_order = 7, automation_item_id = "underlying" },
  { time = 4, value = 0.8, shape = 1, tension = 0.25,
    selected = true, enumeration_order = 8, automation_item_id = "item:0/pool:2" },
}
local canonical_a, hash_a, duplicates_a = auto.canonicalize(duplicate_points,
  function(time) return time end)
eq(canonical_a[1].enumeration_order, 7,
   "duplicate-time response preserves REAPER enumeration order")
eq(canonical_a[1].qn_tick, 3840, "canonical time is quantized to 1/960 QN")
eq(canonical_a[1].value_tick, 200000, "canonical value is quantized to 1e-6")
eq(#duplicates_a, 1, "duplicate-time points are explicitly reported")
eq(duplicates_a[1].enumeration_order[2], 8,
   "duplicate report carries REAPER enumeration order")
local _, hash_b = auto.canonicalize({ duplicate_points[2], duplicate_points[1] },
  function(time) return time end)
eq(hash_b, hash_a, "equal-time point reordering leaves canonical hash stable")
eq(auto.hash_text(""), "fnv1a32:811c9dc5", "empty envelope hash is stable")

-- Handler-level offline proof: GetFXEnvelope's create flag stays false, an
-- absent envelope is a successful empty read, and an existing envelope merges
-- base + automation-item points without moving inclusive boundaries.
_G.reaper.GetMasterTrack = function() return "master-object" end
_G.reaper.CountTracks = function() return 1 end
_G.reaper.GetTrack = function() return "automation-track" end
_G.reaper.GetTrackGUID = function(track)
  return track == "automation-track" and "{AUTO-TRACK}" or "{MASTER}"
end
_G.reaper.GetTrackName = function() return true, "Automation Track" end
_G.reaper.GetMediaTrackInfo_Value = function(_, key)
  if key == "I_AUTOMODE" then return 1 end
  return 0
end
_G.reaper.TrackFX_GetCount = function() return 1 end
_G.reaper.TrackFX_GetRecCount = function() return 0 end
_G.reaper.TrackFX_GetFXName = function() return true, "VST3: Test FX" end
_G.reaper.TrackFX_GetFXGUID = function() return "{AUTO-FX}" end
_G.reaper.TrackFX_GetNumParams = function() return 1 end
_G.reaper.TrackFX_GetParamName = function() return true, "Cutoff" end
_G.reaper.TrackFX_GetParamNormalized = function() return 0.5 end
_G.reaper.TrackFX_GetParam = function() return 0.5, 0, 1 end
_G.reaper.TrackFX_GetFormattedParamValue = function() return true, "50 %" end
_G.reaper.TimeMap2_timeToQN = function(_, time) return time end
local create_flags = {}
_G.reaper.GetFXEnvelope = function(_, _, _, create)
  create_flags[#create_flags + 1] = create
  return nil
end
local absent = auto.read_command({ payload = {
  target_track_guid = "{AUTO-TRACK}", fx_guid = "{AUTO-FX}", param_index = 0,
} })
eq(create_flags[1], false, "automation read never creates an absent envelope")
eq(absent.envelope.exists, false, "absent envelope is reported, not refused")
eq(absent.point_count, 0, "absent envelope has zero points")
eq(absent.canonical_hash, "fnv1a32:811c9dc5", "absent envelope has empty hash")

_G.reaper.GetFXEnvelope = function(_, _, _, create)
  create_flags[#create_flags + 1] = create
  return "envelope-object"
end
_G.reaper.GetEnvelopeName = function() return true, "Cutoff" end
_G.reaper.GetEnvelopeInfo_Value = function(_, key)
  local values = { B_ACTIVE = 1, B_VISIBLE = 0, B_ARM = 0, I_TCPH = 48 }
  return values[key]
end
_G.reaper.CountEnvelopePointsEx = function(_, item_index)
  return item_index == -1 and 3 or 1
end
_G.reaper.GetEnvelopePointEx = function(_, item_index, point_index)
  if item_index == -1 then
    local points = {
      { 9, 0.1, 0, 0, false },
      { 10, 0.2, 0, 0, false },
      { 21, 0.5, 0, 0, false },
    }
    local point = points[point_index + 1]
    return true, point[1], point[2], point[3], point[4], point[5]
  end
  return true, 15, 0.7, 5, 0.25, true
end
_G.reaper.CountAutomationItems = function() return 1 end
_G.reaper.GetSetAutomationItemInfo = function(_, _, key)
  local values = {
    D_POOL_ID = 12, D_POSITION = 12, D_LENGTH = 6, D_STARTOFFS = 0,
    D_PLAYRATE = 1, D_LOOPSRC = 0, D_BASELINE = 0.5, D_AMPLITUDE = 1,
    D_UISEL = 1, D_MUTE = 0,
  }
  return values[key]
end
local present = auto.read_command({ payload = {
  target_track_guid = "{AUTO-TRACK}", fx_guid = "{AUTO-FX}", param_index = 0,
  start_time = 10, end_time = 20, include_neighbors = true,
} })
eq(create_flags[2], false, "automation read never recreates an existing envelope")
eq(present.envelope.exists, true, "existing envelope is reported")
eq(present.envelope.visible, false, "read preserves and reports hidden state")
eq(present.envelope.armed, false, "read preserves and reports unarmed state")
eq(present.automation_mode, "read", "track automation mode is named")
eq(present.point_count, 2, "base and automation-item points share one range read")
eq(present.points[1].time, 10, "handler keeps exact inclusive start")
eq(present.points[2].automation_item, 0, "handler identifies automation-item point")
eq(present.neighbor_before.time, 9, "handler reports prior neighbor")
eq(present.neighbor_after.time, 21, "handler reports following neighbor")
eq(present.automation_items[1].pool_id, 12, "automation item pool identity is reported")
eq(present.automation_items[1].muted, false, "automation item mute state is reported")

-- Musical automation phase 2: transactional writes. A mutable fake envelope
-- stands in for the real object; every claim is proved by rereading it, never
-- by trusting the write path's own bookkeeping.
local function make_fake_envelope(points)
  local env = {
    points = {},
    state = { B_ACTIVE = 1, B_VISIBLE = 0, B_ARM = 0, I_TCPH = 0 },
    items = {}, exists = true, created = false,
    fail_insert_at = nil, corrupt_value_at = nil,
  }
  for _, p in ipairs(points or {}) do
    env.points[#env.points + 1] = {
      time = p[1], value = p[2], shape = p[3] or 0,
      tension = p[4] or 0, selected = p[5] or false,
    }
  end
  return env
end

local write_track_mode = 1
local envelopes = {}            -- track guid -> fake envelope (or nil = absent)
local automation_write = auto.write_command
local automation_transaction = auto.transaction_command
local function bind_write_fakes()
  _G.reaper.GetTrack = function(_, index)
    if index == 0 then return "L-track" end
    if index == 1 then return "R-track" end
    return nil
  end
  _G.reaper.CountTracks = function() return 2 end
  _G.reaper.GetTrackGUID = function(track)
    if track == "L-track" then return "{L}" end
    if track == "R-track" then return "{R}" end
    return "{MASTER}"
  end
  _G.reaper.GetTrackName = function(track)
    if track == "L-track" then return true, "Guitar L" end
    if track == "R-track" then return true, "Guitar R" end
    return true, "Automation Track"
  end
  _G.reaper.TrackFX_GetFXGUID = function(track)
    if track == "L-track" then return "{FX-L}" end
    if track == "R-track" then return "{FX-R}" end
    return "{AUTO-FX}"
  end
  _G.reaper.GetFXEnvelope = function(track, _, _, create)
    local env = envelopes[reaper.GetTrackGUID(track)]
    if env and env.exists then return env end
    if create and env then
      env.exists, env.created = true, true
      -- REAPER seeds a new envelope with a time-0 point at the parameter's
      -- current value; modeling this is what caught the live verification
      -- mismatch on 2026-08-21.
      env.points[#env.points + 1] = { time = 0, value = 0.5, shape = 0,
                                      tension = 0, selected = false }
      return env
    end
    return nil
  end
  _G.reaper.CountEnvelopePointsEx = function(env, item)
    return item == -1 and #env.points or 0
  end
  _G.reaper.GetEnvelopePointEx = function(env, item, index)
    local p = env.points[index + 1]
    if not p then return false end
    local value = p.value
    if env.corrupt_value_at and math.abs(p.time - env.corrupt_value_at) < 1e-9 then
      value = value + 0.01
    end
    return true, p.time, value, p.shape, p.tension, p.selected
  end
  _G.reaper.InsertEnvelopePointEx = function(env, _, time, value, shape, tension, selected)
    if env.fail_insert_at and math.abs(time - env.fail_insert_at) < 1e-9 then
      return false
    end
    env.points[#env.points + 1] = {
      time = time, value = value, shape = shape,
      tension = tension, selected = selected,
    }
    return true
  end
  _G.reaper.DeleteEnvelopePointEx = function(env, _, index)
    table.remove(env.points, index + 1)
    return true
  end
  _G.reaper.Envelope_SortPoints = function(env)
    table.sort(env.points, function(a, b) return a.time < b.time end)
    return true
  end
  _G.reaper.GetEnvelopeInfo_Value = function(env, key) return env.state[key] end
  -- Deliberately NO SetEnvelopeInfo_Value: this REAPER build does not export
  -- it (verified against the installed API 2026-08-21), so the write path
  -- must not pretend to set envelope visibility or arm state.
  _G.reaper.CountAutomationItems = function(env) return #env.items end
  _G.reaper.GetSetAutomationItemInfo = function(env, index, key)
    local item = env.items[index + 1]
    return item and item[key] or 0
  end
  _G.reaper.GetMediaTrackInfo_Value = function(_, key)
    if key == "I_AUTOMODE" then return write_track_mode end
    return 0
  end
  _G.reaper.SetMediaTrackInfo_Value = function(_, key, value)
    if key == "I_AUTOMODE" then write_track_mode = math.floor(value + 0.5) end
    return true
  end
  _G.reaper.SetCursorContext = function() end
  _G.reaper.TrackList_AdjustWindows = function() end
  _G.reaper.UpdateArrange = function() end
  _G.reaper.TimeMap2_timeToBeats = function(_, time) return time, 0 end
end

local function envelope_times(env)
  local times = {}
  for _, p in ipairs(env.points) do times[#times + 1] = p.time end
  return times
end

local function write_payload(overrides)
  local payload = {
    target_track_guid = "{L}", fx_guid = "{FX-L}", param_index = 0,
    ranges = { { start_time = 10, end_time = 20 } },
    points = { { time = 12, value = 0.6 }, { time = 18, value = 0.7 } },
  }
  if overrides then
    for key, value in pairs(overrides) do payload[key] = value end
  end
  return payload
end

-- Replacement writes exactly the declared scope, inclusively, and leaves
-- neighbors untouched.
bind_write_fakes()
envelopes["{L}"] = make_fake_envelope({
  { 9, 0.1 }, { 10, 0.2 }, { 15, 0.3, 1 }, { 20, 0.4 }, { 21, 0.5 },
})
local replaced = automation_write({ payload = write_payload() })
eq(replaced.verification.requested, 2, "write reports requested point count")
eq(replaced.verification.replaced, 3, "in-range preimage points are replaced")
eq(replaced.verification.inserted, 2, "new points are inserted")
eq(replaced.verification.skipped, 0, "nothing identical to skip")
eq(replaced.verification.confirmed, 2, "reread confirms written points")
eq(replaced.verification.refused, 0, "nothing refused on success")
eq(replaced.inserted_count, 2, "legacy inserted_count agrees with verification")
eq(replaced.cleared_range.start_time, 10, "cleared range reports inclusive start")
eq(replaced.cleared_range.end_time, 20, "cleared range reports inclusive end")
eq(#envelopes["{L}"].points, 4, "neighbors survive the replacement")
eq(envelopes["{L}"].points[1].time, 9, "neighbor before range is untouched")
eq(envelopes["{L}"].points[1].value, 0.1, "neighbor before range keeps its value")
eq(envelopes["{L}"].points[4].time, 21, "neighbor after range is untouched")
eq(envelopes["{L}"].state.B_VISIBLE, 0, "write leaves envelope state untouched")
eq(replaced.envelope.visible, false, "reply reports envelope state as-is")
eq(replaced.automation_mode, "read", "reply reports track automation mode")
eq(replaced.final_hash ~= nil, true, "reply carries the live canonical hash")

-- Re-applying an identical point is idempotent: the existing point is kept,
-- counted as skipped, and never deleted and re-inserted.
envelopes["{L}"] = make_fake_envelope({
  { 9, 0.1 }, { 10, 0.2 }, { 15, 0.3, 1 }, { 20, 0.4 }, { 21, 0.5 },
})
local idempotent = automation_write({ payload = write_payload({
  points = { { time = 15, value = 0.3, shape = "square" }, { time = 16, value = 0.35 } },
}) })
eq(idempotent.verification.replaced, 2, "identical point is not counted as replaced")
eq(idempotent.verification.skipped, 1, "identical point is skipped, not rewritten")
eq(idempotent.verification.inserted, 1, "only the new point is inserted")
eq(#envelopes["{L}"].points, 4, "identical point survives as one point")

-- The 1e-7 boundary tolerance carries through the write path: nanosecond
-- drift from bar/marker conversion is inside the inclusive range.
envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 20 + 1.4e-9, 0.4 }, { 21, 0.5 } })
local drifted = automation_write({ payload = write_payload({
  points = { { time = 20, value = 0.9 } },
}) })
eq(drifted.verification.replaced, 1, "nanosecond-drifted end boundary is replaced")
eq(drifted.verification.confirmed, 1, "replacement at the boundary is confirmed")
eq(envelopes["{L}"].points[2].value, 0.9, "boundary point holds the new value")

-- Append mode (no ranges, no clear flag) inserts without deleting anything.
envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 10, 0.2 } })
local appended = automation_write({ payload = write_payload({
  ranges = {}, points = { { time = 30, value = 0.5 } },
}) })
eq(appended.verification.replaced, 0, "append mode replaces nothing")
eq(appended.cleared_range, nil, "append mode reports no cleared range")
eq(#envelopes["{L}"].points, 3, "append mode keeps preexisting points")

-- Legacy clear_existing_in_range infers the scope from the point extent.
envelopes["{L}"] = make_fake_envelope({ { 12, 0.2 }, { 18, 0.3 }, { 25, 0.4 } })
local legacy = automation_write({ payload = write_payload({
  ranges = {},
  clear_existing_in_range = true,
  points = { { time = 12, value = 0.6 }, { time = 18, value = 0.7 } },
}) })
eq(legacy.verification.replaced, 2, "legacy clear flag replaces the point extent")
eq(#envelopes["{L}"].points, 3, "legacy inference leaves later points alone")

-- Refusals prove the typed code and that nothing was mutated.
local function refused(payload, expected_code, mutation_message)
  envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 }, { 21, 0.5 } })
  local before = envelope_times(envelopes["{L}"])
  local ok, err = pcall(automation_write, { payload = payload })
  eq(ok, false, "invalid write refuses instead of partially applying")
  eq(ecf(err, "MISSING"), expected_code, mutation_message)
  eq(#envelopes["{L}"].points, #before, "refused write changes no points")
  eq(envelopes["{L}"].state.B_VISIBLE, 0, "refused write does not show the envelope")
  return err
end

refused(write_payload({ points = { { time = 25, value = 0.5 } } }),
  "POINT_OUTSIDE_RANGE", "point outside every declared range is refused")
refused(write_payload({ points = { { time = 12, value = 1.5 } } }),
  "BAD_POINT_VALUE", "out-of-range value is refused, not clamped")
refused(write_payload({ points = { { time = 12, value = 0.5 },
                                    { time = 12, value = 0.6 } } }),
  "DUPLICATE_POINT_TIME", "duplicate request times are refused")
refused(write_payload({ points = {} }), "NO_POINTS", "empty point list is refused")
refused(write_payload({ ranges = { { start_time = 20, end_time = 10 } } }),
  "BAD_AUTOMATION_RANGE", "reversed range is refused")

-- A write intersecting an automation item refuses before any mutation.
envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 } })
envelopes["{L}"].items = { { D_POSITION = 12, D_LENGTH = 4 } }
local item_hit = pcall(automation_write, { payload = write_payload() })
eq(item_hit, false, "automation-item intersection refuses")
envelopes["{L}"].items = { { D_POSITION = 100, D_LENGTH = 10 } }
local item_clear = automation_write({ payload = write_payload() })
eq(item_clear.verification.confirmed, 2,
   "a non-intersecting automation item does not block the write")

-- An injected insert failure restores the full preimage: points AND the
-- envelope state the write had started showing.
envelopes["{L}"] = make_fake_envelope({
  { 9, 0.1 }, { 10, 0.2 }, { 15, 0.3 }, { 20, 0.4 }, { 21, 0.5 },
})
envelopes["{L}"].fail_insert_at = 18
local rolled, rolled_err = pcall(automation_write, { payload = write_payload() })
eq(rolled, false, "insert failure refuses the write")
eq(ecf(rolled_err, "MISSING"), "AUTOMATION_ROLLED_BACK",
   "injected failure reports a rolled-back transaction")
eq(rolled_err:find("restored and reread 1", 1, true) ~= nil, true,
   "rollback reports what it restored and reread")
eq(#envelopes["{L}"].points, 5, "rollback restores every preimage point")
eq(envelopes["{L}"].points[3].time, 15, "restored points keep their positions")
eq(envelopes["{L}"].points[3].value, 0.3, "restored points keep their values")
eq(envelopes["{L}"].state.B_VISIBLE, 0, "rollback leaves envelope state untouched")
eq(envelopes["{L}"].state.B_ARM, 0, "rollback restores envelope arm state")
eq(write_track_mode, 1, "rollback leaves the track automation mode alone")

-- A reread that disagrees with the write is unconfirmed and rolls back,
-- even though every API call "succeeded".
envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 } })
envelopes["{L}"].corrupt_value_at = 12
local unconfirmed, unconfirmed_err = pcall(automation_write, {
  payload = write_payload({ points = { { time = 12, value = 0.6 } } }),
})
eq(unconfirmed, false, "write with corrupted readback refuses")
eq(unconfirmed_err:find("AUTOMATION_WRITE_UNCONFIRMED", 1, true) ~= nil, true,
   "corrupted readback is reported as unconfirmed, then rolled back")
eq(#envelopes["{L}"].points, 2, "unconfirmed write restores the preimage")

-- Rollback of an envelope the transaction created: ReaScript cannot delete
-- an FX envelope, so it is emptied and hidden, and the reply says so.
envelopes["{L}"] = make_fake_envelope({})
envelopes["{L}"].exists = false
envelopes["{L}"].fail_insert_at = 12
local created, created_err = pcall(automation_write, {
  payload = write_payload({ ranges = {}, points = { { time = 12, value = 0.6 } } }),
})
eq(created, false, "failed create-and-write refuses")
eq(created_err:find("emptied (ReaScript cannot delete", 1, true) ~= nil, true,
   "created-envelope rollback reports what it could not fully undo")
eq(#envelopes["{L}"].points, 0, "created envelope is emptied on rollback")
eq(envelopes["{L}"].state.B_VISIBLE, 0, "created envelope keeps its default state")

-- A created envelope keeps REAPER's time-0 seed point: it is state REAPER
-- added, the parameter holds its current value until the first written
-- point, and verification proves the seed survives alongside the write.
-- (Found live 2026-08-21: without this, every create-and-write refused as
-- unconfirmed.)
envelopes["{L}"] = make_fake_envelope({})
envelopes["{L}"].exists = false
local seeded = automation_write({
  payload = write_payload({ points = { { time = 12, value = 0.75 } } }),
})
eq(seeded.verification.confirmed, 1, "created-envelope write confirms its point")
eq(#envelopes["{L}"].points, 2, "seed point plus written point remain")
eq(envelopes["{L}"].points[1].time, 0, "REAPER seed point survives the write")
eq(envelopes["{L}"].points[2].value, 0.75, "written point follows the seed")

-- #46: the caller owns time zero on creation, even without a range.
do
  local old_qn = reaper.TimeMap2_timeToQN
  reaper.TimeMap2_timeToQN = function(_, t) return 2 * t end -- 120 BPM
  for _, mode in ipairs({ "append", "explicit", "inferred" }) do
    envelopes["{L}"] = make_fake_envelope({})
    envelopes["{L}"].exists = false
    local payload = write_payload({ points = {
      { time = 0, value = 0.35 }, { time = 4, value = 0.48 },
      { time = 8, value = 0.65 }, { time = 12, value = 0.42 },
      { time = 15.75, value = 0.70 },
    } })
    payload.ranges = mode == "explicit" and { { start_time = 0, end_time = 16 } } or nil
    payload.clear_existing_in_range = mode == "inferred"
    local result = automation_write({ payload = payload })
    eq(#envelopes["{L}"].points, 5, mode .. " leaves no extra seed")
    eq(result.verification.confirmed, 5, mode .. " confirms all five points")
    eq(result.final_hash, "fnv1a32:9f0c402e", mode .. " matches #46 reread")
  end
  reaper.TimeMap2_timeToQN = old_qn
  envelopes["{L}"] = make_fake_envelope({})
  envelopes["{L}"].exists = false
  local payload = write_payload({ points = { { time = 0, value = 0.5 } } })
  payload.ranges = nil
  local same = automation_write({ payload = payload })
  eq(same.verification.skipped, 1, "reuse an identical seed")
  eq(#envelopes["{L}"].points, 1, "no duplicate when seed matches")
  payload.points[1].value = 0.3
  automation_write({ payload = payload })
  eq(#envelopes["{L}"].points, 2, "append preserves existing user point at zero")
end

-- Multi-envelope transactions: one failing right-channel write restores the
-- left channel too — the Phase 2 exit gate, offline.
envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 } })
envelopes["{R}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 } })
envelopes["{R}"].fail_insert_at = 18
local function stereo_writes()
  return {
    target_track_guid = "{L}", fx_guid = "{FX-L}", param_index = 0,
    ranges = { { start_time = 10, end_time = 20 } },
    points = { { time = 12, value = 0.6 } },
  }, {
    target_track_guid = "{R}", fx_guid = "{FX-R}", param_index = 0,
    ranges = { { start_time = 10, end_time = 20 } },
    points = { { time = 18, value = 0.7 } },
  }
end
local left_write, right_write = stereo_writes()
local stereo_fail, stereo_err = pcall(automation_transaction, {
  payload = { writes = { left_write, right_write } },
})
eq(stereo_fail, false, "right-channel failure fails the transaction")
eq(ecf(stereo_err, "MISSING"), "AUTOMATION_ROLLED_BACK",
   "stereo failure reports the rollback")
eq(#envelopes["{L}"].points, 2, "left channel is restored to its preimage")
eq(envelopes["{L}"].points[2].value, 0.3, "left channel keeps its original values")
eq(#envelopes["{R}"].points, 2, "right channel is restored to its preimage")

-- Validation happens for every write before any mutation: a bad second
-- write must not even create the first write's envelope.
envelopes["{L}"] = make_fake_envelope({})
envelopes["{L}"].exists = false
envelopes["{R}"] = make_fake_envelope({})
local bad_left, bad_right = stereo_writes()
bad_right.points = { { time = 25, value = 0.5 } }
local prevalidated = pcall(automation_transaction, {
  payload = { writes = { bad_left, bad_right } },
})
eq(prevalidated, false, "one invalid write refuses the transaction")
eq(envelopes["{L}"].exists, false, "nothing is created before every write validates")

-- A successful transaction reports identity, counts, and one touched
-- envelope per write.
envelopes["{L}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 } })
envelopes["{R}"] = make_fake_envelope({ { 9, 0.1 }, { 15, 0.3 } })
local ok_left, ok_right = stereo_writes()
ok_right.points = { { time = 18, value = 0.7 }, { time = 19, value = 0.8 } }
local transaction = automation_transaction({
  id = "cli-2026-test",
  payload = { writes = { ok_left, ok_right }, transaction_id = "tx-01" },
})
eq(transaction.rolled_back, false, "successful transaction is not rolled back")
eq(transaction.transaction_id, "tx-01", "transaction id echoes the payload")
eq(#transaction.touched_envelopes, 2, "touched envelopes are enumerated")
eq(transaction.touched_envelopes[2].track_guid, "{R}", "touched envelope names its track")
eq(transaction.touched_envelopes[1].param_name, "Cutoff", "touched envelope names its parameter")
eq(transaction.writes[2].verification.confirmed, 2, "per-write counts are reported")
eq(transaction.writes[1].final_hash == transaction.writes[2].final_hash, false,
   "per-write final hashes are computed independently")

-- Two writes aiming at one envelope are a payload bug, not a merge.
local dup_a, dup_b = stereo_writes()
dup_b.target_track_guid = "{L}"
dup_b.fx_guid = "{FX-L}"
envelopes["{L}"] = make_fake_envelope({})
local _, dup_err = pcall(automation_transaction, {
  payload = { writes = { dup_a, dup_b } },
})
eq(ecf(dup_err, "MISSING"), "BAD_PAYLOAD", "duplicate envelope targets are refused")

eq(pcall(automation_transaction, { payload = { writes = {} } }), false,
   "empty transaction refuses")

-- get_items offline probe (2026-09-01). REAPER exposes NO ReaScript call for
-- media-item offline state -- the only *_GetOffline functions are TrackFX and
-- TakeFX, which are about plugins. So get_items reports candidate indirect
-- signals raw and never fabricates a boolean. These checks pin that contract:
-- the probe fields are present and passed through untouched, and take-FX
-- offline (which IS authoritative) is reported per FX.
--
-- This is also the first handler-level lua coverage in this file. Everything
-- above tests pure helpers; `handlers` was added to the selftest seam because
-- get_items had none, which is how the probe shipped untested the first time.
-- Wrapped in a function, not a do-block: this file is at Lua's 200-local
-- limit for the main chunk (the same wall reaper_agent_bridge.lua hit), and
-- do-block locals still count against it. A function gets its own budget.
;(function()
  local fake_item, fake_take, fake_src = "item-0", "take-0", "src-0"
  _G.reaper.GetMasterTrack = function() return "master-object" end
  _G.reaper.CountTracks = function() return 1 end
  _G.reaper.GetTrack = function(_, i) return i == 0 and "track-object" or nil end
  _G.reaper.GetTrackName = function() return true, "L" end
  _G.reaper.CountTrackMediaItems = function() return 1 end
  _G.reaper.GetTrackMediaItem = function() return fake_item end
  _G.reaper.GetActiveTake = function() return fake_take end
  _G.reaper.IsMediaItemSelected = function() return false end
  _G.reaper.GetMediaItemInfo_Value = function(_, key)
    if key == "D_POSITION" then return 4.0 end
    if key == "D_LENGTH" then return 2.5 end
    if key == "B_MUTE" then return 0 end
    if key == "D_VOL" then return 1.0 end
    return 0
  end
  _G.reaper.GetSetMediaItemTakeInfo_String = function() return true, "guitar L" end
  _G.reaper.GetMediaItemTake_Source = function() return fake_src end
  _G.reaper.GetMediaSourceType = function() return "WAVE" end
  _G.reaper.GetMediaSourceFileName = function() return "" end
  _G.reaper.GetMediaSourceLength = function() return 2.5, false end
  _G.reaper.GetMediaSourceNumChannels = function() return 2 end
  _G.reaper.GetMediaSourceSampleRate = function() return 48000 end
  _G.reaper.GetItemStateChunk = function()
    return true, "<ITEM\nPOSITION 4\n<SOURCE WAVE\nFILE \"guitar-L.wav\"\n>\n>"
  end
  _G.reaper.TakeFX_GetCount = function() return 2 end
  _G.reaper.TakeFX_GetFXName = function(_, i)
    return true, i == 0 and "VST3: thall amp" or "VST3: mixIR3"
  end
  _G.reaper.TakeFX_GetOffline = function(_, i) return i == 1 end
  _G.reaper.TakeFX_GetEnabled = function(_, i) return i == 0 end

  local got = B.handlers.get_items({ payload = { target_track_name = "L" } })
  eq(got.item_count, 1, "get_items counts the track's items")
  eq(got.track.name, "L", "get_items reports the resolved track name")
  local it = got.items[1]
  eq(it.take_name, "guitar L", "get_items reports the take name")
  eq(it.source_channels, 2, "offline probe reports source channel count")
  eq(it.source_sample_rate, 48000, "offline probe reports source sample rate")
  eq(it.source_chunk_line, "SOURCE WAVE",
     "offline probe extracts only the SOURCE header line, not the whole chunk")
  eq(#it.take_fx, 2, "get_items reports every take FX")
  eq(it.take_fx[1].name, "VST3: thall amp", "take FX carries its plugin name")
  eq(it.take_fx[1].offline, false, "an online take FX reports offline=false")
  eq(it.take_fx[2].offline, true, "an offline take FX reports offline=true")
  eq(it.take_fx[1].bypassed, false, "an enabled take FX reports bypassed=false")
  eq(it.take_fx[2].bypassed, true, "a disabled take FX reports bypassed=true")
  -- source_state is INFERRED (REAPER exposes no item-offline API), so every
  -- branch is pinned. The live signal these encode, measured on drones.rpp:
  -- an unloaded source reports length 0 and rate 0 while its file still opens.
  eq(it.source_state, "loaded", "a source with a real rate reports loaded")
  eq(it.source_state_inferred, true, "source_state is flagged as inferred, not read")

  -- 0 rate + 0 length + a readable file is REAPER declining to load media
  -- that is right there. That is offline, and it is the case David hit.
  _G.reaper.GetMediaSourceSampleRate = function() return 0 end
  _G.reaper.GetMediaSourceLength = function() return 0.0, false end
  -- source_readable is a REAL io.open, so the readable case needs a real file.
  -- That is the point: it tests the access REAPER's own process has.
  local present = join(sandbox, "present-source.wav")
  local pf = assert(io.open(present, "wb")); pf:write("RIFF"); pf:close()
  _G.reaper.GetMediaSourceFileName = function() return present end
  local off = B.handlers.get_items({ payload = { target_track_name = "L" } })
  eq(off.items[1].source_state, "offline",
     "0 rate + 0 length + a readable file infers offline")

  -- Same 0/0 numbers, but the file does NOT open: that is missing media, a
  -- different problem with a different fix. Collapsing the two would send
  -- someone hunting a preference when their drive is unmounted.
  _G.reaper.GetMediaSourceFileName = function() return "C:/gone/missing.wav" end
  local gone = B.handlers.get_items({ payload = { target_track_name = "L" } })
  eq(gone.items[1].source_readable, false, "a missing file is not readable")
  eq(gone.items[1].source_state, "unresolved",
     "0 rate + 0 length + an unreadable file is unresolved, NOT offline")

  -- MIDI has no sample rate by nature and must never be called offline.
  _G.reaper.GetMediaSourceType = function() return "MIDI" end
  reaper.GetSetMediaItemInfo_String = function(_, key, _, write)
    eq(key, "GUID", "read item identity")
    eq(write, false, "read-only item GUID")
    return true, "item-guid"
  end
  reaper.GetTrackGUID = function() return "track-guid" end
  reaper.TakeIsMIDI = function() return true end
  reaper.MIDI_CountEvts = function() return true, 1 end
  reaper.MIDI_GetNote = function() return true, false, false, 12.25, 25.75, 0, 48, 92 end
  reaper.MIDI_GetProjTimeFromPPQPos = function(_, tick) return 4 + tick*tick/1000 end
  reaper.MIDI_GetProjQNFromPPQPos = function(_, tick) return 8 + tick/960 end
  reaper.MIDI_GetPPQPosFromProjQN = function(_, beat) return (beat-8)*960 end
  reaper.GetMediaItemTakeInfo_Value = function() return 0.125 end
  reaper.TimeMap2_timeToBeats = function(_, t) return 0, t > 4.15 and 3 or 2 end
  local notes = B.handlers.get_midi_notes({payload={target_track_name="L",item_index=0,
    include_note_names=false,project_time=true}})
  eq(notes.notes[1].start_seconds, 4+12.25^2/1000, "fractional project time")
  eq(notes.notes[1].end_seconds, 4+25.75^2/1000, "nonlinear end time")
  eq(notes.notes[1].start_qn, 8+12.25/960, "project QN")
  eq(notes.notes[1].bar, 4, "bar precedes tick rounding")
  eq(notes.notes[1].ppq, 12, "preserve wire ticks")
  eq(notes.item.take_offset, 0.125, "source offset")
  eq(notes.item.guid, "item-guid", "MIDI item identity")
  eq(B.handlers.get_items({payload={target_track_name="L",include_guids=true}}).items[1].guid,
    "item-guid", "item identity")
  local saved_info, saved_length = reaper.GetMediaItemInfo_Value, reaper.GetMediaSourceLength
  reaper.GetMediaItemInfo_Value = function(it,k)
    if k=="B_LOOPSRC" then return 1 end
    return saved_info(it,k)
  end
  reaper.MIDI_GetPPQPosFromProjTime = function(_, t) return (t-4)*960 end
  reaper.GetMediaSourceLength = function() return 2.5,true end
  local query = {payload={target_track_name="L",project_time=true,include_note_names=false}}
  eq(B.handlers.get_midi_notes(query).item.single_pass,true,"loop flag without repeated material")
  reaper.GetMediaSourceLength = function() return 1,true end
  eq(B.handlers.get_midi_notes(query).item.single_pass,false,"loop extends beyond source")
  query.payload.project_time=false
  eq(B.handlers.get_midi_notes(query).notes[1].start_seconds,nil,"normal read unchanged")
  reaper.GetMediaItemInfo_Value, reaper.GetMediaSourceLength = saved_info, saved_length
  local midi = B.handlers.get_items({ payload = { target_track_name = "L" } })
  eq(midi.items[1].source_state, "midi",
     "an in-project MIDI source is excluded, not mislabelled offline")
  _G.reaper.GetMediaSourceType = function() return "WAVE" end
  _G.reaper.GetMediaSourceSampleRate = function() return 48000 end
  _G.reaper.GetMediaSourceLength = function() return 2.5, false end
  _G.reaper.GetMediaSourceFileName = function() return "" end

  -- A source-less take (empty/MIDI item) must not crash the probe.
  _G.reaper.GetMediaItemTake_Source = function() return nil end
  local no_src = B.handlers.get_items({ payload = { target_track_name = "L" } })
  eq(no_src.items[1].source_channels, nil, "a take with no source reports no channels")
  eq(#no_src.items[1].take_fx, 2, "take FX are still reported without a source")

  -- A take-less item (empty item) must not crash either.
  _G.reaper.GetActiveTake = function() return nil end
  local no_take = B.handlers.get_items({ payload = { target_track_name = "L" } })
  eq(no_take.items[1].take_fx, nil, "an item with no take reports no take FX")
  eq(no_take.items[1].position, 4.0, "an item with no take still reports its position")
end)()

;(function()
-- set_all_media_online (2026-09-01). 40101 is "Item: Set all media online",
-- taken from REAPER's published action list, not guessed -- a wrong ID here
-- fires some other action on David's project.
local h = B.handlers.set_all_media_online
local fired = nil
_G.reaper.Main_OnCommand = function(id) fired = id end
_G.reaper.CountTracks = function() return 1 end
_G.reaper.GetTrack = function(_, i) return i == 0 and "track-object" or nil end
_G.reaper.CountTrackMediaItems = function() return 2 end
_G.reaper.GetTrackMediaItem = function(_, i) return "item-" .. i end
_G.reaper.GetActiveTake = function(item) return "take-" .. item end
_G.reaper.GetMediaItemTake_Source = function() return "src" end
_G.reaper.GetMediaSourceType = function() return "WAVE" end
_G.reaper.GetMediaSourceSampleRate = function() return 48000 end

local res = h({})
eq(fired, 40101, "set_all_media_online fires action 40101, not a guessed ID")
eq(res.audio_sources, 2, "it counts the audio sources it checked")
eq(res.online, 2, "it counts how many came back online")
eq(res.still_offline, 0, "nothing left offline is reported as zero")

-- The result is a RE-READ, not a claim. An action that silently does nothing
-- must show up as still_offline, because that is the failure mode this whole
-- area already produced once.
_G.reaper.GetMediaSourceSampleRate = function() return 0 end
local bad = h({})
eq(bad.still_offline, 2, "an action that changes nothing reports still_offline")
eq(bad.online, 0, "and reports zero online rather than claiming success")

-- MIDI has no sample rate by nature and must not be counted as still offline.
_G.reaper.GetMediaSourceType = function() return "MIDI" end
local midi = h({})
eq(midi.audio_sources, 0, "MIDI sources are excluded from the count entirely")
eq(midi.still_offline, 0, "MIDI never reads as stranded offline")

fired = nil
local dry = h({ dry_run = true })
eq(dry.dry_run, true, "dry_run is reported")
eq(fired, nil, "dry_run fires no action")
_G.reaper.GetMediaSourceType = function() return "WAVE" end
_G.reaper.GetMediaSourceSampleRate = function() return 48000 end
end)()

;(function()
-- set_media_offline_when_inactive (2026-09-01). The risk gate and the
-- read-back are the safety story: this writes a persistent REAPER preference,
-- not project state, so a silent no-op must never look like success.
local h = B.handlers.set_media_offline_when_inactive
local function err(payload, dry)
  local ok, e = pcall(h, { payload = payload, dry_run = dry })
  eq(ok, false, "expected a refusal")
  return tostring(e)
end

B.config.allow_risk_level_3 = true
ok(err({}):find("BAD_PAYLOAD", 1, true) ~= nil,
   "a missing `enabled` is refused rather than assumed")
ok(err({ enabled = "false" }):find("BAD_PAYLOAD", 1, true) ~= nil,
   "the string \"false\" is refused, not treated as a boolean")

B.config.allow_risk_level_3 = false
ok(err({ enabled = false }):find("PREFERENCE_BLOCKED", 1, true) ~= nil,
   "writing a REAPER preference is gated at risk level 3")

-- The gate is checked BEFORE dry_run on purpose: a dry run of a blocked
-- operation must report that it is blocked, not preview a write that cannot
-- happen.
ok(err({ enabled = false }, true):find("PREFERENCE_BLOCKED", 1, true) ~= nil,
   "dry_run does not bypass the gate")

-- The 2026-09-02 split: a preference write must NOT come along for free with
-- audio writes. This is the whole point of splitting the gate.
B.config.allow_audio_writes = true
ok(err({ enabled = false }):find("PREFERENCE_BLOCKED", 1, true) ~= nil,
   "allowing audio writes does not allow preference writes")
B.config.allow_audio_writes = nil

B.config.allow_risk_level_3 = true
local saved_set = _G.reaper.SNM_SetIntConfigVar
_G.reaper.SNM_SetIntConfigVar = nil
ok(err({ enabled = false }):find("SWS_REQUIRED", 1, true) ~= nil,
   "no SWS is a typed refusal, not a crash")

-- offlineinact is treated as a whole value, not a bitfield: REAPER's encoding
-- is not documented in the ReaScript surface, and an earlier cut that assumed
-- bit 0 was the enable made the writer disagree with the reader. Off is 0.
local written = nil
local cfg = "3"
_G.reaper.SNM_SetIntConfigVar = function(_, v) written = v; cfg = tostring(v) end
_G.reaper.get_config_var_string = function() return true, cfg end
local res = h({ payload = { enabled = false } })
eq(written, 0, "turning it off writes 0, with no guess about a bit layout")
eq(res.before, true, "the result reports the value it found")
eq(res.after, false, "the result reports the value it read back")
eq(res.raw_before, 3, "raw_before is returned so the prior value can be restored")
-- Restoring by raw is what makes an off/on round trip lossless.
local res2 = h({ payload = { enabled = true, raw = 3 } })
eq(written, 3, "enabling with an explicit raw restores that exact value")
eq(res2.after, true, "re-enabling reads back as on")
local res3 = h({ payload = { enabled = false } })
eq(res3.after, false, "off again")
local res4 = h({ payload = { enabled = true } })
eq(written, 1, "enabling from 0 with no raw falls back to 1")
eq(res4.after, true, "the fallback still reads back as on")

-- dry_run previews without writing.
written = nil
local dry = h({ payload = { enabled = false }, dry_run = true })
eq(dry.dry_run, true, "dry_run is reported")
eq(dry.would_set, false, "dry_run reports what it would set")
eq(written, nil, "dry_run writes nothing")

-- A setter that silently no-ops must be caught by the read-back, not returned
-- as success. This is the failure the read-back exists for.
_G.reaper.SNM_SetIntConfigVar = function() end
ok(err({ enabled = false }):find("PREFERENCE_NOT_APPLIED", 1, true) ~= nil,
   "a silent no-op setter is caught by reading the value back")
_G.reaper.SNM_SetIntConfigVar = saved_set
end)()

-- set_fx_param_automation_state: the ACT/VIS/ARM flags on an FX parameter
-- envelope. Both REAPER APIs that would be the obvious way to do this are
-- unusable on this build (no SetEnvelopeInfo_Value; GetEnvelopeInfo_Value
-- reads B_ACTIVE back as 0 for FX param envelopes no matter the real state),
-- so the command goes through the state chunk and these tests pin that.
;(function()
local set_state = auto.set_state_command

-- Chunk parsing is the load-bearing half: a flag read wrong means an envelope
-- reported active when it plays nothing.
local flags = auto.chunk_flags(
  "<PARMENV 8:675084177 0.000000 1.000000 0.500000\nACT 1 -1\nVIS 0 1 1\nARM 0\nPT 0 1 0\n>")
eq(flags.ACT, true, "ACT 1 parses as active")
eq(flags.VIS, false, "VIS 0 parses as hidden")
eq(flags.ARM, false, "ARM 0 parses as unarmed")

-- A flag name inside another token must not be mistaken for the flag line.
local decoy = auto.chunk_flags("<PARMENV 1\nDEFSHAPE 0 -1 -1\nPT 0 1 0\n>")
eq(decoy.ACT, false, "an absent ACT line reads as inactive, not nil")

local chunk, chunk_writes, chunk_rejected = nil, 0, false
local fake_env = { exists = true }
local function bind_chunk_fakes()
  _G.reaper.GetTrack = function(_, index) return index == 0 and "env-track" or nil end
  _G.reaper.CountTracks = function() return 1 end
  _G.reaper.GetTrackGUID = function() return "{ENV}" end
  _G.reaper.GetTrackName = function() return true, "Guitar L" end
  _G.reaper.TrackFX_GetFXGUID = function() return "{ENV-FX}" end
  _G.reaper.TrackFX_GetCount = function() return 1 end
  _G.reaper.TrackFX_GetFXName = function() return true, "VST3: Archetype Misha Mansoor X" end
  _G.reaper.TrackFX_GetNumParams = function() return 20 end
  _G.reaper.TrackFX_GetParamName = function() return true, "Laser Mix" end
  _G.reaper.GetFXEnvelope = function(_, _, _, create)
    ok(create == false, "set_state must never create an envelope by observing it")
    return fake_env
  end
  _G.reaper.GetEnvelopeStateChunk = function() return true, chunk end
  _G.reaper.SetEnvelopeStateChunk = function(_, text)
    if chunk_rejected then return false end
    chunk_writes = chunk_writes + 1
    chunk = text
    return true
  end
end
bind_chunk_fakes()

local function payload(extra)
  local p = { target_track_name = "Guitar L", fx_name_contains = "Misha", param_index = 8 }
  for k, v in pairs(extra or {}) do p[k] = v end
  return { payload = p }
end

-- Turning an inactive lane on, preserving every trailing field REAPER wrote.
chunk = "<PARMENV 8 0 1 0.5\nACT 0 -1\nVIS 0 1 1\nARM 0\nPT 0 1 0\n>"
local res = set_state(payload({ active = true, visible = true }))
eq(res.before.active, false, "before reports the chunk's real state, not B_ACTIVE")
eq(res.after.active, true, "after reports the lane switched on")
eq(res.after.visible, true, "after reports the lane made visible")
ok(chunk:find("\nACT 1 -1\n", 1, true) ~= nil, "ACT keeps its trailing shape field")
ok(chunk:find("\nVIS 1 1 1\n", 1, true) ~= nil, "VIS keeps its trailing lane fields")
ok(chunk:find("\nARM 0\n", 1, true) ~= nil, "ARM is untouched when not requested")
ok(chunk:find("PT 0 1 0", 1, true) ~= nil, "the envelope's points survive the rewrite")

-- Omitted flags hold their current value rather than defaulting to off.
chunk = "<PARMENV 8\nACT 1 -1\nVIS 1 1 1\nARM 1\n>"
local held = set_state(payload({ visible = false }))
eq(held.after.active, true, "an omitted flag holds its current value")
eq(held.after.armed, true, "an omitted arm flag holds too")
eq(held.after.visible, false, "the requested flag still moves")

-- report_only is the only way to read the true flags without writing.
chunk = "<PARMENV 8\nACT 1 -1\nVIS 0 1 1\nARM 0\n>"
local before_writes = chunk_writes
local report = set_state(payload({ report_only = true, active = false }))
eq(report.report_only, true, "report_only is flagged in the response")
eq(report.state.active, true, "report_only returns the real state")
eq(chunk_writes, before_writes, "report_only writes nothing")

-- A missing flag line is added rather than silently skipped.
chunk = "<PARMENV 8\nPT 0 1 0\n>"
local added = set_state(payload({ armed = true }))
eq(added.after.armed, true, "a missing ARM line is created")
eq(added.lines_rewritten.ARM, 0, "the response reports ARM was added, not rewritten")

-- A rejected chunk write must raise, never report success.
chunk = "<PARMENV 8\nACT 0 -1\n>"
chunk_rejected = true
local caught = select(2, pcall(set_state, payload({ active = true })))
ok(tostring(caught):find("ENVELOPE_CHUNK_REJECTED", 1, true) ~= nil,
   "a refused chunk write raises instead of reporting success")
chunk_rejected = false

-- An envelope that does not exist is a clear error, not an accidental create.
_G.reaper.GetFXEnvelope = function() return nil end
local missing = select(2, pcall(set_state, payload({ active = true })))
ok(tostring(missing):find("NO_ENVELOPE", 1, true) ~= nil,
   "a parameter with no envelope reports NO_ENVELOPE")
end)()

-- Dense batches: prevalidation, partial results, continued errors, balanced undo.
;(function()
  local begins, ends, calls = 0, 0, 0
  reaper.Undo_BeginBlock = function() begins = begins + 1 end
  reaper.Undo_EndBlock = function() ends = ends + 1 end
  B.handlers.test_move = function() calls = calls + 1; return { value = calls } end
  B.handlers.test_fail = function() error("TEST_FAILURE: deliberate") end
  local commands = {{type="test_move"}, {type="test_fail"}, {type="test_move"}}
  local r = B.handlers.batch({payload={commands=commands, return_partial_results=true}})
  eq(r.all_ok, false, "partial batch reports failure")
  eq(r.completed, 2, "stopped batch preserves attempted results")
  eq(r.results[1].data.value, 1, "partial batch retains successful write")
  eq(r.results[2].ok, false, "partial batch retains failing operation")
  eq(calls, 1, "stop prevents following write")
  eq(begins, ends, "stopped batch closes undo")
  r = B.handlers.batch({payload={commands=commands, stop_on_error=false}})
  eq(r.completed, 3, "continue attempts following operations")
  eq(r.all_ok, false, "continue never claims all operations passed")
  eq(begins, ends, "continued batch closes undo")
  local success, err = pcall(B.handlers.batch, {payload={commands=commands}})
  eq(success, false, "legacy stop still raises")
  ok(tostring(err):find("TEST_FAILURE",1,true), "legacy error retains code")
  eq(begins, ends, "legacy failure closes undo")
  local before = calls
  success = pcall(B.handlers.batch, {payload={commands={{type="test_move"}, false}}})
  eq(success, false, "malformed batch rejected before any writes")
  eq(calls, before, "malformed batch makes no partial edit")
  success = pcall(B.handlers.batch, {payload={commands={{type="batch"}}}})
  eq(success, false, "nested undo batches rejected")
  B.handlers.test_move, B.handlers.test_fail = nil, nil
end)()

-- Model a stale native directory cache: newly queued work must be visible.
;(function()
  local refreshed = false
  local original = reaper.EnumerateFiles
  reaper.EnumerateFiles = function(_, index)
    if index == -1 then refreshed = true; return nil end
    if refreshed and index == 0 then return "new.json" end
    if refreshed and index == 1 then return "unfinished.json.tmp" end
    return nil
  end
  local files = B.list_json_files("inbox")
  eq(refreshed, true, "queue scan invalidates REAPER directory cache")
  eq(#files, 1, "queue scan ignores incomplete atomic writes")
  eq(files[1], "new.json", "queue scan sees newly published command")
  reaper.EnumerateFiles = original
end)()

rmrf(sandbox)
do
  local input = '<TRACK\nNAME Bass\n<ITEM\n<SOURCE WAVE\nFILE song.wav\n>\n>\n<FXCHAIN\n<VST plugin\nopaque\n>\n>\n>\n'
  local stripped = B.recipe_chunk(input)
  ok(not stripped:find('ITEM',1,true), 'recipe removes nested media')
  ok(stripped:find('opaque',1,true), 'recipe retains plugin state')
  eq(B.recipe_chunk(stripped),stripped,'recipe chunk is canonical')
  eq(pcall(B.recipe_chunk,'<TRACK\n'),false,'recipe rejects incomplete chunk')
  eq(pcall(B.recipe_chunk,'<TRACK\n>\n<TRACK\n>\n'),false,'recipe rejects multiple roots')
  local r = {format='reaper-mix-recipe-v1',tracks={{chunk='<TRACK\n>\n',is_master=true}},bpm=148,numerator=4,denominator=4,tempo_markers={}}
  local play = reaper.GetPlayState
  reaper.GetPlayState=function() return 0 end
  local preview=B.handlers.rebuild_mix_recipe({payload={recipe=r,dry_run=true}})
  eq(preview.new_tab,true,'rebuild preview targets separate tab')
  r.tempo_markers={{time='bad'}}
  eq(pcall(B.handlers.rebuild_mix_recipe,{payload={recipe=r,dry_run=true}}),false,'bad tempo fails before new tab')
  eq(pcall(B.handlers.batch,{payload={commands={{type='rebuild_mix_recipe',payload={}}}}}),false,'rebuild forbidden in batch')
  reaper.GetPlayState=play
end

do
  local saved = reaper
  local state = {source={},target={},ended=false}
  state.active=state.source
  reaper = setmetatable({
    GetPlayState=function() return 0 end,
    EnumProjects=function() return state.active end,
    Main_OnCommand=function(id) eq(id,41929,'rebuild ignores default template'); state.active=state.target end,
    Undo_BeginBlock2=function(proj) eq(proj,state.target,'undo belongs to rebuilt tab') end,
    Undo_EndBlock2=function(proj) eq(proj,state.target,'failed undo closes on target'); state.ended=true end,
    CountTracks=function() return 0 end,
    GetMasterTrack=function() return {} end,
    SetTrackStateChunk=function() return false end,
    SelectProjectInstance=function(proj) state.active=proj end,
  },{__index=saved})
  local r={format='reaper-mix-recipe-v1',tracks={{chunk='<TRACK\n>\n',is_master=true}},bpm=148,numerator=4,denominator=4,tempo_markers={}}
  local success,err=pcall(B.handlers.rebuild_mix_recipe,{payload={recipe=r}})
  eq(success,false,'failed state write is reported')
  eq(state.active,state.source,'failed rebuild restores original tab')
  eq(state.ended,true,'failed rebuild closes undo')
  ok(tostring(err):find('partial new tab retained',1,true),'failure identifies partial tab')
  reaper=saved
end

;(function()
  local function payload(event)
    return {start_seconds=0,length_seconds=2,events={event}}
  end
  ok(B.performance.validate_events(payload({type='note',time=0,duration=1,pitch=60,velocity=90})), 'valid note')
  for _,event in ipairs({
    {type='note',time=0,duration=3,pitch=60,velocity=90},
    {type='note',time=0,duration=1,pitch=60,velocity=0},
    {type='cc',time=0,controller=128,value=1},
    {type='pitch_bend',time=0,value=16384},
    {type='program_change',time=0,value=2,channel=16},
    {type='cc',time=0/0,controller=11,value=40},
    {type='unknown',time=0},
  }) do
    eq(pcall(B.performance.validate_events,payload(event)),false,'invalid event rejected before creation')
  end
  ok(B.performance.validate_events(payload({type='pitch_bend',time=2,value=8192})), 'center bend accepted')
  local note={type='note',time=4,duration=4,pitch=40,velocity=100}
  ok(B.performance.validate_events({time_unit='beats',start_bar=9,length_beats=8,events={note}}), 'beats from a bar')
  ok(B.performance.validate_events({time_unit='beats',start_beats=32,length_beats=8,events={note}}), 'beats from a quarter-note position')
  for _,bad in ipairs({
    {time_unit='beats',start_bar=9,length_beats=6,events={note}},
    {time_unit='beats',length_beats=8,events={note}},
    {time_unit='beats',start_bar=9,start_beats=32,length_beats=8,events={note}},
    {time_unit='beats',start_bar=0,length_beats=8,events={note}},
    {time_unit='beats',start_bar=9.5,length_beats=8,events={note}},
    {time_unit='beats',start_bar=9,start_seconds=0,length_beats=8,events={note}},
    {start_seconds=0,length_seconds=8,start_bar=9,events={note}},
    {time_unit='ticks',start_seconds=0,length_seconds=8,events={note}},
  }) do
    eq(pcall(B.performance.validate_events,bad),false,'mixed or out-of-range beat timing rejected')
  end
end)()
;(function()
  local old={}
  for k,v in pairs(reaper) do old[k]=v end
  local st={notes={},ccs={}}
  -- 120 bpm 4/4: a bar is 4 QN, a QN is 0.5 s; 960 PPQ from item start.
  reaper.GetTrack=function() return 'trk' end
  reaper.CountTracks=function() return 1 end
  reaper.GetTrackName=function() return true,'Lead' end
  reaper.GetTrackGUID=function() return '{lead}' end
  reaper.GetMediaTrackInfo_Value=function() return 1 end
  reaper.TimeMap2_beatsToTime=function(_,beats,measures) return (measures*4+beats)*0.5 end
  reaper.TimeMap2_timeToQN=function(_,t) return t/0.5 end
  reaper.TimeMap2_timeToBeats=function(_,t) return (t/0.5)%4, math.floor(t/0.5/4) end
  reaper.CreateNewMIDIItemInProj=function(_,a,b,qn) st.created={a,b,qn}; return 'item' end
  reaper.GetActiveTake=function() return 'take' end
  reaper.MIDI_GetPPQPosFromProjQN=function(_,qn) return (qn-st.created[1])*960 end
  reaper.MIDI_InsertNote=function(_,_,_,s,e,ch,pitch,vel) st.notes[#st.notes+1]={s,e,pitch,vel}; return true end
  reaper.MIDI_InsertCC=function(_,_,_,ppq,status,ch,a,b) st.ccs[#st.ccs+1]={ppq,status,a,b}; return true end
  reaper.MIDI_Sort=function() end
  reaper.MIDI_CountEvts=function() return true,#st.notes,#st.ccs end
  reaper.GetMediaItemInfo_Value=function(_,k) if k=='D_POSITION' then return st.created[1]*0.5 end return (st.created[2]-st.created[1])*0.5 end
  reaper.DeleteTrackMediaItem=function() st.deleted=true end
  reaper.UpdateArrange=function() end
  local r=B.performance.insert_midi_events({payload={target_track_guid='{lead}',time_unit='beats',start_bar=9,length_beats=8,
    events={{type='cc',time=0,controller=1,value=64},{type='note',time=1.5,duration=0.5,pitch=40,velocity=101}}}})
  eq(st.created[1],32,'bar 9 starts at QN 32')
  eq(st.created[2],40,'item spans 8 QN')
  eq(st.created[3],true,'item created in QN units')
  eq(st.notes[1][1],1440,'note starts 1.5 QN into the item')
  eq(st.notes[1][2],1920,'note ends 2 QN into the item')
  eq(st.ccs[1][1],0,'CC at item start')
  eq(r.time_unit,'beats','reply names the unit')
  eq(r.start_bar,9,'reply reads back the start bar')
  eq(r.start_seconds,16,'reply reads back the real item position')
  eq(st.deleted,nil,'a good insert keeps its item')
  for k in pairs(reaper) do reaper[k]=old[k] end
end)()
;(function()
  local old={}
  for k,v in pairs(reaper) do old[k]=v end
  local state={restored=false,values={}}
  reaper.GetMasterTrack=function() return 'track' end
  reaper.TrackFX_GetCount=function() return 1 end
  reaper.TrackFX_GetFXName=function() return true,'test' end
  reaper.TrackFX_GetNumParams=function() return 1 end
  reaper.GetTrackStateChunk=function() return true,'original' end
  reaper.SetTrackStateChunk=function(_,chunk) state.restored=chunk=='original'; return true end
  reaper.TrackFX_SetNamedConfigParm=function(_,_,key,value) state.values[key]=value; return true end
  reaper.TrackFX_GetNamedConfigParm=function(_,_,key) return true,state.values[key] end
  local p={target_track_name='master',fx_index=0,fx_scope='track',param_index=0,controller=11}
  ok(B.performance.link_fx_midi_cc({payload=p}).verified,'CC link readback passes')
  reaper.TrackFX_SetNamedConfigParm=function() return false end
  eq(pcall(B.performance.link_fx_midi_cc,{payload=p}),false,'failed MIDI link reports failure')
  eq(state.restored,true,'failed MIDI link restores original chunk')
  reaper.TrackFX_SetPreset=function() return true end
  reaper.TrackFX_GetPreset=function() return true,'Host sound' end
  reaper.TrackFX_GetPresetIndex=function() return 0,1 end
  p.name='Host sound'
  eq(B.performance.set_fx_preset({payload=p}).name,'Host sound','host preset readback verified')
  p.name='Different sound'
  eq(pcall(B.performance.set_fx_preset,{payload=p}),false,'preset mismatch reports failure')
  for k in pairs(reaper) do reaper[k]=nil end
  for k,v in pairs(old) do reaper[k]=v end
end)()
dofile(join(here,"test_transcription.lua"))(B,ok,eq)
;(function()
  local old={}
  for k,v in pairs(reaper) do old[k]=v end
  local st={projects={'songA'},active=1,play=0}
  reaper.GetPlayState=function() return st.play end
  reaper.EnumProjects=function(i) if i==-1 then return st.projects[st.active] end return st.projects[i+1] end
  reaper.Main_OnCommand=function(id) eq(id,41929,'opens a tab without the default template')
    if st.open then st.projects[#st.projects+1]='new'; st.active=#st.projects end end
  reaper.CountTracks=function() return 0 end
  st.open=true
  local r=B.handlers.new_project_tab({payload={}})
  eq(r.tab,2,'new tab is the second tab'); eq(r.tabs,2,'two tabs open'); eq(st.active,2,'new tab is active')
  st.open=false
  eq(pcall(B.handlers.new_project_tab,{payload={}}),false,'no new tab is a failure')
  st.play=1
  eq(pcall(B.handlers.new_project_tab,{payload={}}),false,'refused while playing')
  for k in pairs(reaper) do reaper[k]=old[k] end
end)()

;(function()
  local old={}
  for k,v in pairs(reaper) do old[k]=v end
  local tracks={{guid='{a}',name='Song',sel=true}}
  local opened
  reaper.CountTracks=function() return #tracks end
  reaper.GetTrack=function(_,i) return tracks[i+1] end
  reaper.GetTrackGUID=function(t) return t.guid end
  reaper.GetTrackName=function(t) return true,t.name end
  reaper.IsTrackSelected=function(t) return t.sel end
  reaper.SetTrackSelected=function(t,v) t.sel=v end
  reaper.SetOnlyTrackSelected=function(t) for _,x in ipairs(tracks) do x.sel=(x==t) end end
  reaper.ValidatePtr=function() return true end
  reaper.UpdateArrange=function() end
  reaper.Main_openProject=function(path) opened=path
    if path:find('rig') then tracks[#tracks+1]={guid='{m}',name='Monarch'}; tracks[#tracks+1]={guid='{k}',name='Kick'} end end
  local f=io.open('test-rig.RTrackTemplate','w'); f:write('<TRACK>'); f:close()
  local r=B.handlers.insert_track_template({payload={path='test-rig.RTrackTemplate'}})
  eq(opened,'test-rig.RTrackTemplate','REAPER loads the template')
  eq(r.count,2,'two tracks added'); eq(r.added[1].name,'Monarch','added tracks reported in order')
  eq(r.added[1].index,2,'added after the existing track'); eq(r.added[2].guid,'{k}','added by GUID')
  eq(tracks[1].sel,true,'original selection restored'); eq(tracks[2].sel,false,'new tracks not left selected')
  local g=io.open('empty.RTrackTemplate','w'); g:write('x'); g:close()
  eq(pcall(B.handlers.insert_track_template,{payload={path='empty.RTrackTemplate'}}),false,'no tracks added is a failure')
  eq(pcall(B.handlers.insert_track_template,{payload={path='song.rpp'}}),false,'only track templates')
  eq(pcall(B.handlers.insert_track_template,{payload={path='missing.RTrackTemplate'}}),false,'missing file refused')
  os.remove('test-rig.RTrackTemplate'); os.remove('empty.RTrackTemplate')
  for k in pairs(reaper) do reaper[k]=old[k] end
end)()

;(function()
  for _,name in ipairs({'link_fx_midi_cc','get_midi_inputs','configure_midi_input','insert_midi_events',
      'save_project_as','get_fx_preset','set_fx_preset','new_project_tab','insert_track_template'}) do
    eq(type(B.handlers[name]),'function',name..' is a registered command')
  end
end)()

;(function()
-- Actions, scripts and the tempo map (2026-10-20, issue #26). Fakes stand in
-- for the action list, the kbd_* lookups and a sortable tempo-marker store;
-- every claim is proved by reading the fake back, never by trusting the
-- handler's own bookkeeping.
local old = {}
for k, v in pairs(reaper) do old[k] = v end
local TA = B.tempo_and_actions
local H = B.handlers

-- action_section: names, numbers, refusals
local id, name = TA.action_section(nil)
eq(id, 0, "default section is main"); eq(name, "main", "default section name")
id, name = TA.action_section("MIDI Editor")
eq(id, 32060, "section names are case and space tolerant"); eq(name, "midi_editor", "normalized name")
eq(TA.action_section(32061), 32061, "numeric section ids pass through")
ok(not pcall(TA.action_section, "arrange"), "unknown section name refused")
ok(not pcall(TA.action_section, 7), "unknown numeric section refused")

-- list_actions over a fake action list
local ACTIONS = {
  { 40001, "Track: Insert new track" },
  { 40005, "Track: Remove tracks" },
  { 65001, "SWS: Normalize items to peak", "SWS_NORMPEAK" },
  { 1007, "Transport: Play/stop" },
  { 40364, "Options: Toggle metronome", nil, 1 },
}
local section_seen
reaper.kbd_enumerateActions = function(section, i)
  section_seen = section
  local row = ACTIONS[i + 1]
  if not row then return 0, "" end
  return row[1], row[2]
end
reaper.ReverseNamedCommandLookup = function(cmd)
  for _, row in ipairs(ACTIONS) do if row[1] == cmd then return row[3] end end
  return nil
end
reaper.GetToggleCommandStateEx = function(_, cmd)
  for _, row in ipairs(ACTIONS) do if row[1] == cmd then return row[4] or -1 end end
  return -1
end
local r = H.list_actions({ payload = {} })
eq(r.total_matches, 5, "no query lists everything"); eq(r.returned, 5, "all returned under the limit")
eq(section_seen, 0, "main section enumerated by id")
eq(r.actions[3].named_id, "_SWS_NORMPEAK", "named ids carry the underscore NamedCommandLookup wants")
eq(r.actions[1].named_id, nil, "native actions have no named id")
eq(r.actions[5].toggle_state, true, "toggle state is a boolean")
eq(r.actions[1].toggle_state, nil, "plain actions report no toggle state")
r = H.list_actions({ payload = { query = "track insert" } })
eq(r.total_matches, 1, "every query word must match"); eq(r.actions[1].command_id, 40001, "match is the insert action")
r = H.list_actions({ payload = { query = "normpeak" } })
eq(r.total_matches, 1, "named ids are searchable")
r = H.list_actions({ payload = { limit = 2, offset = 1 } })
eq(r.returned, 2, "limit bounds the page"); eq(r.actions[1].command_id, 40005, "offset skips matches")
eq(r.total_matches, 5, "total counts past the page")
r = H.list_actions({ payload = { section = "midi_editor" } })
eq(section_seen, 32060, "section is passed through"); eq(r.section, "midi_editor", "section echoed")
reaper.kbd_enumerateActions = nil
local okc, e = pcall(H.list_actions, { payload = {} })
ok(not okc and tostring(e):find("UNSUPPORTED_API", 1, true) ~= nil, "an old REAPER without the enumerator is a typed refusal")
reaper.kbd_enumerateActions = function(_, i)
  local row = ACTIONS[i + 1]
  if not row then return 0, "" end
  return row[1], row[2]
end

-- run_action
local ran = {}
reaper.Main_OnCommand = function(cmd) ran[#ran + 1] = cmd end
reaper.kbd_getTextFromCmd = function(cmd)
  for _, row in ipairs(ACTIONS) do if row[1] == cmd then return row[2] end end
  return ""
end
reaper.NamedCommandLookup = function(named)
  for _, row in ipairs(ACTIONS) do if row[3] and "_" .. row[3] == named then return row[1] end end
  return 0
end
local function refuse(h, payload, code)
  local ok2, e2 = pcall(h, { payload = payload })
  eq(ok2, false, "refuses " .. code)
  ok(tostring(e2):find(code, 1, true) ~= nil, "refusal names " .. code .. " (got " .. tostring(e2) .. ")")
  return tostring(e2)
end
r = H.run_action({ payload = { command_id = 40001 } })
eq(ran[#ran], 40001, "main-section actions go through Main_OnCommand")
eq(r.name, "Track: Insert new track", "name read back"); eq(r.ran, true, "ran flag")
r = H.run_action({ payload = { named_id = "SWS_NORMPEAK" } })
eq(ran[#ran], 65001, "named ids resolve without the underscore")
eq(r.named_id, "SWS_NORMPEAK", "the caller's id is echoed")
r = H.run_action({ payload = { named_id = "_SWS_NORMPEAK" } })
eq(ran[#ran], 65001, "named ids resolve with the underscore")
r = H.run_action({ payload = { command_id = 65001 } })
eq(r.named_id, "_SWS_NORMPEAK", "a numeric call still reports the named id")
local toggles = 0
local old_toggle = reaper.GetToggleCommandStateEx
reaper.GetToggleCommandStateEx = function(_, cmd)
  if cmd ~= 40364 then return -1 end
  toggles = toggles + 1
  return toggles == 1 and 0 or 1
end
r = H.run_action({ payload = { command_id = 40364 } })
eq(r.toggle_before, false, "toggle state before"); eq(r.toggle_after, true, "toggle state after")
reaper.GetToggleCommandStateEx = old_toggle
refuse(H.run_action, {}, "BAD_PAYLOAD")
refuse(H.run_action, { command_id = 0 }, "BAD_PAYLOAD")
refuse(H.run_action, { command_id = 99999 }, "ACTION_NOT_FOUND")
refuse(H.run_action, { named_id = "_NOPE" }, "ACTION_NOT_FOUND")
refuse(H.run_action, { command_id = 40004 }, "ACTION_REFUSED")
B.config.allow_risk_level_3 = false
B.config.allow_project_save = nil
B.config.allow_audio_writes = nil
local blocked = refuse(H.run_action, { command_id = 40026 }, "ACTION_BLOCKED")
ok(blocked:find("--allow-project-save", 1, true) ~= nil, "the save block names the save gate")
refuse(H.run_action, { command_id = 41824 }, "ACTION_BLOCKED")
-- 2026-12-11: the gate list was six ids, so these all sidestepped it.
refuse(H.run_action, { command_id = 40897 }, "ACTION_BLOCKED")  -- File: Save all projects
refuse(H.run_action, { command_id = 41207 }, "ACTION_BLOCKED")  -- Render all queued renders
refuse(H.run_action, { command_id = 42317 }, "ACTION_BLOCKED")  -- bounce live output
refuse(H.run_action, { command_id = 40877 }, "ACTION_BLOCKED")  -- freeze (from the id run)
refuse(H.run_action, { command_id = 42594 }, "ACTION_BLOCKED")  -- last stem-render id in the run
refuse(H.run_action, { command_id = 40668 }, "ACTION_REFUSED")  -- Stop (DELETE all recorded media)
-- Save-and-render-proxy needs BOTH switches: save open, audio still shut.
B.config.allow_project_save = true
local proxy = refuse(H.run_action, { command_id = 42332 }, "ACTION_BLOCKED")
ok(proxy:find("--allow-audio-writes", 1, true) ~= nil, "proxy render names the audio gate")
B.config.allow_project_save = nil
refuse(H.run_action, { command_id = 40098 }, "ACTION_REFUSED")  -- Clean current project directory
local before = #ran
B.config.allow_project_save = true
ACTIONS[#ACTIONS + 1] = { 40026, "File: Save project" }
H.run_action({ payload = { command_id = 40026 } })
eq(ran[#ran], 40026, "save runs once its own gate is open"); eq(#ran, before + 1, "exactly once")
B.config.allow_project_save = nil
B.config.allow_risk_level_3 = true
H.run_action({ payload = { command_id = 40026 } })
eq(#ran, before + 2, "the legacy key still opens the save gate for actions, as it does for save_project")
reaper.MIDIEditor_GetActive = function() return nil end
refuse(H.run_action, { command_id = 40001, section = "midi_editor" }, "NO_MIDI_EDITOR")
local midi_ran
reaper.MIDIEditor_GetActive = function() return "editor" end
reaper.MIDIEditor_LastFocused_OnCommand = function(cmd, listview) midi_ran = { cmd, listview } end
H.run_action({ payload = { command_id = 40001, section = "midi_event_list" } })
eq(midi_ran[1], 40001, "MIDI editor actions use the focused-editor call")
eq(midi_ran[2], true, "the event-list flag is set for that section")
refuse(H.run_action, { command_id = 40001, section = "media_explorer" }, "UNSUPPORTED_SECTION")
eq(#ran, before + 2, "no Main_OnCommand for the refused sections")

-- run_script: the gate first, and strictly
B.config.allow_risk_level_3 = true
B.config.allow_script_execution = nil
local blocked_msg = refuse(H.run_script, { code = "return 1" }, "SCRIPT_BLOCKED")
ok(blocked_msg:find("no allow_risk_level_3 fallback", 1, true) ~= nil, "the refusal says the legacy key does not open it")
ok(blocked_msg:find("--allow-script-execution", 1, true) ~= nil, "the refusal names the installer flag")
B.config.allow_script_execution = "true"
refuse(H.run_script, { code = "return 1" }, "SCRIPT_BLOCKED")
B.config.allow_script_execution = true
B.config.allow_risk_level_3 = false
local t = 0
reaper.time_precise = function() t = t + 0.001; return t end
reaper.CountTracks = function() return 3 end
r = H.run_script({ payload = { code = "return reaper.CountTracks(0) * 2" } })
eq(r.return_value, 6, "the chunk sees the ReaScript API and its return value comes back")
eq(r.ran, true, "ran flag"); eq(r.return_count, 1, "return count"); eq(r.path, nil, "inline code has no path")
ok(r.elapsed_ms ~= nil and r.elapsed_ms >= 0, "elapsed time reported")
r = H.run_script({ payload = { code = "reaper.ShowConsoleMsg('hello '); reaper.ShowConsoleMsg(42)" } })
eq(r.output, "hello 42", "console output is captured instead of shown")
eq(r.return_value, nil, "no return is nil"); eq(r.return_count, 0, "zero returns counted")
eq(r.output_truncated, false, "short output is not truncated")
r = H.run_script({ payload = { code = "local s = string.rep('x', 70000); reaper.ShowConsoleMsg(s); return #s" } })
eq(#r.output, 65536, "output is capped"); eq(r.output_truncated, true, "and says so"); eq(r.return_value, 70000, "the script itself still ran")
r = H.run_script({ payload = { code = "return { a = 1, list = { 1, 2 }, f = function() end, inf = 1/0 }" } })
eq(r.return_value.a, 1, "tables come back"); eq(r.return_value.list[2], 2, "arrays come back")
eq(type(r.return_value.f), "string", "functions become strings"); eq(r.return_value.inf, "inf", "non-finite numbers become strings")
r = H.run_script({ payload = { code = "local a = ...; return a.x + args.x", args = { x = 5 } } })
eq(r.return_value, 10, "args reach the chunk as ... and as the global args")
r = H.run_script({ payload = { code = "return 1, 'two'" } })
eq(r.return_count, 2, "multiple returns are counted"); eq(r.return_value, 1, "the first is return_value")
refuse(H.run_script, { code = "return (" }, "SCRIPT_SYNTAX")
local boom = refuse(H.run_script, { code = "error('boom')" }, "SCRIPT_ERROR")
ok(boom:find("boom", 1, true) ~= nil, "runtime errors keep the message")
refuse(H.run_script, { code = "reaper.defer(function() end)" }, "SCRIPT_DEFER_UNSUPPORTED")
refuse(H.run_script, { code = "reaper.atexit(function() end)" }, "SCRIPT_DEFER_UNSUPPORTED")
refuse(H.run_script, { code = "reaper.CountTracks = nil" }, "SCRIPT_ENV")
eq(reaper.CountTracks(), 3, "the bridge's own API table is untouched")
H.run_script({ payload = { code = "leaked = 1" } })
eq(_G.leaked, nil, "script globals stay out of the bridge's globals")
local timed = refuse(H.run_script, { code = "while true do end", timeout_seconds = 0.1 }, "SCRIPT_TIMEOUT")
ok(timed:find("one undo step", 1, true) ~= nil, "the timeout says what happened to partial changes")
eq(debug.gethook(), nil, "the instruction hook is cleared afterwards")
r = H.run_script({ payload = { code = "return 1", timeout_seconds = 9999 } })
eq(r.timeout_seconds, 600, "timeout is capped")
refuse(H.run_script, { code = "x", path = "y.lua" }, "BAD_PAYLOAD")
refuse(H.run_script, {}, "BAD_PAYLOAD")
refuse(H.run_script, { code = "" }, "BAD_PAYLOAD")
refuse(H.run_script, { path = "thing.eel" }, "BAD_PATH")
refuse(H.run_script, { path = "missing.lua" }, "SCRIPT_NOT_FOUND")
mkdirp(sandbox)  -- an earlier block may have swept the sandbox away
local f = assert(io.open(join(sandbox, "agent_test.lua"), "w"))
f:write("return 'from file ' .. tostring(select('#', ...))"); f:close()
r = H.run_script({ payload = { path = "agent_test.lua" } })
eq(r.return_value, "from file 1", "relative paths resolve under the bridge root")
ok(r.path:find("agent_test.lua", 1, true) ~= nil, "the resolved path is reported")
os.remove(join(sandbox, "agent_test.lua"))
B.config.allow_script_execution = nil

-- tempo map over a fake, sortable marker store (120 bpm 4/4: a bar is 2 s)
local markers = {}
local BAR = 2.0
reaper.CountTempoTimeSigMarkers = function() return #markers end
reaper.GetTempoTimeSigMarker = function(_, i)
  local m = markers[i + 1]
  if not m then return false end
  return true, m.time, m.measure, m.beat, m.bpm, m.num, m.denom, m.linear
end
reaper.SetTempoTimeSigMarker = function(_, idx, timepos, measurepos, _beatpos, bpm, num, denom, linear)
  local time = timepos >= 0 and timepos or measurepos * BAR
  local row = { time = time, measure = math.floor(time / BAR), beat = 0, bpm = bpm, num = num, denom = denom, linear = linear }
  if idx >= 0 then markers[idx + 1] = row else markers[#markers + 1] = row end
  table.sort(markers, function(a, b) return a.time < b.time end)
  return true
end
reaper.DeleteTempoTimeSigMarker = function(_, i)
  if not markers[i + 1] then return false end
  table.remove(markers, i + 1)
  return true
end
reaper.FindTempoTimeSigMarker = function(_, time)
  local found = -1
  for i, m in ipairs(markers) do if m.time <= time then found = i - 1 end end
  return found
end
reaper.TimeMap2_timeToBeats = function(_, s) return 0, math.floor(s / BAR) end
reaper.TimeMap2_beatsToTime = function(_, _beat, measure) return measure * BAR end
reaper.Master_GetTempo = function() return 120 end
reaper.TimeMap_GetTimeSigAtTime = function() return 4, 4, 120 end
reaper.UpdateTimeline = function() end

r = H.get_tempo_markers({ payload = {} })
eq(r.count, 0, "empty tempo map"); eq(r.at_start.numerator, 4, "start meter reported"); eq(r.base_tempo, 120, "base tempo reported")
refuse(H.set_tempo_marker, {}, "BAD_PAYLOAD")
refuse(H.set_tempo_marker, { bpm = 140 }, "BAD_PAYLOAD")
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 3 }, bpm = -1 }, "BAD_TEMPO")
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 3 }, numerator = 7 }, "BAD_PAYLOAD")
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 3 }, numerator = 7, denominator = 6 }, "BAD_TIME_SIGNATURE")
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 3 }, numerator = 0, denominator = 4 }, "BAD_TIME_SIGNATURE")
refuse(H.set_tempo_marker, { position = { type = "time", seconds = 3 }, numerator = 7, denominator = 8 }, "TIME_SIGNATURE_NEEDS_BAR")
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 0 }, bpm = 100 }, "BAD_POSITION")
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 3 }, bpm = 100, linear = "yes" }, "BAD_PAYLOAD")
refuse(H.set_tempo_marker, { index = 0, bpm = 100 }, "NO_TEMPO_MARKER")
eq(#markers, 0, "every refusal happened before any write")
r = H.set_tempo_marker({ payload = { position = { type = "bar", bar = 3 }, bpm = 140 } })
eq(r.created, true, "new marker"); eq(r.count, 1, "one marker"); eq(r.marker.bar, 3, "bar read back")
eq(r.marker.time, 4.0, "placed at the bar start"); eq(r.marker.bpm, 140, "tempo")
eq(r.marker.has_time_signature, false, "a tempo-only marker keeps the meter")
eq(markers[1].num, 0, "no meter in the payload means REAPER keeps the previous one")
r = H.set_tempo_marker({ payload = { position = { type = "bar", bar = 5 }, numerator = 7, denominator = 8 } })
eq(r.marker.bpm, 140, "a meter-only marker inherits the tempo in force at that bar")
eq(r.marker.numerator, 7, "meter"); eq(r.marker.denominator, 8, "denominator"); eq(r.marker.has_time_signature, true, "flagged")
r = H.set_tempo_marker({ payload = { position = { type = "time", seconds = 3 }, bpm = 90, linear = true } })
eq(r.marker.time, 3, "a seconds position works for a tempo-only change"); eq(r.marker.linear, true, "linear flag")
r = H.get_tempo_markers({ payload = {} })
eq(r.count, 3, "three markers"); eq(r.markers[1].time, 3, "listed in time order"); eq(r.markers[1].index, 0, "indexes are REAPER's")
r = H.set_tempo_marker({ payload = { index = 2, bpm = 160 } })
eq(r.created, false, "index edits instead of creating"); eq(r.marker.numerator, 7, "meter kept when the payload leaves it out")
eq(r.marker.bpm, 160, "tempo changed"); eq(r.count, 3, "count unchanged")
r = H.set_tempo_marker({ payload = { index = 1, position = { type = "bar", bar = 4 } } })
eq(r.marker.time, 6.0, "moved to bar 4"); eq(r.marker.bpm, 140, "tempo kept on a move")
refuse(H.delete_tempo_marker, {}, "BAD_PAYLOAD")
refuse(H.delete_tempo_marker, { index = 9 }, "NO_TEMPO_MARKER")
refuse(H.delete_tempo_marker, { position = { type = "time", seconds = 3.5 } }, "NO_TEMPO_MARKER")
eq(#markers, 3, "refused deletes delete nothing")
r = H.delete_tempo_marker({ payload = { position = { type = "bar", bar = 4 } } })
eq(r.deleted.bpm, 140, "deleted by position"); eq(r.count, 2, "two left")
r = H.delete_tempo_marker({ payload = { index = 0 } })
eq(r.deleted.time, 3, "deleted by index"); eq(r.count, 1, "one left")
reaper.SetTempoTimeSigMarker = function() return true end
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 9 }, bpm = 100 }, "TEMPO_MARKER_VERIFY_FAILED")
reaper.SetTempoTimeSigMarker = function() return false end
refuse(H.set_tempo_marker, { position = { type = "bar", bar = 9 }, bpm = 100 }, "TEMPO_MARKER_FAILED")

for _, cmd in ipairs({ "list_actions", "run_action", "run_script",
    "get_tempo_markers", "set_tempo_marker", "delete_tempo_marker" }) do
  eq(type(H[cmd]), "function", cmd .. " is a registered command")
end
for k in pairs(reaper) do reaper[k] = old[k] end
end)()

-- A config that opens but cannot be read must fail closed, never be
-- replaced by defaults (that would drop a saved auth_token).
do
  -- The read fails, and any later open says the file is gone (it was moved
  -- in between): still not a first run.
  local real_open, writes, opens = io.open, 0, 0
  io.open = function(path, mode)
    if tostring(path):find("bridge_config.json", 1, true) then
      if tostring(mode):find("w", 1, true) then writes = writes + 1; return nil, "blocked" end
      opens = opens + 1
      if opens > 1 then return nil, "bridge_config.json: No such file or directory" end
      return { read = function() return nil end, close = function() end }
    end
    return real_open(path, mode)
  end
  local ok_load, cfg = pcall(B.load_config)
  io.open = real_open
  ok(ok_load, "load_config survives an unreadable file")
  ok(cfg and cfg._error and cfg._error:find("cannot be read", 1, true) ~= nil,
     "unreadable config is CONFIG_INVALID")
  eq(writes, 0, "unreadable config is not overwritten")
end

print(("test_bridge: OK (%d checks)"):format(checks))
