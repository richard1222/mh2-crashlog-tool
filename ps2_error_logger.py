#!/usr/bin/env python3
"""PS2 error logger for PCSX2 test runs (GTA San Andreas + Manhunt 2).

Built on mh2_crashlog.py (Richard's crash-log tool): same parser,
signature definition and exit-code contract (0 clean / 2 crash / 1 error).

What this adds, honestly scoped:
- Live watcher: tails the PCSX2 log, reports the exact FIRST fault the
  moment a fatal signature appears, separating first fault from cascade.
- Known crash-signature matching for both games (table below; only
  signatures actually seen in prior ledgers are listed).
- Timeline of last events (ELF load, ISO open, memcard, pad, VM pause).
- Clean-run vs modded-run diff (two logs).
- Bisect-layer suggestion from fault shape (heuristic, labelled as such).
- PINE hook: PCSX2's PINE IPC (EnablePINE=true, slot 28011) gives host
  read/write access to EE RAM. This is a memory hook, NOT EE code
  injection: no exception handler is installed in the game, registers/PC
  are not readable over PINE, and no game ELF is patched. With PINE the
  logger can snapshot EE RAM around a fault address, poll watchpoints,
  and write a marker/ring-buffer into a caller-chosen scratch address
  (test runs only). Fault PC/bad address come from the log, exactly.
- Game-window-only screenshot on fault (Windows, ctypes; optional).
- Emulator extras (emu_extras.py): animation pose dump/compare
  (exported JSON; no live skeleton read), FPS graph (ASCII+SVG),
  memory-card pristine hash check, level-load timer (heuristic),
  auto screenshot on hang (log-growth stall in --watch).

Tools only. No game files. Do not publish without Richard's approval.
"""
import argparse, hashlib, json, os, re, socket, struct, sys, time
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mh2_crashlog as base

# Known signatures actually seen in prior testing (ledgers 2026-12-20).
# Manhunt 2: vending-chunk TLB walk, first fault pc=0x1d2258 (tool repo
# llms.txt) / pc 0x1d38bc bad pointer 0x32545145 (memory topic file).
KNOWN = [
    dict(game="manhunt2", name="vending-chunk TLB walk",
         pcs={0x1d2258, 0x1d38bc}, addr_base=0x32545145,
         note="Missing vending execution chunk signature (Stage 26-28 era). "
              "Check level MODELS chunk table before anything else."),
    dict(game="manhunt2", name="OSDSYS fallback after TLB storm",
         pcs=set(), addr_base=None,
         note="Game died to PS2 browser; first TLB fault is the cause, "
              "OSDSYS lines are cascade."),
    dict(game="manhunt2", name="quit->Relive->Safe House browser kick",
         pcs={0x2c87b8}, addr_base=0x49,
         note="Seen Stage51 and Stage54 (2026-12-21): quit a level, "
              "Relive -> Safe House load faults pc=0x2c87b8 addr=0x49 "
              "[load], TLB storm, game returns to PS2 browser/OSDSYS. "
              "Fresh-boot Safe House loads clean; path-specific."),
    dict(game="san-andreas", name="disc-read error screen (in-game)",
         pcs=set(), addr_base=None,
         note="SA shows 'Error reading the Grand Theft Auto: San Andreas "
              "disc' when streaming/model load fails; log may stay clean. "
              "Isolate staged build vs test variant before blaming setup."),
]

TIMELINE_PATTERNS = [
    ("iso_open", re.compile(r"isoFile open ok: (.+)")),
    ("elf_load", re.compile(r"ELF Loading: (\S+).*EntryPoint = (\S+)")),
    ("elf_exec", re.compile(r"ELF (\S+) with entry point .* is executing")),
    ("memcard", re.compile(r"(McdSlot \d+ \[File\]: .+)")),
    ("pad", re.compile(r"Pad: DS2 Config Finished - (\S+)")),
    ("vm_pause", re.compile(r"\(VMManager\) Pausing")),
    ("vm_resume", re.compile(r"\(VMManager\) Resuming")),
    ("cdvd", re.compile(r"\b(cdvd\w*|CDVD)\b.*", re.I)),
    ("gs_mode", re.compile(r"UpdateVSyncRate: Mode Changed to (\w+)")),
]

def timeline(path):
    events = []
    for i, raw in enumerate(open(path, encoding="utf-8", errors="replace"), 1):
        m = base.TS.match(raw.rstrip("\n"))
        ts, text = (float(m.group(1)), m.group(2)) if m else (None, raw.strip())
        for kind, rx in TIMELINE_PATTERNS:
            mm = rx.search(text)
            if mm:
                events.append(dict(line=i, t=ts, kind=kind,
                                   detail=" ".join(g for g in mm.groups() if g)[:160]))
                break
    # collapse consecutive pad/gs repeats
    out = []
    for e in events:
        if out and out[-1]["kind"] == e["kind"] and e["kind"] in ("pad", "gs_mode"):
            out[-1] = e
        else:
            out.append(e)
    return out

