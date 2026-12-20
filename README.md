![Platform](https://img.shields.io/badge/Platform-PCSX2-blue)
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

**[Download mh2-crashlog-tool v1.0 (.zip)](https://github.com/richard1222/mh2-crashlog-tool/releases/download/v1.0/mh2-crashlog-tool-v1.0.zip)**
— contains `mh2_crashlog.py`, `Check-CrashLog.bat`, and this README.
Unzip anywhere, then drag a PCSX2 log onto `Check-CrashLog.bat`
(Windows) or run `python mh2_crashlog.py <log>`. All releases:
https://github.com/richard1222/mh2-crashlog-tool/releases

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
