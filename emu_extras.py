#!/usr/bin/env python3
"""Emulator extras for the PS2 error logger (2026-12-21).

- Animation pose dump: summarize/compare pose-dump JSON exported by
  the model pipeline (bind vs idle, Saber vs Danny/Leo). Honest
  limit: PCSX2 log/PINE do not expose a live skeleton, so this
  works on exported dumps, never a live bone read.
    {"label": "saber-idle", "bones": [
        {"name": "root", "position": [0,0,0],
         "rotation": [0,0,0,1]}, ...]}
  Bones may also be a dict {name: {"position": [...], ...}}.
  Rotation is optional (quaternion xyzw or euler xyz, as exported).
- FPS graph: ASCII graph + dependency-free SVG from an FPS series
  file (one value per line, or "t,fps" CSV), with drop stats.
- Memory-card pristine check: streaming SHA-256 + size of a card
  file vs expected hash or a saved baseline JSON, so a test run
  that wrote the card is caught. A game legitimately saving will
  FAIL pristine -- that is the point: know it happened.
- Level-load timer: heuristic segments from level tokens in the
  PCSX2 log to the next level/completion marker. The log often
  carries no level name; segments say so instead of guessing.

Auto screenshot on hang lives in ps2_error_logger.watch (log-growth
stall -> game-window capture). Exit codes: 0 clean / 2 problem /
1 usage-IO. Tools only, no game files.
"""
import argparse, hashlib, json, math, os, re, sys
from datetime import datetime, timezone

# ---------------- animation pose dump ----------------
def load_pose(path):
    data = json.load(open(path, encoding="utf-8"))
    bones = data.get("bones") or data.get("joints") or []
    if isinstance(bones, dict):
        bones = [dict(name=k, **(v or {})) for k, v in bones.items()]
    out = {}
    for b in bones:
        name = b.get("name") or b.get("bone")
        pos = b.get("position") or b.get("pos") or b.get("translation")
        if not name or not pos or len(pos) < 3:
            continue
        out[str(name)] = dict(
            position=[float(x) for x in pos[:3]],
            rotation=([float(x) for x in b["rotation"]]
                      if b.get("rotation") else None))
    if not out:
        raise ValueError(f"no bones with positions in {path}")
    return dict(label=data.get("label") or os.path.basename(path),
                bones=out)

def pose_summary(pose):
    pts = [b["position"] for b in pose["bones"].values()]
    hands = {n: b["position"] for n, b in pose["bones"].items()
             if "hand" in n.lower() or "wrist" in n.lower()}
    return dict(
        label=pose["label"], bone_count=len(pts),
        bbox=dict(min=[min(p[i] for p in pts) for i in range(3)],
                  max=[max(p[i] for p in pts) for i in range(3)]),
        root=(pose["bones"].get("root") or {}).get("position"),
        hands=hands,
        bones={n: b["position"] for n, b in pose["bones"].items()})

def compare_poses(a, b, max_delta=0.5):
    """Per-bone displacement a->b (e.g. bind->idle, Danny->Saber).
    Bones only in one pose are listed, not silently dropped."""
    common = sorted(set(a["bones"]) & set(b["bones"]))
    deltas = {}
    for n in common:
        pa, pb = a["bones"][n]["position"], b["bones"][n]["position"]
        deltas[n] = round(math.dist(pa, pb), 4)
    over = {n: d for n, d in deltas.items() if d > max_delta}
    hand_over = {n: d for n, d in over.items()
                 if "hand" in n.lower() or "wrist" in n.lower()}
    return dict(a=a["label"], b=b["label"], common_bones=len(common),
                only_in_a=sorted(set(a["bones"]) - set(b["bones"])),
                only_in_b=sorted(set(b["bones"]) - set(a["bones"])),
                max_delta=max(deltas.values()) if deltas else None,
                mean_delta=(round(sum(deltas.values()) / len(deltas), 4)
                            if deltas else None),
                threshold=max_delta, over_threshold=over,
                hands_over_threshold=hand_over,
                result="FAIL" if over else "PASS",
                note="Displacement over threshold = pose/skeleton "
                     "mismatch lead (twisted hands, hands-in-body); "
                     "units are the dump's own.")

def pose_report(path, compare_path=None, max_delta=0.5):
    pose = load_pose(path)
    rep = dict(summary=pose_summary(pose), compare=None)
    if compare_path:
        rep["compare"] = compare_poses(pose, load_pose(compare_path),
                                       max_delta)
    return rep

# ---------------- FPS graph ----------------
def load_fps_series(path):
    vals = []
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"[,;\s]+", line)
        try:
            vals.append(float(parts[-1]))
        except ValueError:
            continue  # header/junk line
    if not vals:
        raise ValueError(f"no FPS values in {path}")
    return vals

