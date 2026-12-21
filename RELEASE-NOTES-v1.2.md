# mh2-crashlog-tool v1.2 — PS3 mode (PS2 copy on PS3)

Tools only. No game files.

## Added (tested)

- PS3 mode (`ps3_monitor.py`, wired into `ps2_error_logger.py`):
  watch a PS2 copy running on PS3 netemu from outside, via
  read-only webMAN MOD HTTP GETs. Nothing visible on the TV;
  no mount, popup, or restart.
- It works on PS3: tested live read-only on Richard's PS3 on
  2026-12-21 (webMAN MOD 1.47.50, 4.93 PEX Cobra 8.5). Status
  snapshot and preflight passed: XMB state, Cobra 8.5, CPU 60C /
  RSX 62C, fan 35%, HDD free, firmware, uptime, power counts,
  last launched game path, and syscon hardware error log all
  read live. Player 1 is a manual check (webMAN does not expose
  controller assignment).
- Session timing: XMB -> HTTP silence (PS2 launched; webMAN is a
  VSH plugin and unloads in PS2 mode) -> XMB return. Verdicts:
  short session = kick-out suspect, power-on counter rising =
  reboot/recovery suspect, otherwise returned to XMB. Heuristics
  only, labelled as such.
- Extras: session history (`reports/ps3-history.jsonl`,
  retail/modded tags), retail-vs-modded session compare,
  temp/fan timeline from reachable polls, Cobra/Player-1
  preflight checklist, last launched path in every report,
  syscon new-code diff vs a saved baseline, auto plain-English
  summary at the top of each report (txt + JSON).
- PSID/IDPS/MAC are scrubbed from webMAN pages and never stored.
- Exit codes match the logger: 0 clean, 2 suspect/crash, 1 error.

## Tested

- Live read-only on Richard's PS3, 2026-12-21: `--ps3-status`
  and `--ps3-preflight` (values above), syscon baseline save and
  diff-vs-itself clean (exit 0). GETs only; nothing installed or
  changed on the console.
- Synthetic: session state machine, verdict classification,
  identifier scrubbing, syscon diff, temp/fan summary, preflight,
  history append/load, retail-vs-modded compare, plain report.
- Emulator logger unchanged from v1.1 (see RELEASE-NOTES-v1.1.md).

## Not yet tested / limits (not claimed)

- A real PS2 session on the PS3 has not been monitored yet, so
  kick-out/reboot session verdicts are not hardware-proven.
- PS3 netemu exposes no EE fault: no TLB miss, fault PC, bad
  address, registers, or game log over the network. PS3 mode
  tells you that/how a session ended, not why. The exact fault
  still comes from the PCSX2 logger.
- In-session temps are unknown (console is HTTP-silent in PS2
  mode); the timeline labels that gap.
- Syscon codes are hardware leads (e.g. HDMI/DVE), not game
  errors. Player 1 cannot be read remotely.
- No EE code injection, no register/PC read, no hardware
  watchpoints. PINE is memory polling only.
