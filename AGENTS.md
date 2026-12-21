# AGENTS.md — mh2-crashlog-tool

Instructions for AI agents working in this repository. Human readers:
see README.md. Agent entry point: llms.txt.

## What this repo is

Python 3 tools, no dependencies, no build step, no game files:

- `mh2_crashlog.py` — PCSX2 crash-log analyzer (base parser,
  signature definition, exit codes 0/2/1) plus `Check-CrashLog.bat`.
- `ps2_error_logger.py` — real-time PCSX2 error logger for
  Manhunt 2 and GTA San Andreas, built on `mh2_crashlog.py`.
  Keep both files together.
- `ps3_monitor.py` — PS3 mode: watch a PS2 copy on PS3 netemu
  from outside via read-only webMAN GETs; wired into
  `ps2_error_logger.py` (`--ps3-*` flags).

## Run and verify

```
python mh2_crashlog.py <pcsx2-log>            # exit 0 clean / 2 crash / 1 error
python mh2_crashlog.py <log1> <log2>          # same-bug signature compare
python ps2_error_logger.py <log> --game manhunt2|san-andreas
python ps2_error_logger.py --watch <live-log> --game manhunt2
python ps2_error_logger.py --ps3-status --ps3-host <ps3-ip>
python ps2_error_logger.py --ps3-preflight --ps3-host <ps3-ip>
python ps2_error_logger.py --ps3-monitor --ps3-tag modded --ps3-host <ps3-ip>
python ps3_monitor.py --compare retail.json modded.json
```

Verify changes with synthetic logs/data in a temp directory (never
commit test logs or reports):

1. Clean log: a few timestamped PCSX2 lines, no faults. Expect
   verdict "NO FATAL ERROR", exit 0.
2. Crash log: lines like
   `[  10.0000] TLB Miss, pc=0x1d2258 addr=0x32545145 [store]` and
   `[  10.1000] cdvdLoadElf(): Unknown device in ELF path 'rom0:OSDSYS'`.
   Expect exit 2, first fault named exactly, signature printed.
3. Compare the crash log against itself: expect "SAME signature".
4. PS3 mode: synthetic status pages / session sequences for
   preflight, history, compare, syscon diff, and verdict
   classification; assert PSID/IDPS/MAC never reach a report.
   Live checks are read-only GETs only.

## Rules

- Never commit: game files, ISOs, BIOS files, memory-card images,
  captured PCSX2 logs, generated `reports/`, or anything containing
  local absolute paths, usernames, IPs, or credentials. Scrub example
  output before adding it to docs. Default PS3 host in code is a
  placeholder; users pass their own with `--ps3-host`/`--host`.
- Zero third-party dependencies unless the owner explicitly asks.
- Preserve the exit-code contract (0/2/1) and the signature
  definition (first-fault PC + dominant PC + base bad address);
  other tooling and past reports depend on both.
- Fatal vs warning separation matters: non-fatal warnings
  (unformatted card, invalid PVD, unsafe settings, missing BIOS
  module) must never be reported as the crash cause.
- Honesty rule: a log names the exact fault, not root cause, and a
  clean log alone does not prove a crash is fixed. Say what the log
  proves and what remains unproven. List unbuilt/untested features
  as unbuilt/untested.
- Injection level: log watcher + PINE EE-memory hook only. No EE
  code injection, no register/PC read, polling watchpoints only.
- PS3 mode honesty: netemu exposes no EE fault (no TLB/PC/bad
  address/registers/game log); webMAN unloads in PS2 mode, so
  session verdicts are timing heuristics, never proof. Player 1
  is manual. Syscon codes are hardware leads, not game errors.
  PS3 status/preflight were tested live read-only on the owner's
  PS3 (2026-12-21); a real PS2 session monitor run is untested.
- PCSX2 test runs: muted, single instance, game-window
  screenshots only, memory card pristine, skip Manhunt intro,
  close cleanly.
- Keep README.md, llms.txt, and this file in sync when behavior,
  flags, or file layout change. Plain readable text only.
- Do not publish/push without Richard's approval.
- Discord for the project: https://discord.gg/kxjXMva2NG
  (unosdoppleganger). Related repo:
  https://github.com/richard1222/manhunt-2-mod-patch
