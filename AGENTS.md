# AGENTS.md — mh2-crashlog-tool

Instructions for AI agents working in this repository. Human readers:
see README.md. Agent entry point: llms.txt.

## What this repo is

A single-file Python 3 PCSX2 crash-log analyzer
(`mh2_crashlog.py`) plus a Windows launcher (`Check-CrashLog.bat`).
No dependencies, no build step, no game files.

## Run and verify

```
python mh2_crashlog.py <pcsx2-log>            # exit 0 clean / 2 crash / 1 error
python mh2_crashlog.py <log1> <log2>          # same-bug signature compare
python mh2_crashlog.py --watch <live-log>     # real-time tail, auto-report on fatal
```

Verify changes with synthetic logs in a temp directory (never commit
test logs or reports):

1. Clean log: a few timestamped PCSX2 lines, no faults. Expect
   verdict "NO FATAL ERROR", exit 0.
2. Crash log: lines like
   `[  10.0000] TLB Miss, pc=0x1d2258 addr=0x32545145 [store]` and
   `[  10.1000] cdvdLoadElf(): Unknown device in ELF path 'rom0:OSDSYS'`.
   Expect exit 2, first fault named exactly, signature printed.
3. Compare the crash log against itself: expect "SAME signature".
4. Watch mode: start `--watch` on a growing file, append the crash
   lines, expect an automatic report without restarting the tool.

## Rules

- Never commit: game files, ISOs, BIOS files, memory-card images,
  captured PCSX2 logs, generated `reports/`, or anything containing
  local absolute paths, usernames, IPs, or credentials. Scrub example
  output before adding it to docs.
- Keep it one file with zero third-party dependencies unless the
  owner explicitly asks otherwise.
- Preserve the exit-code contract (0/2/1) and the signature
  definition (first-fault PC + dominant PC + base bad address);
  other tooling and past reports depend on both.
- Fatal vs warning separation matters: non-fatal warnings
  (unformatted card, invalid PVD, unsafe settings, missing BIOS
  module) must never be reported as the crash cause.
- Honesty rule: a log names the exact fault, not root cause, and a
  clean log alone does not prove a crash is fixed. Say what the log
  proves and what remains unproven.
- Keep README.md, llms.txt, and this file in sync when behavior,
  flags, or file layout change. Plain readable text only.
- Discord for the project: https://discord.gg/kxjXMva2NG
  (unosdoppleganger). Related repo:
  https://github.com/richard1222/manhunt-2-mod-patch
