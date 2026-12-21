# AGENTS.md — ps2-error-logger

Agent entry point: llms.txt. Human docs: README.md.

- `ps2_error_logger.py` extends `mh2_crashlog.py` (same parser,
  signature, exit codes 0/2/1). Keep both files together.
- Verify with synthetic clean/fault logs in a temp dir; expect
  exit 0 / 2, exact first fault, known-signature match, diff.
- Never commit game files, ISOs, BIOS, memory cards, captured
  logs, or generated reports. Scrub local paths before sharing.
- Honesty: log watcher + PINE EE-memory hook only. No EE code
  injection, no register/PC read, polling watchpoints only.
  List unbuilt features as unbuilt.
- PCSX2 test runs: muted (`OutputMuted = true`, verify before
  launch), single instance, game-window screenshots only,
  memory card pristine, skip Manhunt intro, close cleanly.
- Do not publish/push without Richard's approval.