def fps_stats(vals, drop_below=15.0):
    s = sorted(vals)
    low_run = best_low = 0
    for v in vals:
        low_run = low_run + 1 if v < drop_below else 0
        best_low = max(best_low, low_run)
    return dict(samples=len(vals), min=min(vals), max=max(vals),
                avg=round(sum(vals) / len(vals), 2),
                p1=s[max(0, int(len(s) * 0.01) - 1)],
                last=vals[-1], drop_below=drop_below,
                below_drop=sum(1 for v in vals if v < drop_below),
                longest_low_run=best_low,
                warning=bool(best_low >= 3))

def fps_ascii_graph(vals, width=60, height=10):
    if len(vals) > width:  # bucket-average down to width
        step = len(vals) / width
        vals = [sum(vals[int(i * step):int((i + 1) * step)] or [0]) /
                max(1, len(vals[int(i * step):int((i + 1) * step)]))
                for i in range(width)]
    hi = max(vals) or 1.0
    rows = []
    for r in range(height, 0, -1):
        thresh = hi * r / height
        rows.append(f"{thresh:5.1f}|" + "".join(
            "#" if v >= thresh else " " for v in vals))
    rows.append("     +" + "-" * len(vals))
    return "\n".join(rows)

def fps_svg(vals, path, drop_below=15.0):
    w, h, pad = 720, 240, 36
    hi = max(max(vals), drop_below) * 1.1 or 1.0
    pts = " ".join(
        f"{pad + i * (w - 2 * pad) / max(1, len(vals) - 1):.1f},"
        f"{h - pad - v / hi * (h - 2 * pad):.1f}"
        for i, v in enumerate(vals))
    y_drop = h - pad - drop_below / hi * (h - 2 * pad)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" '
           f'height="{h}"><rect width="100%" height="100%" '
           f'fill="white"/><line x1="{pad}" y1="{y_drop:.1f}" '
           f'x2="{w - pad}" y2="{y_drop:.1f}" stroke="red" '
           f'stroke-dasharray="4"/><text x="{pad}" y="{y_drop - 4:.1f}" '
           f'font-size="11" fill="red">{drop_below} fps</text>'
           f'<polyline fill="none" stroke="steelblue" '
           f'stroke-width="2" points="{pts}"/>'
           f'<text x="{pad}" y="18" font-size="13">FPS '
           f'(min {min(vals)} avg {sum(vals)/len(vals):.1f} '
           f'max {max(vals)})</text></svg>\n')
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    open(path, "w", encoding="utf-8").write(svg)
    return path

def fps_graph_report(path, svg_path=None, drop_below=15.0):
    vals = load_fps_series(path)
    rep = dict(source=path, stats=fps_stats(vals, drop_below),
               ascii_graph=fps_ascii_graph(vals), svg=None)
    if svg_path:
        rep["svg"] = fps_svg(vals, svg_path, drop_below)
    return rep

