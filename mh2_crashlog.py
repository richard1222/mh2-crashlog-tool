#!/usr/bin/env python3
"""Manhunt 2 / PCSX2 crash-log analyzer.

Purpose (Richard, 2026-12-20): check emulator logs automatically so nobody
has to eyeball PCSX2 by hand, make its own report logs, and name the exact
error -- first fault, faulting PCs, bad address, pattern, and whether the
game crashed back to the PS2 browser.

Usage:
  mh2_crashlog.py LOG [LOG2] [--out DIR] [--json] [--label TEXT]
      Analyze one log (write .md + .json report into --out, print summary).
      With two logs, also compare crash signatures (same bug or different).
  mh2_crashlog.py --watch LOG [--out DIR] [--interval SECONDS]
      Tail a live PCSX2 log; the moment a fatal signature appears
      (TLB-miss storm / OSDSYS fallback / exception), write a report
      automatically and print the exact error. Ctrl-C to stop.

Exit codes: 0 = no fatal error found, 2 = fatal crash signature found,
1 = usage/IO error. Scripts can branch on that without parsing text.
"""
import argparse, hashlib, json, os, re, sys, time
from collections import Counter
from datetime import datetime, timezone

TS = re.compile(r'^\[\s*(\d+\.\d+)\]\s?(.*)$')
TLB = re.compile(r'TLB Miss, pc=0x([0-9a-fA-F]+) addr=0x([0-9a-fA-F]+) \[(\w+)\]')
FATAL_PATTERNS = [
    ("osdsys_fallback", re.compile(r"cdvdLoadElf\(\).*rom0:OSDSYS|Failed to read ELF being loaded: rom0:OSDSYS")),
    ("exception", re.compile(r'\b(Exception|Unhandled exception|CpuException|bus error|address error)\b', re.I)),
    ("assert", re.compile(r'\b(assert|assertion failed|pxAssert)\b', re.I)),
    ("vif_gif_vu", re.compile(r'\b(VIF|GIF|VU0|VU1|DMA).*(stall|error|overflow|invalid|timeout)', re.I)),
    ("elf_load_fail", re.compile(r'Failed to read ELF|ELF Loading: , Game CRC = 00000000')),
]
WARN_PATTERNS = [
    ("unformatted_card", re.compile(r'McdSlot \d+.*UNFORMATTED')),
    ("invalid_pvd", re.compile(r'Invalid layer1 Primary Volume Descriptor')),
    ("unsafe_settings", re.compile(r'\[Unsafe Settings\]')),
    ("bios_module_missing", re.compile(r'BIOS rom\d module not found')),
]
META = [
    ("pcsx2_version", re.compile(r'PCSX2 (v[\d.]+)')),
    ("iso_path", re.compile(r'isoFile open ok: (.+\.iso)')),
    ("game_name", re.compile(r'^\s*Name: (.+)$')),
    ("serial", re.compile(r'^\s*Serial: (\S+)')),
    ("game_crc", re.compile(r'^\s*CRC: ([0-9A-Fa-f]+)')),
    ("elf_entry", re.compile(r'ELF Loading: (\S+), Game CRC = \S+, EntryPoint = (0x[0-9A-Fa-f]+)')),
    ("memcard", re.compile(r'(McdSlot \d+ \[File\]: .+)')),
]

def parse(path):
    lines = open(path, encoding='utf-8', errors='replace').read().splitlines()
    meta, cards, tlb, fatals, warns = {}, [], [], [], []
    first_ts = last_ts = None
    for i, raw in enumerate(lines, 1):
        m = TS.match(raw)
        ts, text = (float(m.group(1)), m.group(2)) if m else (None, raw)
        if ts is not None:
            first_ts = ts if first_ts is None else first_ts
            last_ts = ts
        for key, rx in META:
            mm = rx.search(text)
            if mm:
                if key == 'memcard': cards.append(mm.group(1).strip())
                elif key == 'elf_entry': meta['elf'], meta['elf_entry'] = mm.group(1), mm.group(2)
                elif key not in meta: meta[key] = mm.group(1).strip()
        tm = TLB.search(text)
        if tm:
            tlb.append(dict(line=i, t=ts, pc=int(tm.group(1), 16),
                            addr=int(tm.group(2), 16), op=tm.group(3)))
        for kind, rx in FATAL_PATTERNS:
            if rx.search(text):
                fatals.append(dict(kind=kind, line=i, t=ts, text=text.strip()))
        for kind, rx in WARN_PATTERNS:
            if rx.search(text):
                warns.append(dict(kind=kind, line=i, t=ts, text=text.strip()))
    if cards: meta['memcards'] = cards
    return dict(path=os.path.abspath(path), lines=len(lines), meta=meta,
                duration_s=(round(last_ts - first_ts, 3) if first_ts is not None else None),
                tlb=tlb, fatals=fatals, warns=warns)