def cascade(p, a):
    """First fault vs cascade: TLB faults grouped by PC in time order.
    The first PC to fault is the first fault; PCs that only appear after
    the first storm are cascade until proven otherwise."""
    tlb = p["tlb"]
    if not tlb:
        return dict(first_fault=None, cascade_pcs=[], note="no TLB faults")
    first = tlb[0]
    seen_order = []
    for x in tlb:
        if x["pc"] not in seen_order:
            seen_order.append(x["pc"])
    return dict(
        first_fault=dict(pc=f"0x{first['pc']:x}", addr=f"0x{first['addr']:x}",
                         op=first["op"], t=first["t"], line=first["line"]),
        pc_order=[f"0x{pc:x}" for pc in seen_order],
        cascade_pcs=[f"0x{pc:x}" for pc in seen_order[1:]],
        osdsys_cascade=any(f["kind"] == "osdsys_fallback" for f in p["fatals"]),
        note="First fault is the cause to chase; later PCs/OSDSYS are "
             "cascade unless they also occur in a clean-control run.")

def match_known(p, a, game):
    hits = []
    pcs = {x["pc"] for x in p["tlb"]}
    addrs = [x["addr"] for x in p["tlb"]]
    for k in KNOWN:
        if game and k["game"] != game:
            continue
        pc_hit = bool(pcs & k["pcs"])
        addr_hit = bool(k["addr_base"] and addrs and
                        abs(min(addrs) - k["addr_base"]) < 0x10000)
        if pc_hit or addr_hit:
            hits.append(dict(name=k["name"], game=k["game"],
                             pc_match=pc_hit, addr_match=addr_hit, note=k["note"]))
    return hits

def bisect_suggestion(p, a):
    """Heuristic only, labelled as such in reports."""
    if not a["crash"]:
        return "No crash in log; no bisect suggested. Clean log does not " \
               "prove the build fixed -- the scene must load and play."
    if p["tlb"]:
        addrs = [x["addr"] for x in p["tlb"]]
        if min(addrs) > 0x20000000:
            return ("Heuristic: bad address is ASCII-like/high -- suspect a "
                    "missing/wiped data chunk or table entry (model/script "
                    "extent), bisect data extents first, not code.")
        if max(addrs) < 0x10000:
            return ("Heuristic: near-null dereference -- suspect a failed "
                    "load returning null (missing file/model), bisect the "
                    "last-loaded asset first.")
        return ("Heuristic: TLB walk -- bisect the most recently changed "
                "extent (one change at a time from last clean build).")
    kinds = {f["kind"] for f in p["fatals"]}
    if "elf_load_fail" in kinds:
        return "Heuristic: ELF/disc setup layer first (ISO path, disc source), not game data."
    return "Heuristic: emulator-side fatal; check settings/disc source before game data."