# ---------------- memory-card pristine check ----------------
def hash_file(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()

def memcard_snapshot(path):
    return dict(path=os.path.basename(path), size=os.path.getsize(path),
                sha256=hash_file(path),
                taken=datetime.now(timezone.utc).isoformat())

def check_memcard(path, expected_sha256=None, baseline=None):
    """Pristine = byte-identical to expected hash/baseline.
    No expected value: record-only PASS with the hash to save."""
    if not os.path.isfile(path):
        return dict(result="IO", path=path, detail="card not found")
    try:
        snap = memcard_snapshot(path)
    except OSError as e:
        return dict(result="IO", path=path, detail=str(e))
    exp, exp_size = (expected_sha256 or "").strip().lower(), None
    if baseline:
        exp = (baseline.get("sha256") or "").lower()
        exp_size = baseline.get("size")
    problems = []
    if exp and snap["sha256"] != exp:
        problems.append(f"sha256 {snap['sha256']} != pristine {exp}")
    if exp_size is not None and snap["size"] != exp_size:
        problems.append(f"size {snap['size']} != pristine {exp_size}")
    return dict(result="FAIL" if problems else "PASS", **snap,
                expected_sha256=exp or None,
                detail="; ".join(problems) + (
                    " -- card was written since baseline (save or "
                    "corruption); restore pristine copy before "
                    "trusting the next test" if problems else "") or
                ("pristine: unchanged" if exp else
                 "recorded; pass this hash/baseline next run"))

# ---------------- level-load timer ----------------
LEVEL_TOKEN = re.compile(r"LEVELS[/\\]([A-Z0-9_]+)|\b(A\d{2}(?:_[A-Z0-9]+)?)\b")
COMPLETE = re.compile(
    r"(load(ing)? (complete|finished|done)|gameplay|VMManager.*Resuming|"
    r"UpdateVSyncRate: Mode Changed)", re.I)
TS = re.compile(r"^\[?\s*(\d+(?:\.\d+)?)\s*\]?")

def level_loads(path):
    """Heuristic load segments: level token -> completion marker,
    next level token, or log end (incomplete). Durations only as
    good as the log timestamps; no token = no invented timing."""
    events, last_t = [], None
    for i, raw in enumerate(open(path, encoding="utf-8",
                                 errors="replace"), 1):
        m = TS.match(raw.strip())
        t = float(m.group(1)) if m else last_t
        if t is not None:
            last_t = t
        lm = LEVEL_TOKEN.search(raw)
        if lm:
            tok = lm.group(1) or lm.group(2)
            if not events or events[-1].get("token") != tok or \
                    events[-1].get("ended"):
                events.append(dict(token=tok, start_line=i, start_t=t,
                                   ended=False))
        elif events and not events[-1]["ended"] and COMPLETE.search(raw):
            events[-1].update(ended=True, end_line=i, end_t=t,
                              end_reason="completion marker")
    loads = []
    for j, e in enumerate(events):
        end_t, end_line, reason = e.get("end_t"), e.get("end_line"), \
            e.get("end_reason")
        if not e["ended"]:
            if j + 1 < len(events):
                end_t = events[j + 1]["start_t"]
                end_line = events[j + 1]["start_line"]
                reason = "next level token"
            else:
                end_t, reason = last_t, "log end (incomplete/hang?)"
        dur = (round(end_t - e["start_t"], 3)
               if end_t is not None and e["start_t"] is not None
               else None)
        loads.append(dict(token=e["token"], start_line=e["start_line"],
                          end_line=end_line, start_t=e["start_t"],
                          end_t=end_t, duration_s=dur, end_reason=reason,
                          complete=bool(e["ended"])))
    return dict(loads=loads,
                note="Heuristic: level token to completion marker/"
                     "next level/log end. No token in log = no "
                     "timing invented; pass --level for the name."
                if loads else
                "No level token in log; load timing not measurable "
                "from this log.")

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pose-dump", metavar="FILE")
    ap.add_argument("--pose-compare", metavar="FILE")
    ap.add_argument("--pose-max-delta", type=float, default=0.5)
    ap.add_argument("--fps-graph", metavar="FILE")
    ap.add_argument("--memcard", metavar="FILE")
    ap.add_argument("--memcard-sha256", metavar="HEX")
    ap.add_argument("--memcard-baseline", metavar="FILE",
                    help="baseline JSON to check against, or to "
                         "write with --memcard-save-baseline")
    ap.add_argument("--memcard-save-baseline", action="store_true")
    ap.add_argument("--level-loads", metavar="LOG")
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "reports"))
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)
    rc = 0
    try:
        if args.pose_dump:
            rep = pose_report(args.pose_dump, args.pose_compare,
                              args.pose_max_delta)
            print(json.dumps(rep, indent=2))
            if rep["compare"] and rep["compare"]["result"] == "FAIL":
                rc = 2
        if args.fps_graph:
            svg = os.path.join(args.out, "fps-graph.svg")
            rep = fps_graph_report(args.fps_graph, svg)
            print(rep["ascii_graph"])
            print(json.dumps(rep["stats"], indent=2), "SVG:", svg)
            if rep["stats"]["warning"]:
                rc = 2
        if args.memcard:
            if args.memcard_save_baseline:
                if not args.memcard_baseline:
                    print("--memcard-save-baseline needs "
                          "--memcard-baseline FILE", file=sys.stderr)
                    return 1
                snap = memcard_snapshot(args.memcard)
                json.dump(snap, open(args.memcard_baseline, "w"),
                          indent=2)
                print("baseline saved:", args.memcard_baseline, snap)
            else:
                base = (json.load(open(args.memcard_baseline))
                        if args.memcard_baseline else None)
                rep = check_memcard(args.memcard, args.memcard_sha256,
                                    base)
                print(json.dumps(rep, indent=2))
                rc = 1 if rep["result"] == "IO" else \
                    2 if rep["result"] == "FAIL" else rc
        if args.level_loads:
            rep = level_loads(args.level_loads)
            for ld in rep["loads"]:
                print(f"{ld['token']}: {ld['duration_s']}s "
                      f"lines {ld['start_line']}-{ld['end_line']} "
                      f"({ld['end_reason']})")
            print(rep["note"])
            if any(not ld["complete"] for ld in rep["loads"]):
                rc = 2
    except (OSError, ValueError, KeyError) as e:
        print(f"IO/parse error: {e}", file=sys.stderr)
        return 1
    if not (args.pose_dump or args.fps_graph or args.memcard
            or args.level_loads):
        ap.print_usage()
        return 1
    return rc

if __name__ == "__main__":
    sys.exit(main())