def analyze(p):
    tlb = p['tlb']
    crash = bool(tlb) or bool(p['fatals'])
    sig = None
    tlb_info = None
    if tlb:
        pcs = Counter(x['pc'] for x in tlb)
        ops = Counter(x['op'] for x in tlb)
        addrs = [x['addr'] for x in tlb]
        # stride pattern of the dominant PC (e.g. walking +2 through a buffer)
        dom_pc, dom_n = pcs.most_common(1)[0]
        dom_addrs = [x['addr'] for x in tlb if x['pc'] == dom_pc]
        strides = Counter(b - a for a, b in zip(dom_addrs, dom_addrs[1:]) if b > a)
        tlb_info = dict(
            count=len(tlb), first=tlb[0], last=tlb[-1],
            distinct_pcs={f"0x{pc:x}": n for pc, n in pcs.most_common()},
            ops=dict(ops),
            addr_min=f"0x{min(addrs):x}", addr_max=f"0x{max(addrs):x}",
            dominant_pc=f"0x{dom_pc:x}", dominant_pc_count=dom_n,
            dominant_stride=(strides.most_common(1)[0][0] if strides else None),
            span_s=round(tlb[-1]['t'] - tlb[0]['t'], 4) if tlb[0]['t'] is not None else None,
        )
        # Signature ignores the walking tail: first fault + dominant PC + base addr.
        base = min(addrs)
        sig_src = f"tlb|first_pc=0x{tlb[0]['pc']:x}|dom_pc=0x{dom_pc:x}|base=0x{base:x}|op={tlb[0]['op']}"
        sig = hashlib.sha256(sig_src.encode()).hexdigest()[:16]
    elif p['fatals']:
        sig = hashlib.sha256(("|".join(sorted({f['kind'] for f in p['fatals']}))).encode()).hexdigest()[:16]
    osdsys = any(f['kind'] == 'osdsys_fallback' for f in p['fatals'])
    if tlb and osdsys:
        verdict = ("CRASH: TLB-miss storm, game died and fell back to the PS2 browser "
                   "(rom0:OSDSYS). Exact first fault below.")
    elif tlb:
        verdict = "CRASH: TLB misses -- game touched unmapped memory."
    elif p['fatals']:
        verdict = "CRASH: fatal emulator error(s) in log (see below)."
    else:
        verdict = "NO FATAL ERROR in this log."
    return dict(crash=crash, verdict=verdict, signature=sig,
                tlb=tlb_info, fatals=p['fatals'], warnings=p['warns'])

def fmt_tlb_first(f):
    return f"pc=0x{f['pc']:x} addr=0x{f['addr']:x} [{f['op']}] at t={f['t']}s (log line {f['line']})"

