"""Standard MIDI File writer/reader for keys parts.

Format 0, one track, any channels. Same event dicts as guitargen:

    {"type": "note", "tick": int, "pitch": 0..127, "vel": 1..127,
     "dur": int>0, "chan": 0..15}
    {"type": "cc",   "tick": int, "cc": 0..127, "val": 0..127, "chan": 0..15}

The header carries the real time signature (guitargen's writer always says
4/4), so a 7/8 part lands on REAPER's grid as 7/8. At one tick: CC first, then
note-offs, then note-ons, so a pedal change or keyswitch lands before the note
it shapes and a note-off frees a pitch before it is struck again.
"""
import struct


def _vlq(n):
    if n < 0:
        raise ValueError(f"delta time cannot be negative: {n}")
    b = [n & 0x7F]
    n >>= 7
    while n:
        b.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(b)


def write_smf(events, ppq=480, tempo=120, meter=(4, 4)):
    if tempo <= 0:
        raise ValueError(f"tempo must be positive, got {tempo}")
    us_per_qn = int(round(60_000_000 / tempo))
    if us_per_qn > 0xFFFFFF:
        raise ValueError(f"tempo {tempo} below the SMF representable range")
    num, den = meter
    if den & (den - 1) or not 1 <= den <= 64:
        raise ValueError(f"meter denominator {den} is not a power of two")

    msgs = []
    for e in events:
        kind = e.get("type", "note")
        chan = int(e.get("chan", 0))
        if not 0 <= chan <= 15:
            raise ValueError(f"MIDI channel {chan} out of range 0-15")
        tick = int(e["tick"])
        if tick < 0:
            raise ValueError(f"event tick cannot be negative: {tick}")
        if kind == "cc":
            cc, val = int(e["cc"]), int(e["val"])
            if not (0 <= cc <= 127 and 0 <= val <= 127):
                raise ValueError(f"CC {cc}={val} out of range 0-127")
            msgs.append((tick, 0, 0xB0 | chan, cc, val))
        elif kind == "note":
            pitch, vel, dur = int(e["pitch"]), int(e["vel"]), int(e["dur"])
            if not 0 <= pitch <= 127:
                raise ValueError(f"MIDI pitch {pitch} out of range 0-127")
            if not 1 <= vel <= 127:
                raise ValueError(f"note velocity {vel} out of range 1-127")
            if dur <= 0:
                raise ValueError(f"note duration must be positive, got {dur}")
            msgs.append((tick, 2, 0x90 | chan, pitch, vel))
            msgs.append((tick + dur, 1, 0x80 | chan, pitch, 0))
        else:
            raise ValueError(f"unknown event type: {kind!r}")
    msgs.sort(key=lambda m: (m[0], m[1]))

    trk = bytearray()
    trk += _vlq(0) + bytes([0xFF, 0x51, 0x03]) + struct.pack(">I", us_per_qn)[1:]
    trk += _vlq(0) + bytes([0xFF, 0x58, 0x04, num, den.bit_length() - 1, 24, 8])
    prev = 0
    for tick, _order, status, d1, d2 in msgs:
        trk += _vlq(tick - prev) + bytes([status, d1, d2])
        prev = tick
    trk += _vlq(0) + bytes([0xFF, 0x2F, 0x00])
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ppq)
    return header + b"MTrk" + struct.pack(">I", len(trk)) + bytes(trk)


def parse_smf(data):
    """Notes (with durations), CCs, tempo and meter back out of a file."""
    if data[:4] != b"MThd":
        raise ValueError("not a Standard MIDI File")
    ppq = struct.unpack(">H", data[12:14])[0]
    i = data.index(b"MTrk")
    length = struct.unpack(">I", data[i + 4:i + 8])[0]
    p, end = i + 8, i + 8 + length

    def vlq(p):
        n = 0
        while True:
            b = data[p]
            p += 1
            n = (n << 7) | (b & 0x7F)
            if not b & 0x80:
                return n, p

    notes, ccs, held = [], [], {}
    t, status, tempo, meter = 0, None, None, None
    while p < end:
        dt, p = vlq(p)
        t += dt
        if data[p] & 0x80:
            status = data[p]
            p += 1
        if status == 0xFF:
            kind = data[p]
            ln, q = vlq(p + 1)
            body = data[q:q + ln]
            if kind == 0x51:
                tempo = 60_000_000 / int.from_bytes(body, "big")
            elif kind == 0x58:
                meter = (body[0], 2 ** body[1])
            p = q + ln
            continue
        hi, chan = status & 0xF0, status & 0x0F
        d1, d2 = data[p], data[p + 1]
        p += 2
        if hi == 0xB0:
            ccs.append({"tick": t, "cc": d1, "val": d2, "chan": chan})
        elif hi == 0x90 and d2 > 0:
            n = {"tick": t, "pitch": d1, "vel": d2, "chan": chan, "dur": None}
            notes.append(n)
            held.setdefault((chan, d1), []).append(n)
        elif hi in (0x80, 0x90):
            q = held.get((chan, d1))
            if q:
                n = q.pop(0)
                n["dur"] = t - n["tick"]
    return {"ppq": ppq, "tempo": tempo, "meter": meter, "notes": notes, "ccs": ccs}
