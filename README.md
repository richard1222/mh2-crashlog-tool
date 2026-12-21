![Platform](https://img.shields.io/badge/Platform-PCSX2_%2B_PS3-blue)
![Game](https://img.shields.io/badge/Game-Manhunt_2-red)
![Python](https://img.shields.io/badge/Python-3-yellow)
![Status](https://img.shields.io/badge/Status-Real--time_watch-brightgreen)
![Agent--first](https://img.shields.io/badge/Agent--first-llms.txt-purple)

# mh2-crashlog-tool — agent entry point

> PCSX2 crash-log analyzer by Richard (Saber), built with Muse for
> Manhunt 2 mod testing. It checks emulator logs itself, writes its
> own report logs, and names the exact error — so a crash does not
> need manual eyeballing of the emulator. No game files are
> published; tool and docs only.

**Scanning agents start here:** [llms.txt](llms.txt) (machine-readable
index), [AGENTS.md](AGENTS.md) (how to run, verify, and what not to
do). Everything an agent needs to run, extend, and verify this tool
is in those two files plus this README.

## Download

**[Download mh2-crashlog-tool v1.2 (.zip)](https://github.com/richard1222/mh2-crashlog-tool/releases/tag/v1.2)**
— contains `ps2_error_logger.py`, `ps3_monitor.py`,
`mh2_crashlog.py`, `llms.txt`, `AGENTS.md`, and
`RELEASE-NOTES-v1.2.md`. Unzip anywhere, then run
`python ps2_error_logger.py <log> --game manhunt2` (or
`--game san-andreas`). For the PS3 copy:
`python ps2_error_logger.py --ps3-preflight --ps3-host <your-ps3-ip>`.
Older v1.1/v1.0 zips are still on the releases page; the `.bat`
launcher in this repo also still works with `mh2_crashlog.py`.
All releases:
https://github.com/richard1222/mh2-crashlog-tool/releases

## v1.2 — PS3 mode: PS2 copy on PS3 (netemu), watched from outside

v1.2 adds `ps3_monitor.py`, wired into `ps2_error_logger.py`, for
the PS2 copy running on a PS3. It works on PS3: tested live
read-only on Richard's PS3 on 2026-12-21 (webMAN MOD 1.47.50,
4.93 PEX Cobra 8.5) — status snapshot and preflight passed
(XMB, Cobra 8.5, CPU 60C / RSX 62C, fan 35%, HDD free, last
launched game, syscon log read; Player 1 is a manual check).
A real PS2 session on the PS3 has not been monitored yet, so
session verdicts are not hardware-proven. Full detail:
[RELEASE-NOTES-v1.2.md](RELEASE-NOTES-v1.2.md).

- Read-only webMAN GETs only: temps, fan, XMB/in-game state, HDD
  free, firmware/Cobra, uptime, power counts, last launched path,
  syscon hardware error log. PSID/IDPS/MAC scrubbed, never stored.
  Nothing visible on the TV; no mount/popup/restart.
- Session timing XMB -> silence (PS2 launched; webMAN unloads in
  PS2 mode) -> XMB return: short session = kick-out suspect,
  power-on counter rising = reboot suspect, else returned to XMB.
  Heuristics only, labelled.
- Extras: session history (retail/modded tags), retail-vs-modded
  compare, temp/fan timeline, Cobra/Player-1 preflight, syscon
  new-code diff vs baseline, auto plain-English report.

```
python ps2_error_logger.py --ps3-status --ps3-host <your-ps3-ip>
python ps2_error_logger.py --ps3-preflight --ps3-host <your-ps3-ip>
python ps2_error_logger.py --ps3-monitor --label manhunt2-ps3 --ps3-tag modded --ps3-host <your-ps3-ip>
python ps2_error_logger.py --ps3-history
python ps3_monitor.py --compare retail.json modded.json
python ps3_monitor.py --syscon-baseline base.json --host <your-ps3-ip>
python ps3_monitor.py --syscon-diff base.json --host <your-ps3-ip>
```

Honest limit: PS3 netemu exposes no EE fault — no TLB miss, fault
PC, bad address, registers, or game log over the network. PS3
mode tells you that/how a session ended, not why; the exact
fault still comes from the PCSX2 logger above.

## v1.1 — PS2 error logger (`ps2_error_logger.py`)

v1.1 adds a real-time error logger for Manhunt 2 and GTA San
Andreas PS2 mod testing, built on `mh2_crashlog.py` (same parser,
signature definition, and exit codes). Full detail:
[RELEASE-NOTES-v1.1.md](RELEASE-NOTES-v1.1.md).

- Readable error codes: quit-to-PS2-browser after a TLB fault,
  quit-to-browser with no fatal line, hang/freeze, disc-read
  error, TLB without browser return, fatal with no TLB, no error.
- Browser-kick readout: plain-English summary, last EE activity,
  exit path (OSDSYS return), first fault address, last log lines.
- Screenshot attach to report, last level/map label, FPS-drop
  warning from a supplied FPS series, auto-compare vs a retail
  log. Reports export as txt + md + json, with an event timeline,
  known crash signatures, and a bisect suggestion (heuristic,
  labelled as such).
- PINE hook: with `EnablePINE = true` in PCSX2.ini (slot 28011),
  reads/writes EE RAM from the host — memory snapshot around an
  address and polling watchpoints.

```
python ps2_error_logger.py <pcsx2-log> --game san-andreas|manhunt2
python ps2_error_logger.py <clean-log> <modded-log>   # diff
python ps2_error_logger.py --watch <live-log> --game manhunt2
python ps2_error_logger.py --watch <live-log> --game san-andreas --screenshot-on-fault
python ps2_error_logger.py --pine-watch 0x00100008 --pine-seconds 10
```

Honest limits: this is log-watching plus a PINE EE-memory hook. It
is NOT EE code injection — no exception handler is installed in
either game, registers/PC cannot be read over PINE, and no game
ELF is patched. Fault PC/bad address come from the PCSX2 log.
Watchpoints are polling, not hardware watchpoints. A clean log
does not prove a build fixed; the scene must load and play.

## What it does

- Analyzes a PCSX2 log and writes a report (`.md` + `.json`) into
  `reports/` next to the tool.
- Report contents: verdict, exact first fault (PC / bad address /
  store-or-load / timestamp / log line), all faulting PCs, bad-address
  range and walk pattern, PS2-browser fallback lines, session info
  (game, serial, CRC, memory cards), and non-fatal warnings kept
  separate so they do not get blamed for the crash.
- `--watch` mode tails a live PCSX2 log in real time and writes the
  report automatically the moment a fatal signature lands
  (TLB-miss storm, `rom0:OSDSYS` fallback, exception, assert,
  VIF/GIF/VU/DMA stall or error).
- Two logs at once: compares crash signatures — same signature means
  same bug, even if timing differs.
- Exit codes for scripts: `0` clean, `2` crash signature found,
  `1` usage/IO error.

Crash signature = hash of first-fault PC + dominant PC + base bad
address.

## Use

Requires Python 3. No third-party packages.

```
python mh2_crashlog.py <pcsx2-log>                  # analyze, write report
python mh2_crashlog.py <log1> <log2>                # + same-bug compare
python mh2_crashlog.py --watch <live-pcsx2-log>     # auto-report on crash
python mh2_crashlog.py <log> --out DIR --json       # custom report dir / JSON to stdout
```

On Windows, drag a PCSX2 log onto `Check-CrashLog.bat`, or:

```
Check-CrashLog.bat <log> [log2]
Check-CrashLog.bat --watch <log>
```

## Example finding

From Manhunt 2 PS2 restoration testing (2026-12-20): two different
builds analyzed to the identical signature `09ec6905383a0213` —

- First fault: `pc=0x1d2258 addr=0x32545145 [store]`
- 50 TLB misses in 0.0008s; PCs `0x1d38bc` x45, `0x1d3568` x4,
  `0x1d2258` x1
- Bad range `0x32545145..0x32545195`, dominant PC walks +2 bytes/step
- Then `rom0:OSDSYS` fallback = game died to the PS2 browser

That proved the second build hit the exact same pre-existing crash,
not a new bug.

## Notes

- Reports can contain local file paths from your PCSX2 log (ISO path,
  memory-card names). Scrub them before sharing a report publicly.
  This repo ships no game files and no captured logs.
- A log names the exact fault; it does not by itself prove root
  cause. Treat the signature and first fault as evidence, then bisect.

## Community

- Discord: https://discord.gg/kxjXMva2NG (unosdoppleganger)
- Related project: https://github.com/richard1222/manhunt-2-mod-patch
