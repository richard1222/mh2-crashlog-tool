# mh2-crashlog-tool v1.3 — skeleton audit, emulator extras, PS3 before-launch checks

Tools only. No game files.

## Added

- Skeleton/model audit (`skeleton_audit.py`, `--skeleton-audit`):
  audits model-dump JSON exported by the build pipeline — weights
  (sum, >4 influences, duplicates), palette vs reference dumps
  (Danny, Leo), hand-vert leaks, hand centroid vs hand-bone/grip,
  gun-attach distance, normals, degenerate tris, UV. Exit 0/2/1.
  Honest limit: exported dumps only; no live skeleton read from
  PCSX2, PINE, or PS3 netemu.
- Emulator extras (`emu_extras.py`): animation pose dump/compare
  (exported JSON), FPS graph (ASCII + SVG), memory-card pristine
  hash check, level-load timer, auto screenshot on hang.
- PS3 before-launch checks: ISO hash verify (local file SHA-256 +
  size; PS3 copy not re-hashed over HTTP) and last-game check vs
  expected, both folded into `--ps3-preflight` or standalone.
  Pass `--ps3-host <your-ps3-ip>`.

## Tested

- Synthetic 2026-12-21: skeleton clean exit 0 / broken exit 2
  (HAND_LEAK, TOO_MANY_BONES, WEIGHT_SUM, HAND_CENTROID,
  GUN_ATTACH, DEGENERATE_TRI, PALETTE_MISMATCH vs Danny and Leo),
  ISO PASS/FAIL/IO, last-game PASS/FAIL/WARN, pose/FPS/memcard/
  level-timer/hang-screenshot, clean-log regression.
- PS3 live read-only testing was v1.2 (see RELEASE-NOTES-v1.2.md);
  a real PS2 session on PS3 has not been monitored yet.

## Limits

- No EE code injection, no register/PC read, polling only.
- PS3 netemu exposes no EE fault; PS3 mode times sessions only.