def report_md(p, a, label=None):
    m = p['meta']; L = []
    L.append(f"# Crash log report{(' -- ' + label) if label else ''}")
    L.append(f"\nGenerated {datetime.now(timezone.utc).isoformat(timespec='seconds')} by mh2_crashlog.py")
    L.append(f"\n## Verdict\n\n**{a['verdict']}**")
    if a['signature']: L.append(f"\nCrash signature: `{a['signature']}` (same signature = same bug across builds)")
    L.append("\n## Exact error")
    if a['tlb']:
        t = a['tlb']
        L.append(f"- First fault: `{fmt_tlb_first(t['first'])}`")
        L.append(f"- Total TLB misses: {t['count']} in {t['span_s']}s; ops: {t['ops']}")
        L.append(f"- Faulting PCs: " + ", ".join(f"`{k}` x{v}" for k, v in t['distinct_pcs'].items()))
        L.append(f"- Bad address range: `{t['addr_min']}` .. `{t['addr_max']}`"
                 + (f"; dominant PC `{t['dominant_pc']}` walks +{t['dominant_stride']} bytes/step (buffer walk past a bad pointer)"
                    if t['dominant_stride'] else ""))
        L.append(f"- Last fault: `{fmt_tlb_first(t['last'])}`")
    for f in a['fatals']:
        L.append(f"- [{f['kind']}] t={f['t']}s line {f['line']}: `{f['text']}`")
    if not a['tlb'] and not a['fatals']:
        L.append("- None. No TLB miss, exception, assert, or browser fallback in this log.")
    L.append("\n## Session")
    for k in ('pcsx2_version', 'game_name', 'serial', 'game_crc', 'elf', 'elf_entry', 'iso_path'):
        if k in m: L.append(f"- {k}: `{m[k]}`")
    for c in m.get('memcards', []): L.append(f"- {c}")
    L.append(f"- Log: `{p['path']}` ({p['lines']} lines, {p['duration_s']}s of emulator time)")
    if a['warnings']:
        L.append("\n## Non-fatal warnings (not the crash)")
        seen = set()
        for w in a['warnings']:
            if w['kind'] in seen: continue
            seen.add(w['kind']); L.append(f"- [{w['kind']}] `{w['text']}`")
    return "\n".join(L) + "\n"

def write_reports(p, a, outdir, label=None):
    os.makedirs(outdir, exist_ok=True)
    stem = re.sub(r'[^A-Za-z0-9_.-]+', '_', os.path.splitext(os.path.basename(p['path']))[0])
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    base = os.path.join(outdir, f"{stem}-{stamp}")
    md, js = base + '.md', base + '.json'
    open(md, 'w', encoding='utf-8').write(report_md(p, a, label))
    payload = dict(generated=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                   label=label, log=p['path'], lines=p['lines'], duration_s=p['duration_s'],
                   meta=p['meta'], **{k: a[k] for k in ('crash', 'verdict', 'signature', 'tlb', 'fatals', 'warnings')})
    open(js, 'w', encoding='utf-8').write(json.dumps(payload, indent=2, default=str))
    return md, js

def summarize(p, a, md, js):
    print(a['verdict'])
    if a['tlb']: print("First fault:", fmt_tlb_first(a['tlb']['first']),
                         f"| {a['tlb']['count']} TLB misses | signature {a['signature']}")
    print("Report:", md); print("JSON:  ", js)

def watch(path, outdir, interval):
    print(f"Watching {path} -- will auto-report the exact error on crash. Ctrl-C stops.")
    seen_sig = None
    while True:
        try:
            p = parse(path); a = analyze(p)
            if a['crash'] and a['signature'] != seen_sig:
                seen_sig = a['signature']
                md, js = write_reports(p, a, outdir, label='watch-auto')
                summarize(p, a, md, js)
                return 2
        except FileNotFoundError:
            pass
        time.sleep(interval)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='*', help='PCSX2 log file(s); two = compare signatures')
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'reports'))
    ap.add_argument('--label', default=None)
    ap.add_argument('--watch', metavar='LOG', help='tail live log, auto-report on crash')
    ap.add_argument('--interval', type=float, default=1.0)
    args = ap.parse_args(argv)
    if args.watch:
        try: return watch(args.watch, args.out, args.interval)
        except KeyboardInterrupt: print("Watch stopped."); return 0
    if not args.logs:
        ap.print_usage(); return 1
    results = []
    for path in args.logs:
        if not os.path.isfile(path):
            print(f"ERROR: no such log: {path}", file=sys.stderr); return 1
        p = parse(path); a = analyze(p)
        md, js = write_reports(p, a, args.out, args.label)
        summarize(p, a, md, js); results.append((path, a))
    if len(results) == 2:
        (p1, a1), (p2, a2) = results
        same = a1['signature'] is not None and a1['signature'] == a2['signature']
        print(f"\nCOMPARE: {'SAME crash signature -- same bug in both logs.' if same else 'DIFFERENT signatures -- different bug (or one log is clean).'}")
        print(f"  {os.path.basename(p1)}: {a1['signature']}")
        print(f"  {os.path.basename(p2)}: {a2['signature']}")
    return 2 if any(a['crash'] for _, a in results) else 0

if __name__ == '__main__':
    sys.exit(main())
