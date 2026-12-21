#!/usr/bin/env python3
"""PS3 mode for the PS2 error logger: watch a PS2 copy running on the
PS3 (netemu) from outside, via webMAN MOD's read-only HTTP pages.

What the PS3 actually exposes remotely (verified 2026-12-21 against
Richard's console, wMAN MOD 1.47.50, 4.93 PEX Cobra 8.5):
- GET /cpursx.ps3          CPU/RSX temps, fan %, free MEM + state label
                           (XMB vs in-game), HDD free, firmware/Cobra,
                           uptime clock, power on/off counts.
- GET /dev_hdd0/tmp/wmtmp/last_game.txt
                           path of the last mounted/launched game.
- GET /dev_hdd0/tmp/sm_error.log
                           syscon error log (hardware error codes with
                           dates, e.g. A0802022 HDMI/DVE). NOT game errors.

Honest limits -- read before trusting a verdict:
- There is NO EE fault readout from netemu. No TLB miss, no fault PC,
  no bad address, no register/stack, no game log. Sony's PS2 emulator
  does not expose any of that over the network, and webMAN is a VSH
  plugin: VSH plugins unload in PS2 mode, so during PS2 gameplay the
  console goes SILENT on HTTP. Silence is expected, not a crash.
- So this monitor works by timing and transitions only:
  XMB -> silence (PS2 launched) -> XMB again = session length.
  A very short session suggests the game kicked back out; the
  power-on counter rising across the session means it rebooted
  (recovery suspect). Both are
  labelled heuristics, never proof. Richard's screen settles it.
- PSID/IDPS/MAC appear on the cpursx page; they are scrubbed here and
  never written to any report.
- Read-only: only GETs of status pages. No mount, no popup/notify,
  no restart, nothing visible on the TV.

Run it anywhere that can reach the PS3 on the LAN (e.g. on Neptune),
or from elsewhere with --fetch-cmd wrapping each GET, e.g.:
  --fetch-cmd "ssh neptune curl.exe -s --connect-timeout 6 {url}"

Extras (2026-12-21): session history (JSONL), retail-vs-modded
session compare, temp/fan timeline samples, Cobra/Player-1
preflight checklist (Player 1 is MANUAL -- not readable remotely),
last launched path surfaced everywhere, syscon new-code diff vs a
saved baseline, and an auto plain-English report. All heuristics
stay labelled; none of this reads an EE fault.

Before-launch checks (2026-12-21): ISO hash verify (streaming
SHA-256 + size of a LOCAL ISO file vs expected -- the copy on the
PS3 is not re-hashed over HTTP; a multi-GB GET would be slow and
still only prove the transfer) and last-game check (webMAN
last_game.txt vs the expected title/path, so a stale mount or
wrong game is caught before launch, not after a freeze).

Exit codes match the logger: 0 clean, 2 suspect exit, 1 usage/IO.
Tools only. No game files.
"""
import argparse, hashlib, html, json, os, re, subprocess, sys, time
import urllib.request
from datetime import datetime, timezone

SCRUB = re.compile(r"(PSID|IDPS|MAC Addr)[^A-Z0-9]*[0-9A-Fa-f:]{8,}", re.I)

def fetch(url, fetch_cmd=None, timeout=8):
    if fetch_cmd:
        cmd = fetch_cmd.replace("{url}", url)
        r = subprocess.run(cmd, shell=True, capture_output=True,
                           text=True, timeout=timeout + 20)
        if r.returncode != 0 or not r.stdout:
            raise IOError(f"fetch failed rc={r.returncode}: {url}")
        return r.stdout
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")

