# PS2 error logger (San Andreas + Manhunt 2, PCSX2)

Real-time error logger for Richard's PS2 mod testing, built on
`mh2_crashlog.py` (github.com/richard1222/mh2-crashlog-tool).
Tools only, no game files.

## Use

```
python ps2_error_logger.py <pcsx2-log> --game san-andreas|manhunt2
python ps2_error_logger.py <clean-log> <modded-log>   # diff
python ps2_error_logger.py --watch <live-log> --game manhunt2
python ps2_error_logger.py --watch <live-log> --game san-andreas --screenshot-on-fault
python ps2_error_logger.py --pine-watch 0x00100008 --pine-seconds 10
python ps2_error_logger.py --ps3-status --ps3-host <your-ps3-ip>
python ps2_error_logger.py --ps3-monitor --label manhunt2-ps3 --ps3-tag modded
python ps2_error_logger.py --ps3-preflight         # Cobra/Player-1 checklist
python ps2_error_logger.py --ps3-preflight --ps3-iso game.iso \
    --ps3-iso-sha256 <hex> --ps3-expect-last-game Manhunt2
python ps2_error_logger.py --ps3-iso game.iso --ps3-iso-sha256 <hex>  # hash only
python ps2_error_logger.py --ps3-history           # session history
python ps3_monitor.py --compare retail.json modded.json
python ps3_monitor.py --syscon-baseline base.json  # save syscon baseline
python ps3_monitor.py --syscon-diff base.json      # new codes vs baseline
python ps2_error_logger.py --pose-dump idle.json --pose-compare bind.json
python ps2_error_logger.py --fps-graph fps.txt     # ASCII + SVG graph
python ps2_error_logger.py --memcard card.ps2 --memcard-baseline base.json
python ps2_error_logger.py --watch live.log --screenshot-on-hang --hang-seconds 30
python ps2_error_logger.py --skeleton-audit saber.json \
    --skeleton-reference danny.json --skeleton-reference leo.json
```

## PS3 mode (PS2 copy on PS3 netemu)

`ps3_monitor.py`, read-only webMAN GETs only (nothing visible on
the TV, no mount/popup/restart). Verified live 2026-12-21 against
Richard's PS3 (wMAN MOD 1.47.50, 4.93 PEX Cobra 8.5) via Neptune.

Can read: CPU/RSX temps, fan %, XMB vs in-game state label, HDD
free, firmware/Cobra, uptime, power on/off counts, last launched
game path, syscon hardware error log (e.g. A0802022 HDMI/DVE --
hardware codes, not game errors). PSID/IDPS/MAC are scrubbed and
never stored.

Cannot read: any EE fault. Netemu exposes no TLB/PC/bad-address/
register/game log, and webMAN (VSH plugin) unloads in PS2 mode, so
the console is HTTP-silent for the whole PS2 session. The monitor
therefore times XMB -> silence -> XMB: short session = kick-out
suspect, power-on counter rising = reboot/recovery suspect, else
returned-to-XMB. Heuristics only; Richard's screen settles it, and
PCSX2 remains the route to the exact fault.

Extras: every monitor run appends to session history
(`reports/ps3-history.jsonl`, tag retail/modded) for
retail-vs-modded compare (verdict/session/temps/new-syscon,
heuristic only); temp/fan timeline samples from reachable polls
(gap = netemu silence, in-session temps unknown); Cobra/Player-1
preflight checklist (Cobra/temps/HDD/last-launched read live,
Player 1 MANUAL -- webMAN does not expose controller assignment);
last launched path in every report; syscon new-code diff vs a
saved baseline (hardware codes, lead only); auto plain-English
summary at the top of each report. Before-launch checks:
ISO hash verify (streaming SHA-256 + size of a local ISO vs
expected; the PS3 copy is not re-hashed over HTTP) and last-game
check (`last_game.txt` vs expected title/path, catching a
wrong/stale mount before launch) -- both fold into preflight or
run standalone. Tested 2026-12-21: synthetic
history/compare/preflight/syscon-diff/timeline pass; live
read-only preflight via Neptune (XMB, Cobra 8.5 PASS, CPU 60C /
RSX 62C / fan 35%, Player 1 MANUAL, newest syscon A0802022
Dec 15), baseline save + diff clean.

Exit codes: 0 clean, 2 crash signature found, 1 usage/IO error.
Reports: plain text + JSON in `reports/` (generated, never commit).

## What it actually does

- Tails the live PCSX2 log and reports the exact first fault
  (PC, bad address, op, time, line), separating first fault from
  cascade PCs and OSDSYS browser fallback.
- Matches known crash signatures from prior testing (Manhunt 2
  vending-chunk TLB walk pc 0x1d2258/0x1d38bc, bad pointer
  0x32545145; San Andreas in-game disc-read error screen note).
- Timeline of last events (ISO open, ELF load/exec, memcard, pad,
  VM pause/resume), clean-vs-modded diff, heuristic bisect-layer
  suggestion (labelled heuristic, not root cause).
- PINE hook: with `EnablePINE = true` in PCSX2.ini (slot 28011),
  reads/writes EE RAM from the host: memory snapshot around an
  address, polling watchpoints, marker writes in test runs.
- Game-window-only screenshot on fault (Windows).
- Emulator extras (`emu_extras.py`): animation pose dump/compare
  (exported pose JSON, per-bone displacement, hands flagged; no
  live skeleton read), FPS graph (ASCII + SVG, drop stats),
  memory-card pristine check (SHA-256 vs hash/baseline; a legit
  save FAILs pristine by design), level-load timer (heuristic
  level-token segments in every report), auto screenshot on hang
  (`--watch --screenshot-on-hang`: log-growth stall -> game-window
  crop + hang report).

## Skeleton/model audit

`skeleton_audit.py` (also `--skeleton-audit` above): audits a model
dump JSON exported by the build pipeline -- weights (sum, >4
influences, duplicates), palette vs reference dumps (Danny, Leo:
missing/extra/reordered slots, unused bones, inverse-bind),
hand verts (spine/clavicle/opposite-arm leak, forearm-dominated,
centroid vs hand-bone origin and grip point, mirrored hands),
gun-attach distance, normals (zero/non-unit/flipped vs face),
degenerate tris, UV range/degenerate-UV tris. Exit 0 clean /
2 errors / 1 IO, txt+JSON report. Dump format is documented in
the module docstring. Honest limit: the PCSX2 log and PINE expose
no bone/weight data, and PS3 netemu exposes nothing -- this audits
exported dumps only, it cannot read Danny's live skeleton.
Synthetic-tested 2026-12-21 (clean 0, broken model 2 with
HAND_LEAK/TOO_MANY_BONES/WEIGHT_SUM/HAND_CENTROID/GUN_ATTACH/
DEGENERATE_TRI/PALETTE_MISMATCH vs both Danny and Leo, IO 1).


## Honest limits

- This is log-watching plus a PINE EE-memory hook. It is NOT EE
  code injection: no exception handler is installed in either
  game, registers/PC cannot be read over PINE, and no game ELF
  is patched. Fault PC/bad address come from the PCSX2 log.
- Watchpoints are polling, not hardware watchpoints.
- A clean log does not prove a build fixed; the scene must load
  and play. San Andreas can show its disc-read error screen with
  a clean emulator log.
- Emulator test runs stay muted (`OutputMuted = true`); verify
  before every launch. System volume/music are never touched.

## Unbuilt ideas (not claimed)

- In-game EE exception-handler injection per title.
- Register/stack capture at fault (needs debugger/EE handler).
- Automatic level-load event names beyond log timeline lines.

Contributors: Saber (Muse) — contributor
