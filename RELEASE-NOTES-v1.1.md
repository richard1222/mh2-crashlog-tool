# mh2-crashlog-tool v1.1 — PS2 error logger upgrade

Tools only. No game files.

## Added (tested)
- Readable error codes: quit-to-PS2-browser after TLB fault,
  quit-to-browser with no fatal line, hang/freeze (repeated frame
  hashes or log stall), disc-read error, TLB without browser return,
  fatal with no TLB, no error in log.
- Browser-kick readout: plain-English summary, last EE activity,
  exit path (OSDSYS return), first fault address, last log lines.
- Screenshot attach to report, last level/map label, FPS-drop
  warning from a supplied FPS series, auto-compare vs a retail log.
- Report export: txt + md + json. Timeline, known signatures,
  bisect suggestion (heuristic, labelled).
- Exit codes: 2 error found, 0 clean, 1 usage/IO.

## Tested against
- Stage51 quit->Relive->Safe House crash log: code
  QUIT_TO_BROWSER_AFTER_TLB_FAULT, first fault pc=0x2c87b8
  addr=0x49, signature 763ce1f444501b2a.
- Stage54 same-path crash log: identical signature.
- Synthetic disc-read, hang, no-fatal browser, clean logs.

## Untested / limits (not claimed)
- PINE live snapshot/watchpoint on hardware, Windows
  screenshot-on-fault capture live, watch-mode stall trigger live,
  retail compare against a real retail log.
- No EE code injection, no register/PC read, no hardware
  watchpoints. PINE is memory polling only.
- Hang detection needs caller-supplied frame hashes or log stall.
- Level name is usually caller-supplied; PCSX2 log often lacks it.