def strip_html(s):
    s = re.sub(r"<script.*?</script>", "", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(re.sub(r"\s+", " ", s)).strip()

def parse_cpursx(page):
    """Parse /cpursx.ps3 into a scrubbed status dict."""
    t = strip_html(page)
    t = SCRUB.sub(r"\1 [scrubbed]", t)
    def grab(pat, cast=str):
        m = re.search(pat, t)
        return cast(m.group(1)) if m else None
    mem = re.search(r"MEM:\s*([\d,]+)\s*KB\s*\(([^)]*)\)", t)
    return dict(
        cpu_c=grab(r"CPU:\s*(\d+)\s*°C", int),
        rsx_c=grab(r"RSX:\s*(\d+)\s*°C", int),
        fan_pct=grab(r"FAN:\s*(\d+)%", int),
        mem_kb=int(mem.group(1).replace(",", "")) if mem else None,
        state_label=mem.group(2).strip() if mem else None,
        hdd_free=grab(r"HDD:\s*([\d.]+\s*[GM]B free)"),
        firmware=grab(r"Firmware:\s*([\d.]+ \w+ Cobra [\d.]+)"),
        webman=grab(r"(webMAN [\d.]+[a-z]? MOD)"),
        uptime=grab(r"\b(\d{2}:\d{2}:\d{2})\s+\d+d"),
        power_on=grab(r"([\d,]+) ON", lambda v: int(v.replace(",", ""))),
        power_off=grab(r"([\d,]+) OFF", lambda v: int(v.replace(",", ""))),
    )

def parse_sm_error(text):
    """Newest syscon error entries (hardware codes, not game errors)."""
    entries = re.findall(r"^\d+:\s*([0-9A-Fa-f]{8})\s+(.+)$", text, re.M)
    return [dict(code=c, when=w.strip()) for c, w in entries[:5]]

def status(host, fetch_cmd=None):
    """One read-only snapshot. Raises IOError if PS3 unreachable
    (off, rebooting, in recovery, or in PS2 netemu silence)."""
    base = f"http://{host}"
    st = parse_cpursx(fetch(base + "/cpursx.ps3", fetch_cmd))
    try:
        st["last_game"] = fetch(
            base + "/dev_hdd0/tmp/wmtmp/last_game.txt", fetch_cmd).strip()
    except Exception:
        st["last_game"] = None
    try:
        st["syscon_errors"] = parse_sm_error(
            fetch(base + "/dev_hdd0/tmp/sm_error.log", fetch_cmd))
    except Exception:
        st["syscon_errors"] = []
    st["at_xmb"] = (st.get("state_label") or "").upper() == "XMB"
    st["reachable"] = True
    st["time"] = datetime.now(timezone.utc).isoformat()
    return st

def syscon_diff(before, after):
    """Syscon entries in `after` not in `before` (code+when key).
    Hardware codes only; a new code during a session is a lead,
    not proof the game caused it."""
    seen = {(e.get("code"), e.get("when")) for e in (before or [])}
    return [e for e in (after or [])
            if (e.get("code"), e.get("when")) not in seen]

def temp_summary(samples):
    """samples: [{t,cpu_c,rsx_c,fan_pct,state}] reachable polls only.
    During PS2 netemu silence there are no samples -- timeline has a
    labelled gap, temps inside the session are NOT known."""
    def agg(key):
        vals = [s[key] for s in samples if s.get(key) is not None]
        if not vals:
            return None
        return dict(min=min(vals), max=max(vals),
                    avg=round(sum(vals) / len(vals), 1), n=len(vals))
    return dict(cpu_c=agg("cpu_c"), rsx_c=agg("rsx_c"),
                fan_pct=agg("fan_pct"), samples=len(samples))

def hash_file(path, algo="sha256", chunk=1024 * 1024):
    """Streaming hash; never loads a whole ISO into memory."""
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()

def verify_iso(path, expected_sha256=None, expected_size=None):
    """Verify a local ISO before launch/transfer. Returns dict with
    result PASS/FAIL/IO; expected values optional (hash-only record
    when neither given). Compare is case-insensitive, whitespace
    stripped. This proves the local file, NOT the copy on the PS3
    HDD -- verify that by size/range-read after transfer."""
    if not os.path.isfile(path):
        return dict(result="IO", path=path, detail="file not found")
    try:
        size = os.path.getsize(path)
        digest = hash_file(path)
    except OSError as e:
        return dict(result="IO", path=path, detail=str(e))
    problems = []
    if expected_size is not None and size != int(expected_size):
        problems.append(f"size {size} != expected {int(expected_size)}")
    exp = (expected_sha256 or "").strip().lower()
    if exp and digest.lower() != exp:
        problems.append(f"sha256 {digest} != expected {exp}")
    return dict(result="FAIL" if problems else "PASS", path=path,
                size=size, sha256=digest,
                expected_sha256=exp or None,
                expected_size=(int(expected_size)
                               if expected_size is not None else None),
                detail="; ".join(problems) or
                ("matches expected hash/size" if (exp or
                 expected_size is not None) else
                 "hashed; no expected hash/size given"))

def _norm_game(s):
    return re.sub(r"/+", "/", (s or "").strip().replace("\\", "/")).lower()

def check_last_game(last_game, expected):
    """last_game.txt vs expected title/path. PASS on exact path,
    same basename, or expected appearing in the path (so a bare
    title like 'Manhunt2' works). FAIL = wrong/stale game mounted;
    WARN = nothing recorded yet."""
    if not expected:
        return dict(result="PASS", last_game=last_game,
                    expected=None, detail="no expected game given")
    if not last_game:
        return dict(result="WARN", last_game=None, expected=expected,
                    detail="last_game.txt empty/missing; cannot "
                           "confirm what is mounted")
    lg, ex = _norm_game(last_game), _norm_game(expected)
    ok = lg == ex or os.path.basename(lg) == os.path.basename(ex) \
        or ex in lg
    return dict(result="PASS" if ok else "FAIL", last_game=last_game,
                expected=expected,
                detail=(f"last game matches {expected!r}" if ok else
                        f"last game is {last_game!r}, expected "
                        f"{expected!r} -- wrong/stale mount; do not "
                        f"launch until the right ISO is mounted"))

def preflight(st, player1_confirmed=False, expect_last_game=None,
              iso_check=None):
    """Cobra/Player-1 preflight checklist from one snapshot.
    Player 1 / controller assignment is not exposed by webMAN:
    MANUAL unless caller confirms Richard checked it."""
    checks = []
    def add(name, result, detail):
        checks.append(dict(check=name, result=result, detail=detail))
    add("reachable", "PASS" if st.get("reachable") else "FAIL",
        "webMAN answered" if st.get("reachable") else "no answer")
    add("at_xmb", "PASS" if st.get("at_xmb") else "WARN",
        f"state={st.get('state_label')!r}; launch from XMB")
    fw = st.get("firmware") or ""
    add("cobra", "PASS" if "Cobra" in fw else "FAIL",
        fw or "firmware/Cobra not read; Cobra lands OFF after "
              "recovery -- re-enable before fake-signed/PS2 launch")
    add("player1", "PASS" if player1_confirmed else "MANUAL",
        "caller-confirmed" if player1_confirmed else
        "not readable remotely; Richard: controller on Player 1")
    for key, warn in (("cpu_c", 75), ("rsx_c", 75)):
        v = st.get(key)
        add(key, "WARN" if (v is not None and v >= warn) else "PASS",
            f"{v}C (warn >={warn}C)" if v is not None else "not read")
    add("fan_pct", "PASS" if st.get("fan_pct") is not None else "WARN",
        f"{st.get('fan_pct')}%")
    add("hdd_free", "PASS" if st.get("hdd_free") else "WARN",
        str(st.get("hdd_free")))
    add("last_launched", "PASS" if st.get("last_game") else "WARN",
        str(st.get("last_game")))
    errs = st.get("syscon_errors") or []
    add("syscon_newest", "WARN" if errs else "PASS",
        (f"{errs[0]['code']} {errs[0]['when']} (hardware code; "
         f"diff vs baseline for new ones)") if errs else "none listed")
    lg = check_last_game(st.get("last_game"), expect_last_game) \
        if expect_last_game else None
    if lg:
        add("last_game_expected", lg["result"], lg["detail"])
    if iso_check:
        add("iso_hash", "FAIL" if iso_check["result"] in
            ("FAIL", "IO") else "PASS",
            f"{iso_check.get('path')} size={iso_check.get('size')} "
            f"sha256={iso_check.get('sha256')} -- "
            f"{iso_check.get('detail')} (local file only; PS3 copy "
            f"not re-hashed)")
    overall = ("FAIL" if any(c["result"] == "FAIL" for c in checks)
               else "WARN" if any(c["result"] in ("WARN", "MANUAL")
                                  for c in checks) else "PASS")
    return dict(overall=overall, checks=checks,
                last_game=st.get("last_game"),
                last_game_check=lg, iso_check=iso_check,
                firmware=fw or None, time=st.get("time"))

def append_history(path, rep):
    """Append one session record (JSONL). Scrubbed fields only."""
    rec = {k: rep.get(k) for k in
           ("label", "tag", "host", "verdict", "note", "session_s",
            "last_game", "started", "ended")}
    rec["temp_summary"] = rep.get("temp_summary")
    rec["syscon_new"] = rep.get("syscon_new")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    return rec

def load_history(path):
    if not os.path.isfile(path):
        return []
    out = []
    for line in open(path):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out

def compare_sessions(a, b):
    """Retail (a) vs modded (b) session records/reports. Timing and
    verdict compare only -- no EE fault exists on either side."""
    def side(r):
        ts = r.get("temp_summary") or {}
        return dict(label=r.get("label"), tag=r.get("tag"),
                    verdict=r.get("verdict"),
                    session_s=r.get("session_s"),
                    last_game=r.get("last_game"),
                    cpu_max=(ts.get("cpu_c") or {}).get("max"),
                    rsx_max=(ts.get("rsx_c") or {}).get("max"),
                    syscon_new=len(r.get("syscon_new") or []))
    sa, sb = side(a), side(b)
    notes = []
    if sa["verdict"] != sb["verdict"]:
        notes.append(f"verdict differs: retail={sa['verdict']} "
                     f"modded={sb['verdict']}")
    else:
        notes.append(f"same verdict both sides: {sa['verdict']}")
    if sa["session_s"] is not None and sb["session_s"] is not None:
        notes.append(f"session retail={sa['session_s']}s "
                     f"modded={sb['session_s']}s "
                     f"(delta {round(sb['session_s']-sa['session_s'],1)}s; "
                     f"length alone proves nothing)")
    if sb["syscon_new"] > sa["syscon_new"]:
        notes.append("more new syscon codes on modded side "
                     "(hardware codes, lead only)")
    notes.append("Heuristic compare only; screen + PCSX2 fault "
                 "settle cause.")
    return dict(retail=sa, modded=sb, notes=notes)

def plain_summary(rep):
    v = rep.get("verdict")
    plain = {
        "RETURNED_TO_XMB": "Game session ended and XMB came back; "
                           "looks like a normal quit.",
        "SHORT_SESSION_KICKOUT_SUSPECT": "Game came back to XMB "
            "very fast; kick-out/crash suspect.",
        "REBOOT_DURING_SESSION": "Console rebooted during the "
            "session; recovery suspect -- Cobra back ON + Player 1 "
            "before relaunching.",
        "TIMEOUT_NO_SESSION_END": "No finished session seen in the "
            "window; still running or never launched.",
    }.get(v, str(v))
    bits = [plain]
    if rep.get("last_game"):
        bits.append(f"Last launched: {rep['last_game']}.")
    if rep.get("session_s") is not None:
        bits.append(f"Session length {rep['session_s']}s.")
    if rep.get("syscon_new"):
        bits.append("New syscon hardware codes: " + ", ".join(
            e["code"] for e in rep["syscon_new"]) + ".")
    bits.append("PS3 mode cannot read the in-game error code; "
                "PCSX2 logger gives the exact fault.")
    return " ".join(bits)

def classify_exit(silence_s, session_s, power_before=None,
                  power_after=None):
    """Heuristic only. Returns (code, plain-English note).
    Silence lasts the whole PS2 session (netemu), so silence length
    alone proves nothing; a reboot shows as the power-on counter
    increasing across the session."""
    if (power_before is not None and power_after is not None
            and power_after > power_before):
        return ("REBOOT_DURING_SESSION",
                "Power-on counter increased across the session: the "
                "console rebooted (recovery suspect). Check Cobra "
                "is back ON and Player 1 before relaunching. "
                "Screen settles it.")
    if session_s is not None and session_s < 60:
        return ("SHORT_SESSION_KICKOUT_SUSPECT",
                "PS2 session under 60s before returning to XMB: "
                "kick-out/crash-to-XMB suspect. No EE fault exists "
                "to read from netemu; reproduce in PCSX2 for the "
                "exact fault, or check the screen.")
    return ("RETURNED_TO_XMB",
            "Session ended and XMB is back. Timing looks like a "
            "normal quit; only the screen proves it was clean.")

def monitor(host, minutes, interval, fetch_cmd=None, label=None,
            tag=None):
    """Poll until a PS2 session starts and ends, or minutes elapse.
    tag: 'retail'|'modded'|free text, for history/compare."""
    events, temps, samples, t0 = [], [], [], time.time()
    started = datetime.now(timezone.utc).isoformat()
    state, silence_start, session_start = "unknown", None, None
    power_before, syscon_before, last_game = None, None, None
    while time.time() - t0 < minutes * 60:
        now = time.time()
        try:
            st = status(host, fetch_cmd)
            cur = "xmb" if st["at_xmb"] else "in_game"
            if st["cpu_c"]:
                temps.append((st["cpu_c"], st["rsx_c"]))
            samples.append(dict(t=round(now - t0, 1), state=cur,
                                cpu_c=st.get("cpu_c"),
                                rsx_c=st.get("rsx_c"),
                                fan_pct=st.get("fan_pct")))
            if syscon_before is None:
                syscon_before = st.get("syscon_errors") or []
            if st.get("last_game"):
                last_game = st["last_game"]
        except Exception:
            cur, st = "silent", None
        if cur != state:
            ev = dict(t=round(now - t0, 1), from_state=state, to_state=cur)
            if cur == "silent" and state in ("xmb", "in_game"):
                silence_start = session_start = now
                last = events[-1].get("status") or {}
                power_before = last.get("power_on")
                ev["note"] = ("HTTP silence: PS2 netemu launch (VSH "
                              "plugins unload) or console off/reboot.")
            if cur == "xmb" and state == "silent":
                silence = now - (silence_start or now)
                session = now - (session_start or now)
                code, note = classify_exit(
                    silence, session, power_before,
                    st.get("power_on") if st else None)
                ev.update(silence_s=round(silence, 1),
                          session_s=round(session, 1),
                          verdict=code, note=note, status=st)
                events.append(ev)
                rep = dict(label=label, tag=tag, host=host,
                           events=events, samples=samples,
                           temp_summary=temp_summary(samples),
                           max_temps=max(temps) if temps else None,
                           verdict=code, note=note,
                           session_s=round(session, 1),
                           last_game=(st.get("last_game") if st
                                      else None) or last_game,
                           syscon_before=syscon_before,
                           syscon_after=(st.get("syscon_errors")
                                         if st else []),
                           started=started,
                           ended=datetime.now(timezone.utc).isoformat())
                rep["syscon_new"] = syscon_diff(
                    rep["syscon_before"], rep["syscon_after"])
                rep["plain"] = plain_summary(rep)
                return rep
            if st:
                ev["status"] = {k: st[k] for k in
                                ("cpu_c", "rsx_c", "fan_pct", "state_label",
                                 "last_game", "firmware", "power_on",
                                 "power_off", "uptime") if k in st}
            events.append(ev)
            state = cur
        time.sleep(interval)
    rep = dict(label=label, tag=tag, host=host, events=events,
               samples=samples, temp_summary=temp_summary(samples),
               max_temps=max(temps) if temps else None,
               verdict="TIMEOUT_NO_SESSION_END",
               note="No completed PS2 session observed in window; "
                    "still running, never launched, or still silent.",
               session_s=None, last_game=last_game,
               syscon_before=syscon_before, syscon_after=[],
               syscon_new=[], started=started,
               ended=datetime.now(timezone.utc).isoformat())
    rep["plain"] = plain_summary(rep)
    return rep

def report_txt(rep):
    lines = [f"PS3 monitor report  label={rep.get('label')}  "
             f"tag={rep.get('tag')}  host={rep.get('host')}",
             f"Plain: {rep.get('plain') or plain_summary(rep)}",
             f"Verdict: {rep['verdict']}",
             f"Note: {rep['note']}"]
    if rep.get("last_game"):
        lines.append(f"Last launched: {rep['last_game']}")
    if rep.get("session_s") is not None:
        lines.append(f"Session: {rep['session_s']}s")
    if rep.get("max_temps"):
        lines.append(f"Max temps seen: CPU {rep['max_temps'][0]}C "
                     f"RSX {rep['max_temps'][1]}C")
    ts = rep.get("temp_summary") or {}
    if ts.get("samples"):
        lines.append(f"Temp/fan timeline: {ts['samples']} reachable "
                     f"samples (gap = netemu silence, in-session "
                     f"temps unknown) cpu={ts.get('cpu_c')} "
                     f"rsx={ts.get('rsx_c')} fan={ts.get('fan_pct')}")
        for s in (rep.get("samples") or [])[::max(
                1, len(rep.get("samples") or []) // 20 or 1)]:
            lines.append(f"  +{s['t']}s {s['state']} CPU "
                         f"{s.get('cpu_c')}C RSX {s.get('rsx_c')}C "
                         f"fan {s.get('fan_pct')}%")
    if rep.get("syscon_new"):
        lines.append("New syscon codes vs session start: " + ", ".join(
            f"{e['code']} ({e['when']})" for e in rep["syscon_new"])
            + "  [hardware codes, lead only]")
    lines.append("Events:")
    for e in rep["events"]:
        lines.append(f"  +{e['t']}s {e['from_state']} -> {e['to_state']}"
                     + (f"  {e.get('note','')}" if e.get("note") else ""))
    lines.append("Limits: no EE/TLB/fault readout exists from PS3 "
                 "netemu; timing heuristics only, screen settles it.")
    return "\n".join(lines)

def preflight_txt(pf):
    lines = [f"PS3 preflight: {pf['overall']}  "
             f"firmware={pf.get('firmware')}  "
             f"last_launched={pf.get('last_game')}"]
    for c in pf["checks"]:
        lines.append(f"  [{c['result']}] {c['check']}: {c['detail']}")
    lines.append("Player 1 is MANUAL unless --player1-confirmed: "
                 "webMAN does not expose controller assignment.")
    return "\n".join(lines)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="192.168.1.100",
                    help="PS3 LAN address (default Richard's)")
    ap.add_argument("--fetch-cmd", default=None,
                    help="wrap each GET, {url} placeholder, for "
                         "running off-LAN via a bridge host")
    ap.add_argument("--status", action="store_true",
                    help="one read-only snapshot, then exit")
    ap.add_argument("--preflight", action="store_true",
                    help="Cobra/Player-1 preflight checklist "
                         "(Player 1 MANUAL unless confirmed)")
    ap.add_argument("--player1-confirmed", action="store_true",
                    help="caller confirmed controller on Player 1")
    ap.add_argument("--iso", metavar="FILE",
                    help="local ISO to hash-verify before launch "
                         "(streaming SHA-256; local file only)")
    ap.add_argument("--iso-sha256", metavar="HEX", default=None,
                    help="expected SHA-256 for --iso")
    ap.add_argument("--iso-size", metavar="BYTES", type=int,
                    default=None, help="expected size for --iso")
    ap.add_argument("--expect-last-game", metavar="TITLE_OR_PATH",
                    default=None,
                    help="expected last_game.txt title/path; FAIL "
                         "in preflight if a different game is "
                         "mounted")
    ap.add_argument("--monitor-minutes", type=float, default=30.0)
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--label", default=None)
    ap.add_argument("--tag", default=None,
                    help="retail|modded|free text, for history/compare")
    ap.add_argument("--history-file", default=None,
                    help="session history JSONL (default "
                         "<out>/ps3-history.jsonl)")
    ap.add_argument("--show-history", action="store_true")
    ap.add_argument("--compare", nargs=2, metavar=("RETAIL", "MODDED"),
                    help="compare two session report/history JSON files")
    ap.add_argument("--syscon-baseline", metavar="FILE",
                    help="save current syscon errors as baseline JSON")
    ap.add_argument("--syscon-diff", metavar="BASELINE",
                    help="diff current syscon errors vs baseline file")
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "reports"))
    args = ap.parse_args(argv)
    hist = args.history_file or os.path.join(args.out,
                                             "ps3-history.jsonl")
    iso_check = verify_iso(args.iso, args.iso_sha256, args.iso_size) \
        if args.iso else None
    if (args.iso or args.expect_last_game) and not (
            args.preflight or args.status or args.show_history
            or args.compare or args.syscon_baseline
            or args.syscon_diff):
        # Before-launch check only; do not fall into monitor mode.
        out = dict(iso_check=iso_check)
        rc = 0
        if iso_check:
            print(f"ISO [{iso_check['result']}] {iso_check['path']} "
                  f"size={iso_check.get('size')} "
                  f"sha256={iso_check.get('sha256')} -- "
                  f"{iso_check['detail']}")
            rc = 1 if iso_check["result"] == "IO" else \
                2 if iso_check["result"] == "FAIL" else 0
        if args.expect_last_game:
            try:
                st = status(args.host, args.fetch_cmd)
                lg = check_last_game(st.get("last_game"),
                                     args.expect_last_game)
            except Exception as e:
                lg = dict(result="WARN", last_game=None,
                          expected=args.expect_last_game,
                          detail=f"PS3 unreachable ({e}); last game "
                                 f"not checked")
            out["last_game_check"] = lg
            print(f"Last game [{lg['result']}] {lg['detail']}")
            if lg["result"] == "FAIL":
                rc = 2
            elif lg["result"] == "WARN" and rc == 0:
                rc = 2
        print(json.dumps(out, indent=2))
        return rc
    if args.show_history:
        rows = load_history(hist)
        for r in rows:
            print(f"{r.get('started')} tag={r.get('tag')} "
                  f"label={r.get('label')} verdict={r.get('verdict')} "
                  f"session={r.get('session_s')}s "
                  f"last={r.get('last_game')}")
        print(f"{len(rows)} session(s) in {hist}")
        return 0
    if args.compare:
        try:
            a = json.load(open(args.compare[0]))
            b = json.load(open(args.compare[1]))
        except Exception as e:
            print(f"compare IO error: {e}", file=sys.stderr)
            return 1
        cmp_ = compare_sessions(a, b)
        print(json.dumps(cmp_, indent=2))
        for n in cmp_["notes"]:
            print("-", n)
        return 0 if cmp_["retail"]["verdict"] == \
            cmp_["modded"]["verdict"] else 2
    if args.preflight or args.syscon_baseline or args.syscon_diff:
        try:
            st = status(args.host, args.fetch_cmd)
        except Exception as e:
            print(f"PS3 unreachable ({e}). Off, rebooting, recovery, "
                  f"or PS2 netemu silence.")
            if iso_check:
                print(json.dumps(dict(iso_check=iso_check), indent=2))
            return 2
        if args.syscon_baseline:
            json.dump(st.get("syscon_errors") or [],
                      open(args.syscon_baseline, "w"), indent=2)
            print(f"syscon baseline saved: {args.syscon_baseline} "
                  f"({len(st.get('syscon_errors') or [])} entries)")
            return 0
        if args.syscon_diff:
            try:
                base = json.load(open(args.syscon_diff))
            except Exception as e:
                print(f"baseline IO error: {e}", file=sys.stderr)
                return 1
            new = syscon_diff(base, st.get("syscon_errors") or [])
            print(json.dumps(dict(new_syscon=new,
                                  last_game=st.get("last_game")),
                             indent=2))
            print("New syscon codes are hardware codes, lead only.")
            return 2 if new else 0
        pf = preflight(st, args.player1_confirmed,
                       expect_last_game=args.expect_last_game,
                       iso_check=iso_check)
        print(preflight_txt(pf))
        print(json.dumps(pf, indent=2))
        return 0 if pf["overall"] == "PASS" else 2
    if args.status:
        try:
            st = status(args.host, args.fetch_cmd)
        except Exception as e:
            print(f"PS3 unreachable ({e}). Off, rebooting, recovery, "
                  f"or PS2 netemu silence -- cannot tell which "
                  f"remotely.")
            return 2
        print(json.dumps(st, indent=2))
        return 0
    rep = monitor(args.host, args.monitor_minutes, args.interval,
                  args.fetch_cmd, args.label, tag=args.tag)
    os.makedirs(args.out, exist_ok=True)
    append_history(hist, rep)
    stem = "ps3-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    txt = os.path.join(args.out, stem + ".txt")
    js = os.path.join(args.out, stem + ".json")
    open(txt, "w").write(report_txt(rep) + "\n")
    open(js, "w").write(json.dumps(rep, indent=2, default=str))
    print(report_txt(rep))
    print("Reports:", txt, js)
    return 0 if rep["verdict"] == "RETURNED_TO_XMB" else 2

if __name__ == "__main__":
    sys.exit(main())