# ---------------- PINE EE-memory hook ----------------
class Pine:
    """PCSX2 PINE IPC client. Memory read/write only; no PC/registers,
    no code injection. Requires EnablePINE=true in PCSX2.ini."""
    OPS = dict(read8=0, read16=1, read32=2, read64=3,
               write8=4, write16=5, write32=6, write64=7,
               version=8, status=15)
    def __init__(self, host="127.0.0.1", port=28011, timeout=5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
    def _call(self, op, addr=0, value=None, vsize=0):
        payload = struct.pack("<B", op)
        if op not in (self.OPS["version"], self.OPS["status"]):
            payload += struct.pack("<I", addr)
        if value is not None:
            payload += value.to_bytes(vsize, "little")
        self.sock.sendall(struct.pack("<I", len(payload) + 4) + payload)
        hdr = self._recv(4)
        size = struct.unpack("<I", hdr)[0]
        body = self._recv(size - 4)
        if not body or body[0] != 0:
            raise IOError(f"PINE op {op} failed, result {body[:1]!r}")
        return body[1:]
    def _recv(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise IOError("PINE connection closed")
            buf += chunk
        return buf
    def version(self):
        return self._call(self.OPS["version"]).split(b"\0")[0].decode("utf-8", "replace")
    def read32(self, addr):
        return struct.unpack("<I", self._call(self.OPS["read32"], addr)[:4])[0]
    def write32(self, addr, value):
        self._call(self.OPS["write32"], addr, value & 0xFFFFFFFF, 4)
    def read_mem(self, addr, length):
        out = b""
        while length >= 4:
            out += struct.pack("<I", self.read32(addr + len(out)))
            length -= 4
        while length > 0:
            out += self._call(self.OPS["read8"], addr + len(out))[:1]
            length -= 1
        return out
    def snapshot(self, addr, length=256):
        data = self.read_mem(addr, length)
        lines = []
        for i in range(0, len(data), 16):
            chunk = data[i:i+16]
            lines.append(f"0x{addr+i:08x}  " +
                         " ".join(f"{b:02x}" for b in chunk) + "  " +
                         "".join(chr(b) if 32 <= b < 127 else "." for b in chunk))
        return dict(addr=f"0x{addr:x}", length=len(data),
                    sha256=hashlib.sha256(data).hexdigest(), hexdump=lines)
    def watchpoint(self, addr, seconds=10.0, interval=0.25):
        """Polling watchpoint (PINE has no hardware watchpoints)."""
        ring = []
        last = None
        t0 = time.time()
        while time.time() - t0 < seconds:
            v = self.read32(addr)
            if v != last:
                ring.append(dict(t=round(time.time() - t0, 3),
                                 addr=f"0x{addr:x}", value=f"0x{v:08x}"))
                last = v
            time.sleep(interval)
        return ring
    def close(self):
        try: self.sock.close()
        except Exception: pass

def screenshot_game_window(path):
    """Windows only: capture the PCSX2 game window rect, nothing else."""
    if sys.platform != "win32":
        return None
    import ctypes, subprocess
    from ctypes import wintypes
    u = ctypes.windll.user32
    found = []
    def cb(hwnd, _):
        ln = u.GetWindowTextLengthW(hwnd)
        if ln:
            buf = ctypes.create_unicode_buffer(ln + 1)
            u.GetWindowTextW(hwnd, buf, ln + 1)
            if "PCSX2" in buf.value or "San Andreas" in buf.value or "Manhunt" in buf.value:
                found.append(hwnd)
        return True
    u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    if not found:
        return None
    hwnd = found[-1]
    r = wintypes.RECT(); u.GetWindowRect(hwnd, ctypes.byref(r))
    x, y, w, h = r.left, r.top, r.right - r.left, r.bottom - r.top
    ps = ("Add-Type -AssemblyName System.Drawing;"
          f"$b=New-Object Drawing.Bitmap {w},{h};$g=[Drawing.Graphics]::FromImage($b);"
          f"$g.CopyFromScreen({x},{y},0,0,$b.Size);$b.Save('{path}',"
          "[Drawing.Imaging.ImageFormat]::Png);$g.Dispose();$b.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=30)
    return path if os.path.exists(path) else None

# ---------------- error classification (2026-12-21 upgrade) ----------------
DISC_PATTERNS = [
    ("disc_read", re.compile(r"(cdvd|CDVD|isoFile|disc).*(read error|failed|error reading|seek fail|not found)", re.I)),
    ("disc_read", re.compile(r"Error reading the .*disc", re.I)),
    ("disc_read", re.compile(r"Failed to (open|read) (ISO|disc|ELF)", re.I)),
]
BROWSER_PATTERNS = [
    re.compile(r"cdvdLoadElf\(\).*rom0:OSDSYS"),
    re.compile(r"Failed to read ELF being loaded: rom0:OSDSYS"),
    re.compile(r"ELF Loading: , Game CRC = 00000000"),
]
SHUTDOWN_PATTERNS = [
    re.compile(r"(VMManager.*(Shutdown|Stopping)|Shutting down|Exiting PCSX2|Closing PCSX2|Releasing host memory for virtual systems)", re.I),
]

def read_lines(path):
    return open(path, encoding="utf-8", errors="replace").read().splitlines()

def classify(path, p, a, frame_hashes=None, stall_seconds=None,
             exit_state_hint=None, tail_n=40):
    """Every error shape, not just TLB: quit-to-PS2-browser/OSDSYS,
    hang/freeze, disc-read, crash with no fatal line. Returns dict with
    readable code/reason, last EE activity, exit path/state, last log
    lines, timeline tail and a plain-English summary."""
    lines = read_lines(path)
    parsed = []
    for i, raw in enumerate(lines, 1):
        m = base.TS.match(raw)
        parsed.append((i, float(m.group(1)) if m else None,
                       m.group(2) if m else raw))
    browser = [dict(line=i, t=t, text=txt.strip()) for i, t, txt in parsed
               if any(rx.search(txt) for rx in BROWSER_PATTERNS)]
    disc = [dict(line=i, t=t, text=txt.strip()) for i, t, txt in parsed
            if any(rx.search(txt) for _, rx in DISC_PATTERNS)]
    shutdown = [dict(line=i, t=t, text=txt.strip()) for i, t, txt in parsed
                if any(rx.search(txt) for rx in SHUTDOWN_PATTERNS)]
    # hang/freeze: identical repeated frame hashes, or log timestamp stall
    freeze = None
    if frame_hashes:
        run = 1; best = (1, frame_hashes[0] if frame_hashes else None)
        for prev, cur in zip(frame_hashes, frame_hashes[1:]):
            run = run + 1 if cur == prev else 1
            if run > best[0]: best = (run, cur)
        if best[0] >= 3:
            freeze = dict(kind="repeated_frame", repeats=best[0],
                          frame_hash=best[1],
                          note=f"{best[0]} identical consecutive frames: "
                               "game frozen/hung, VM still running.")
    ts_list = [(i, t) for i, t, _ in parsed if t is not None]
    max_gap = None
    if len(ts_list) > 1:
        gaps = [(ts_list[k+1][1]-ts_list[k][1], ts_list[k][0], ts_list[k+1][0])
                for k in range(len(ts_list)-1)]
        g, l0, l1 = max(gaps)
        max_gap = dict(seconds=round(g, 3), from_line=l0, to_line=l1)
        if stall_seconds and g >= stall_seconds and not freeze:
            freeze = dict(kind="log_stall", seconds=round(g, 3),
                          from_line=l0, to_line=l1,
                          note=f"No log progress for {g:.1f}s between "
                               f"lines {l0}-{l1}: hang/no-progress.")
    first = p["tlb"][0] if p["tlb"] else None
    last_ee = None
    if p["tlb"]:
        x = p["tlb"][-1]
        last_ee = dict(kind="tlb_miss", line=x["line"], t=x["t"],
                       detail=f"pc=0x{x['pc']:x} addr=0x{x['addr']:x} [{x['op']}]")
    elif p["fatals"]:
        x = p["fatals"][-1]
        last_ee = dict(kind=x["kind"], line=x["line"], t=x["t"], detail=x["text"])
    elif parsed:
        i, t, txt = parsed[-1]
        last_ee = dict(kind="last_log_line", line=i, t=t, detail=txt.strip()[:200])
    if browser:
        exit_state = "returned_to_ps2_browser_osdsys"
        exit_path = ("Game exited to the PS2 browser/memory-card screen: "
                     "EE faulted, BIOS OSDSYS was loaded "
                     "(cdvdLoadElf rom0:OSDSYS), game ELF no longer running.")
    elif shutdown:
        exit_state = "clean_shutdown"
        exit_path = "Emulator/game shut down cleanly per log."
    elif exit_state_hint:
        exit_state = exit_state_hint
        exit_path = f"Exit state supplied by caller: {exit_state_hint}."
    else:
        exit_state = "unknown_still_running_or_killed"
        exit_path = ("No browser return or clean shutdown in log: game was "
                     "still running, hung, or the emulator was killed.")
    if browser and first:
        code = "QUIT_TO_BROWSER_AFTER_TLB_FAULT"
        reason = (f"EE touched unmapped memory at pc=0x{first['pc']:x} "
                  f"addr=0x{first['addr']:x} [{first['op']}], TLB storm "
                  f"({len(p['tlb'])} misses), then the game kicked out to "
                  "the PS2 browser/memory-card screen (OSDSYS return).")
    elif browser:
        code = "QUIT_TO_BROWSER_NO_FATAL_LINE"
        reason = ("Game returned to the PS2 browser/OSDSYS with no TLB or "
                  "fatal line before it: crash/exit with no fatal line in "
                  "log. Last EE activity and last log lines below are the "
                  "evidence; do not call this clean.")
    elif disc:
        code = "DISC_READ_ERROR"
        reason = f"Disc/ISO read failure in log line {disc[0]['line']}: {disc[0]['text']}"
    elif freeze:
        code = "HANG_FREEZE_NO_PROGRESS"
        reason = freeze["note"]
    elif first:
        code = "TLB_FAULT_NO_BROWSER_RETURN"
        reason = (f"EE touched unmapped memory at pc=0x{first['pc']:x} "
                  f"addr=0x{first['addr']:x} [{first['op']}]; no OSDSYS "
                  "browser return captured (hung or killed after fault).")
    elif p["fatals"]:
        code = "FATAL_NO_TLB"
        reason = f"Fatal emulator error: {p['fatals'][0]['kind']} line {p['fatals'][0]['line']}."
    else:
        code = "NO_ERROR_IN_LOG"
        reason = ("No TLB, browser return, disc-read, hang or fatal line in "
                  "this log. Clean log alone does not prove the scene "
                  "played; pair with screenshot/FPS/ammo evidence.")
    is_error = code != "NO_ERROR_IN_LOG"
    plain = (f"{'ERROR' if is_error else 'OK'} [{code}]: {reason} "
             f"Exit state: {exit_state}. "
             + (f"First fault pc=0x{first['pc']:x} addr=0x{first['addr']:x} "
                f"[{first['op']}] t={first['t']}s line {first['line']}. "
                if first else "No fault address in log. ")
             + (f"Last EE activity: {last_ee['kind']} line {last_ee['line']} "
                f"t={last_ee['t']}s: {last_ee['detail']}." if last_ee else ""))
    return dict(code=code, reason=reason, is_error=is_error,
                plain_english=plain, exit_state=exit_state,
                exit_path=exit_path,
                first_fault=(dict(pc=f"0x{first['pc']:x}",
                                  addr=f"0x{first['addr']:x}",
                                  op=first["op"], t=first["t"],
                                  line=first["line"]) if first else None),
                last_ee_activity=last_ee,
                browser_return=browser, disc_errors=disc,
                shutdown_lines=shutdown, freeze=freeze,
                max_log_gap=max_gap,
                last_log_lines=[dict(line=i, t=t, text=txt.rstrip())
                                for i, t, txt in parsed[-tail_n:]])


# ---------------- approved additions (2026-12-21) ----------------
LEVEL_NAMES = {
    "A01": "Awakening", "A02_TH": "Ghosts", "A04_SM": "Sexual Deviants",
    "A06_CI": "Red Light / Safe House area", "A07_2T": "Safe House",
    "A14_SU": "Assassination", "A15_CE": "Most Wanted",
    "A18_MA": "Ritual Cleansing",
}
def last_level(path, label=None):
    """Last level/map seen: caller label wins; else last level-dir or
    episode token in log. Honest: PCSX2 log often has no level name."""
    found = None
    for i, raw in enumerate(read_lines(path), 1):
        for tok, name in LEVEL_NAMES.items():
            if tok in raw:
                found = dict(token=tok, name=name, line=i, source="log")
        m = re.search(r"LEVELS[/\\]([A-Z0-9_]+)", raw)
        if m:
            found = dict(token=m.group(1),
                         name=LEVEL_NAMES.get(m.group(1), m.group(1)),
                         line=i, source="log")
    if label:
        return dict(name=label, token=None, line=None,
                    source="caller_label", log_guess=found)
    return found or dict(name=None, token=None, line=None,
                         source="not_in_log",
                         note="PCSX2 log carries no level name for this run; "
                              "pass --level to record it exactly.")

def fps_warning(fps_series, drop_below=15.0, baseline=30.0):
    """FPS-drop warning before hang: sustained low FPS at series end."""
    if not fps_series:
        return None
    vals = [float(x) for x in fps_series]
    low_tail = 0
    for v in reversed(vals):
        if v < drop_below: low_tail += 1
        else: break
    return dict(samples=len(vals), min=min(vals), last=vals[-1],
                baseline=baseline, drop_below=drop_below,
                low_tail_samples=low_tail,
                warning=bool(low_tail >= 3),
                note=(f"FPS dropped below {drop_below} for last "
                      f"{low_tail} samples (min {min(vals)}): hang warning."
                      if low_tail >= 3 else
                      "No sustained FPS drop at series end."))

def compare_retail(rep, retail_path, game=None):
    """Auto-compare vs retail-control log: same fault in retail = not
    mod-caused (or shared base); mod-only fault = bisect mod extents."""
    rp, ra, rrep = full_report(retail_path, game, label="retail-control")
    rc = rrep["classification"]; mc = rep["classification"]
    same_sig = bool(rep["signature"] and rep["signature"] == rrep["signature"])
    same_code = mc["code"] == rc["code"]
    if same_sig:
        verdict = ("SAME crash signature in retail control: fault is in "
                   "shared base/path, not proven mod-caused.")
    elif mc["is_error"] and not rc["is_error"]:
        verdict = ("Mod run errors, retail control clean: bisect mod "
                   "changes from last clean build.")
    elif mc["is_error"] and rc["is_error"]:
        verdict = ("Both error but signatures differ: different faults; "
                   "compare first faults, do not merge.")
    else:
        verdict = "No mod-run error to compare against retail."
    return dict(retail_log=retail_path, retail_code=rc["code"],
                retail_signature=rrep["signature"],
                mod_code=mc["code"], mod_signature=rep["signature"],
                same_signature=same_sig, same_code=same_code,
                verdict=verdict)


def full_report(path, game=None, label=None, frame_hashes=None,
                stall_seconds=None, exit_state_hint=None, tail_n=40,
                level=None, fps_series=None, screenshot=None,
                pose=None, fps_graph=None, memcard=None):
    import emu_extras
    p = base.parse(path); a = base.analyze(p)
    return p, a, dict(
        generated=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        game=game, label=label, log=p["path"], lines=p["lines"],
        duration_s=p["duration_s"], meta=p["meta"],
        crash=a["crash"], verdict=a["verdict"], signature=a["signature"],
        tlb=a["tlb"], fatals=a["fatals"], warnings=a["warnings"],
        cascade=cascade(p, a), known_matches=match_known(p, a, game),
        classification=classify(path, p, a, frame_hashes,
                                stall_seconds, exit_state_hint, tail_n),
        timeline=timeline(path), bisect_suggestion=bisect_suggestion(p, a),
        last_level=last_level(path, level),
        level_loads=emu_extras.level_loads(path),
        pose_dump=pose, fps_graph=fps_graph, memcard_check=memcard,
        fps_warning=fps_warning(fps_series),
        screenshot=(dict(path=screenshot, exists=os.path.isfile(screenshot),
                         scope="game-window crop supplied/captured on fault")
                    if screenshot else None),
        injection_level="log watcher + optional PINE EE-memory hook; "
                        "no EE code injection, no register/PC read")

def report_txt(rep):
    L = [f"PS2 error logger report -- {rep.get('label') or rep.get('game') or 'run'}",
         f"Generated {rep['generated']}", "", f"Verdict: {rep['verdict']}"]
    if rep["signature"]:
        L.append(f"Crash signature: {rep['signature']}")
    c = rep["cascade"]
    if c["first_fault"]:
        f = c["first_fault"]
        L.append(f"First fault: pc={f['pc']} addr={f['addr']} [{f['op']}] "
                 f"t={f['t']}s line {f['line']}")
        L.append(f"Cascade PCs (after first fault): {c['cascade_pcs'] or 'none'}")
        L.append(f"OSDSYS cascade: {c['osdsys_cascade']}")
    for k in rep["known_matches"]:
        L.append(f"Known signature match: {k['name']} -- {k['note']}")
    if not rep["crash"] and rep.get("game") == "san-andreas":
        L.append("Caveat (known SA signature): SA can show the in-game "
                 "'Error reading the disc' screen while this log stays "
                 "clean (seen 2026-12-21, katana-test IDE variants). "
                 "Clean log + that screen = streaming/model-load failure "
                 "in the variant, not disc setup; isolate staged build.")
    cl = rep.get("classification") or {}
    if cl:
        L.append("")
        L.append("What happened (plain English):")
        L.append(f"  {cl['plain_english']}")
        L.append(f"  Code: {cl['code']}")
        L.append(f"  Reason: {cl['reason']}")
        L.append(f"  Exit path: {cl['exit_path']}")
        if cl.get("last_ee_activity"):
            e = cl["last_ee_activity"]
            L.append(f"  Last EE activity: {e['kind']} line {e['line']} "
                     f"t={e['t']}s: {e['detail']}")
    lv = rep.get("last_level") or {}
    L.append(f"Last level/map: {lv.get('name') or 'not in log'} "
             f"(source: {lv.get('source')})")
    fw = rep.get("fps_warning")
    if fw:
        L.append(f"FPS: last={fw['last']} min={fw['min']} "
                 f"warning={fw['warning']} -- {fw['note']}")
    for ld in (rep.get("level_loads") or {}).get("loads", []):
        L.append(f"Level load {ld['token']}: {ld['duration_s']}s "
                 f"({ld['end_reason']})")
    if rep.get("fps_graph"):
        fg = rep["fps_graph"]
        L.append(f"FPS graph: {fg['stats']} svg={fg.get('svg')}")
        L.append(fg["ascii_graph"])
    if rep.get("memcard_check"):
        mc = rep["memcard_check"]
        L.append(f"Memory card pristine [{mc['result']}]: "
                 f"{mc.get('detail')}")
    if rep.get("pose_dump"):
        pd = rep["pose_dump"]
        L.append(f"Pose dump {pd['summary']['label']}: "
                 f"{pd['summary']['bone_count']} bones "
                 f"hands={pd['summary']['hands']}")
        if pd.get("compare"):
            L.append(f"Pose compare [{pd['compare']['result']}]: "
                     f"max_delta={pd['compare']['max_delta']} "
                     f"over={pd['compare']['over_threshold']}")
    if rep.get("hang_screenshot"):
        L.append(f"Hang screenshot (game window only): "
                 f"{rep['hang_screenshot']}")
    if rep.get("screenshot"):
        L.append(f"Crash screenshot (game window only): "
                 f"{rep['screenshot']['path']} exists={rep['screenshot']['exists']}")
    if rep.get("retail_compare"):
        L.append(f"Retail compare: {rep['retail_compare']['verdict']} "
                 f"(retail code {rep['retail_compare']['retail_code']})")
    L.append(f"Bisect suggestion: {rep['bisect_suggestion']}")
    if cl and cl.get("last_log_lines"):
        L.append("")
        L.append(f"Last {len(cl['last_log_lines'])} log lines:")
        for e in cl["last_log_lines"]:
            L.append(f"  {e['line']}: {e['text']}")
    L.append("")
    L.append("Timeline (last events):")
    for e in rep["timeline"][-20:]:
        L.append(f"  t={e['t']} line {e['line']} {e['kind']}: {e['detail']}")
    L.append("")
    L.append(f"Injection level: {rep['injection_level']}")
    return "\n".join(L) + "\n"

def write_all(rep, outdir, stem):
    os.makedirs(outdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    paths = {}
    md = "# PS2 error logger report\n\n```\n" + report_txt(rep) + "```\n"
    for ext, text in (("txt", report_txt(rep)), ("md", md),
                      ("json", json.dumps(rep, indent=2, default=str))):
        fn = os.path.join(outdir, f"{stem}-{stamp}.{ext}")
        open(fn, "w", encoding="utf-8").write(text)
        paths[ext] = fn
    return paths

def diff_reports(rep_a, rep_b):
    return dict(
        a=dict(log=rep_a["log"], crash=rep_a["crash"], signature=rep_a["signature"],
               meta=rep_a["meta"]),
        b=dict(log=rep_b["log"], crash=rep_b["crash"], signature=rep_b["signature"],
               meta=rep_b["meta"]),
        same_signature=bool(rep_a["signature"] and
                            rep_a["signature"] == rep_b["signature"]),
        verdict=("SAME crash signature -- same bug in both runs."
                 if rep_a["signature"] and rep_a["signature"] == rep_b["signature"]
                 else "DIFFERENT signatures -- different bug, or one run clean."))

def watch(path, outdir, game, interval, pine_addr=None, shot=False,
          hang_seconds=None, shot_on_hang=False, screenshot_fn=None):
    """Auto-report on first fatal; auto screenshot on hang when the
    log stops growing for hang_seconds (game-window crop only).
    screenshot_fn injectable for synthetic tests."""
    print(f"Watching {path} (game={game}) -- auto-report on first fatal. Ctrl-C stops.")
    seen = None
    last_size, last_growth = None, time.time()
    while True:
        try:
            size = os.path.getsize(path)
            if size != last_size:
                last_size, last_growth = size, time.time()
            elif hang_seconds and time.time() - last_growth >= hang_seconds:
                p, a, rep = full_report(path, game, label="watch-hang")
                rep["hang"] = dict(
                    stall_s=round(time.time() - last_growth, 1),
                    note="Log stopped growing; hang suspect. "
                         "Screen settles it.")
                if shot_on_hang:
                    os.makedirs(outdir, exist_ok=True)
                    sp = os.path.join(outdir, "hang-window.png")
                    fn = screenshot_fn or screenshot_game_window
                    rep["hang_screenshot"] = fn(sp)
                paths = write_all(rep, outdir, "watch-hang")
                print(report_txt(rep))
                print("Hang reports:", paths)
                return 2
            p, a, rep = full_report(path, game, label="watch-auto")
            if (a["crash"] or rep["classification"]["is_error"]) and a["signature"] != seen:
                seen = a["signature"]
                if pine_addr is not None:
                    try:
                        pine = Pine()
                        rep["pine_snapshot"] = pine.snapshot(pine_addr)
                        pine.close()
                    except Exception as e:
                        rep["pine_snapshot"] = dict(error=str(e))
                paths = write_all(rep, outdir, "watch")
                print(report_txt(rep))
                print("Reports:", paths)
                if shot:
                    sp = os.path.join(outdir, "fault-window.png")
                    print("Screenshot:", screenshot_game_window(sp))
                return 2
        except FileNotFoundError:
            pass
        time.sleep(interval)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="*", help="one log, or two for clean-vs-modded diff")
    ap.add_argument("--game", choices=["san-andreas", "manhunt2"], default=None)
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "reports"))
    ap.add_argument("--label", default=None)
    ap.add_argument("--watch", metavar="LOG")
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--pine-snapshot", metavar="ADDR",
                    help="hex EE address to snapshot via PINE on fault/report")
    ap.add_argument("--pine-watch", metavar="ADDR",
                    help="hex EE address to poll as a watchpoint")
    ap.add_argument("--pine-seconds", type=float, default=10.0)
    ap.add_argument("--screenshot-on-fault", action="store_true")
    ap.add_argument("--screenshot-on-hang", action="store_true",
                    help="watch: game-window screenshot when log "
                         "stalls (--hang-seconds)")
    ap.add_argument("--hang-seconds", type=float, default=None,
                    help="watch: log-growth stall = hang")
    ap.add_argument("--pose-dump", metavar="FILE",
                    help="animation pose dump JSON to summarize")
    ap.add_argument("--pose-compare", metavar="FILE",
                    help="second pose dump to compare (bind/idle, "
                         "Danny/Saber)")
    ap.add_argument("--pose-max-delta", type=float, default=0.5)
    ap.add_argument("--fps-graph", metavar="FILE",
                    help="FPS series file -> ASCII+SVG graph")
    ap.add_argument("--memcard", metavar="FILE",
                    help="memory-card file pristine hash check")
    ap.add_argument("--memcard-sha256", metavar="HEX")
    ap.add_argument("--memcard-baseline", metavar="FILE")
    ap.add_argument("--memcard-save-baseline", action="store_true")
    ap.add_argument("--level-loads", action="store_true",
                    help="include/print level-load timings for logs")
    ap.add_argument("--frame-hashes", metavar="FILE",
                    help="file with one frame hash per line; >=3 identical "
                         "consecutive = hang/freeze")
    ap.add_argument("--stall-seconds", type=float, default=None,
                    help="log timestamp gap >= this = hang/no-progress")
    ap.add_argument("--exit-state", default=None,
                    help="caller-observed exit state, e.g. "
                         "returned_to_ps2_browser_osdsys / hung / killed")
    ap.add_argument("--level", default=None,
                    help="last level/map name observed (log often lacks it)")
    ap.add_argument("--fps-series", metavar="FILE",
                    help="one FPS value per line; sustained drop = warning")
    ap.add_argument("--screenshot", metavar="FILE",
                    help="game-window crop captured on crash, attached to report")
    ap.add_argument("--retail-log", metavar="FILE",
                    help="retail-control log for auto-compare")
    ap.add_argument("--tail", type=int, default=40,
                    help="last log lines captured in report")
    ap.add_argument("--ps3-status", action="store_true",
                    help="PS3 mode: one read-only webMAN snapshot "
                         "(temps/state/last game/syscon errors)")
    ap.add_argument("--ps3-monitor", action="store_true",
                    help="PS3 mode: watch a PS2-on-PS3 (netemu) "
                         "session by HTTP silence/XMB-return timing; "
                         "no EE fault exists to read from netemu")
    ap.add_argument("--ps3-host", default="192.168.1.100")
    ap.add_argument("--ps3-fetch-cmd", default=None,
                    help="wrap PS3 GETs via a bridge host, {url} "
                         "placeholder")
    ap.add_argument("--ps3-minutes", type=float, default=30.0)
    ap.add_argument("--ps3-preflight", action="store_true",
                    help="PS3 Cobra/Player-1 preflight checklist")
    ap.add_argument("--ps3-history", action="store_true",
                    help="show PS3 session history")
    ap.add_argument("--ps3-tag", default=None,
                    help="retail|modded tag for PS3 session history")
    ap.add_argument("--player1-confirmed", action="store_true")
    ap.add_argument("--ps3-iso", metavar="FILE", default=None,
                    help="local ISO to SHA-256-verify before PS3 "
                         "launch (with --ps3-preflight, or alone)")
    ap.add_argument("--ps3-iso-sha256", metavar="HEX", default=None,
                    help="expected SHA-256 for --ps3-iso")
    ap.add_argument("--ps3-iso-size", metavar="BYTES", type=int,
                    default=None, help="expected size for --ps3-iso")
    ap.add_argument("--ps3-expect-last-game", metavar="TITLE_OR_PATH",
                    default=None,
                    help="expected PS3 last_game title/path; FAIL "
                         "if a different game is mounted")
    ap.add_argument("--skeleton-audit", metavar="FILE",
                    help="audit a model dump JSON (weights/palette/"
                         "normals/tris/UV/hand centroid/gun attach); "
                         "see skeleton_audit.py dump format")
    ap.add_argument("--skeleton-reference", action="append", default=[],
                    metavar="FILE",
                    help="reference dump for palette compare, e.g. "
                         "Danny and Leo; repeatable")
    args = ap.parse_args(argv)
    if args.skeleton_audit:
        import skeleton_audit
        sargv = [args.skeleton_audit, "--out", args.out]
        for r in args.skeleton_reference:
            sargv += ["--reference", r]
        return skeleton_audit.main(sargv)
    if (args.pose_dump or args.fps_graph or args.memcard) and not (
            args.logs or args.watch):
        import emu_extras
        eargv = ["--out", args.out]
        if args.pose_dump:
            eargv += ["--pose-dump", args.pose_dump,
                      "--pose-max-delta", str(args.pose_max_delta)]
        if args.pose_compare:
            eargv += ["--pose-compare", args.pose_compare]
        if args.fps_graph:
            eargv += ["--fps-graph", args.fps_graph]
        if args.memcard:
            eargv += ["--memcard", args.memcard]
        if args.memcard_sha256:
            eargv += ["--memcard-sha256", args.memcard_sha256]
        if args.memcard_baseline:
            eargv += ["--memcard-baseline", args.memcard_baseline]
        if args.memcard_save_baseline:
            eargv.append("--memcard-save-baseline")
        return emu_extras.main(eargv)
    if args.ps3_status or args.ps3_monitor or args.ps3_preflight \
            or args.ps3_history or args.ps3_iso \
            or args.ps3_expect_last_game:
        import ps3_monitor
        pargv = ["--host", args.ps3_host, "--out", args.out,
                 "--monitor-minutes", str(args.ps3_minutes),
                 "--interval", str(max(args.interval, 2.0))]
        if args.ps3_fetch_cmd:
            pargv += ["--fetch-cmd", args.ps3_fetch_cmd]
        if args.label:
            pargv += ["--label", args.label]
        if args.ps3_tag:
            pargv += ["--tag", args.ps3_tag]
        if args.player1_confirmed:
            pargv.append("--player1-confirmed")
        if args.ps3_iso:
            pargv += ["--iso", args.ps3_iso]
        if args.ps3_iso_sha256:
            pargv += ["--iso-sha256", args.ps3_iso_sha256]
        if args.ps3_iso_size is not None:
            pargv += ["--iso-size", str(args.ps3_iso_size)]
        if args.ps3_expect_last_game:
            pargv += ["--expect-last-game",
                      args.ps3_expect_last_game]
        if args.ps3_status:
            pargv.append("--status")
        if args.ps3_preflight:
            pargv.append("--preflight")
        if args.ps3_history:
            pargv.append("--show-history")
        return ps3_monitor.main(pargv)
    pine_addr = int(args.pine_snapshot, 16) if args.pine_snapshot else None
    if args.pine_watch:
        pine = Pine()
        print("PINE version:", pine.version())
        ring = pine.watchpoint(int(args.pine_watch, 16), args.pine_seconds)
        pine.close()
        print(json.dumps(ring, indent=2))
        return 0
    if args.watch:
        try:
            return watch(args.watch, args.out, args.game, args.interval,
                         pine_addr, args.screenshot_on_fault,
                         hang_seconds=args.hang_seconds or
                         (30.0 if args.screenshot_on_hang else None),
                         shot_on_hang=args.screenshot_on_hang)
        except KeyboardInterrupt:
            print("Watch stopped."); return 0
    if not args.logs:
        ap.print_usage(); return 1
    reps = []
    import emu_extras
    try:
        pose_rep = (emu_extras.pose_report(
            args.pose_dump, args.pose_compare, args.pose_max_delta)
            if args.pose_dump else None)
        fpsg_rep = (emu_extras.fps_graph_report(
            args.fps_graph,
            os.path.join(args.out, "fps-graph.svg"))
            if args.fps_graph else None)
        if args.memcard and args.memcard_save_baseline:
            if not args.memcard_baseline:
                print("--memcard-save-baseline needs "
                      "--memcard-baseline FILE", file=sys.stderr)
                return 1
            json.dump(emu_extras.memcard_snapshot(args.memcard),
                      open(args.memcard_baseline, "w"), indent=2)
            print("memcard baseline saved:", args.memcard_baseline)
        mc_base = (json.load(open(args.memcard_baseline))
                   if args.memcard and args.memcard_baseline
                   and not args.memcard_save_baseline else None)
        mc_rep = (emu_extras.check_memcard(
            args.memcard, args.memcard_sha256, mc_base)
            if args.memcard else None)
    except (OSError, ValueError) as e:
        print(f"emu-extras IO/parse error: {e}", file=sys.stderr)
        return 1
    for path in args.logs:
        if not os.path.isfile(path):
            print(f"ERROR: no such log: {path}", file=sys.stderr); return 1
        fh = ([l.strip() for l in open(args.frame_hashes) if l.strip()]
              if args.frame_hashes else None)
        fps = ([l.strip() for l in open(args.fps_series) if l.strip()]
               if args.fps_series else None)
        shot = args.screenshot
        if args.screenshot_on_fault and not shot:
            shot = os.path.join(args.out, "fault-window.png")
            os.makedirs(args.out, exist_ok=True)
            if not screenshot_game_window(shot):
                shot = None  # non-Windows / no window: honest None
        p, a, rep = full_report(path, args.game, args.label, fh,
                                args.stall_seconds, args.exit_state, args.tail,
                                level=args.level, fps_series=fps,
                                screenshot=shot, pose=pose_rep,
                                fps_graph=fpsg_rep, memcard=mc_rep)
        if args.retail_log:
            rep["retail_compare"] = compare_retail(rep, args.retail_log,
                                                   args.game)
        if pine_addr is not None:
            try:
                pine = Pine(); rep["pine_snapshot"] = pine.snapshot(pine_addr)
                pine.close()
            except Exception as e:
                rep["pine_snapshot"] = dict(error=str(e))
        stem = re.sub(r"[^A-Za-z0-9_.-]+", "_",
                      os.path.splitext(os.path.basename(path))[0])
        paths = write_all(rep, args.out, stem)
        print(report_txt(rep)); print("Reports:", paths)
        reps.append(rep)
    if len(reps) == 2:
        d = diff_reports(reps[0], reps[1])
        print("DIFF:", d["verdict"])
        fn = os.path.join(args.out, "diff-" +
                          datetime.now().strftime("%Y%m%d-%H%M%S") + ".json")
        open(fn, "w").write(json.dumps(d, indent=2, default=str))
        print("Diff report:", fn)
    extra_fail = bool(
        (mc_rep and mc_rep["result"] == "FAIL") or
        (pose_rep and (pose_rep.get("compare") or {}).get(
            "result") == "FAIL") or
        (fpsg_rep and fpsg_rep["stats"]["warning"]))
    if mc_rep and mc_rep["result"] == "IO":
        return 1
    return 2 if extra_fail or any(
        r["crash"] or (r.get("classification") or {}).get("is_error")
        for r in reps) else 0

if __name__ == "__main__":
    sys.exit(main())
