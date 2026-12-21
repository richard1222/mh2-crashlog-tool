#!/usr/bin/env python3
"""Skeleton/model audit for the PS2 error logger (tools only).

Checks a model dump exported by the build pipeline against itself
and, optionally, reference dumps (e.g. retail Danny and Leo).
This reads exported JSON only -- it does not parse game files,
open ISOs, or read a live skeleton from PCSX2/PS3. The PCSX2 log
and PINE hook expose no bone/weight data, so a dump from the
model tools is the input; without one there is nothing to audit.

Dump format (JSON):
{
  "name": "saber_a07",
  "palette": ["pelvis", "spine", ..., "hand_r", "finger_r1"],
     // or "bones": [{"name": "hand_r", "origin": [x,y,z],
     //               "inverse_bind": [16 numbers]}, ...]
  "verts": [
    {"pos": [x,y,z], "region": "hand_r",
     "weights": [["hand_r", 0.8], ["forearm_r", 0.2]]},
    {"pos": [x,y,z], "indices": [3, 4], "weights": [0.7, 0.3]}
  ],
  "grip": {"hand_r": [x,y,z]}   // optional weapon-attach point
}

Checks (error codes in the report):
- WEIGHT_SUM        weights do not sum to 1.0 (tol 0.01)
- TOO_MANY_BONES    >4 influences (RenderWare skin limit; extras
                    get dropped on export -> twisted verts)
- BAD_WEIGHT        zero/negative weight, duplicate bone
- PALETTE_INDEX     bone index/name not in palette
- PALETTE_MISMATCH  palette differs from a reference (missing /
                    extra / reordered slots vs Danny/Leo)
- UNUSED_BONE       palette slot no vert uses (warning)
- HAND_LEAK         hand/finger vert weighted to spine, clavicle,
                    pelvis, head, or the opposite arm (hands pulled
                    into body / twisted)
- HAND_FOREARM      hand vert dominated by forearm, not hand bone
                    (warning: grip will lag/twist)
- HAND_CENTROID     hand-vert centroid far from hand-bone origin
                    or from the grip point (gun not in hand)
- HAND_SWAP         left hand centroid nearer right hand origin
                    than left (mirrored hands)
- NO_INVERSE_BIND   bone lacks inverse-bind matrix (warning)
- DEGENERATE        zero-length normal / non-finite position
- NORMAL_LEN        normal not unit length
- DEGENERATE_TRI    face with ~zero area / repeated index
- FACE_NORMAL_FLIP  vert normal opposes face normal (inside-out)
- UV_RANGE          uv outside [0,1] (atlas sampling wrong quad)
- UV_DEGENERATE     face uv area ~zero (smeared texture)
- GUN_ATTACH        grip point far from hand centroid/origin
  References: pass Danny and Leo dumps, e.g.
  --reference danny.json --reference leo.json

Exit codes match the logger: 0 clean, 2 errors found, 1 IO/usage.
Warnings alone do not set exit 2.
"""
import argparse, json, math, os, sys
from collections import Counter

TOL = 0.01
MAX_INFLUENCES = 4
CENTROID_MAX = 0.35  # model units; Danny hand-to-grip scale
LEAK_TOKENS = ("spine", "clavicle", "pelvis", "hip", "head",
               "neck", "chest", "root")


def _palette(dump):
    bones = dump.get("bones") or []
    if bones and isinstance(bones[0], dict):
        return [str(b.get("name", i)) for i, b in enumerate(bones)], bones
    pal = dump.get("palette") or dump.get("bones") or []
    return [str(p) for p in pal], []


def _vert_weights(vert, palette):
    """Yield (bone_name, weight); names may be indices or names."""
    w = vert.get("weights") or []
    idx = vert.get("indices")
    if idx is not None:
        for i, wt in zip(idx, w):
            name = palette[i] if isinstance(i, int) and 0 <= i < len(palette) else f"#{i}"
            yield name, float(wt), i
    else:
        for pair in w:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                name, wt = pair
                if isinstance(name, int):
                    yield (palette[name] if 0 <= name < len(palette)
                           else f"#{name}"), float(wt), name
                else:
                    yield str(name), float(wt), None


def _side(name):
    n = name.lower()
    if n.endswith(("_l", "left")) or "_l_" in n or "left" in n:
        return "l"
    if n.endswith(("_r", "right")) or "_r_" in n or "right" in n:
        return "r"
    return None


def _is_hand_region(vert, weights):
    region = str(vert.get("region", "")).lower()
    if "hand" in region or "finger" in region:
        return region
    # fall back: dominant bone is a hand/finger bone
    if weights:
        dom = max(weights, key=lambda t: t[1])[0].lower()
        if "hand" in dom or "finger" in dom:
            return dom
    return None


def audit(dump, references=()):
    palette, bones = _palette(dump)
    pal_set = set(palette)
    verts = dump.get("verts") or dump.get("vertices") or []
    errors, warnings = [], []
    used = Counter()
    hand_pts = {"l": [], "r": []}

    def err(code, msg, vert=None):
        errors.append(dict(code=code, message=msg, vert=vert))

    def warn(code, msg, vert=None):
        warnings.append(dict(code=code, message=msg, vert=vert))

    if not palette:
        err("PALETTE_MISMATCH", "dump has no palette/bones")
    if not verts:
        err("DEGENERATE", "dump has no verts")

    for vi, vert in enumerate(verts):
        pos = vert.get("pos") or vert.get("position") or []
        if len(pos) != 3 or not all(math.isfinite(float(c)) for c in pos):
            err("DEGENERATE", f"vert {vi}: non-finite/short position", vi)
            continue
        nrm = vert.get("normal")
        if nrm is not None and sum(float(c) ** 2 for c in nrm) < 1e-12:
            err("DEGENERATE", f"vert {vi}: zero-length normal", vi)
        weights = list(_vert_weights(vert, palette))
        if not weights:
            err("WEIGHT_SUM", f"vert {vi}: no weights", vi)
            continue
        if len(weights) > MAX_INFLUENCES:
            err("TOO_MANY_BONES",
                f"vert {vi}: {len(weights)} influences > {MAX_INFLUENCES} "
                f"(extras dropped on export)", vi)
        total = sum(w for _, w, _ in weights)
        if abs(total - 1.0) > TOL:
            err("WEIGHT_SUM", f"vert {vi}: weights sum {total:.3f} != 1.0", vi)
        seen = set()
        for name, w, idx in weights:
            used[name] += 1
            if w <= 0:
                err("BAD_WEIGHT", f"vert {vi}: {name} weight {w}", vi)
            if name in seen:
                err("BAD_WEIGHT", f"vert {vi}: duplicate bone {name}", vi)
            seen.add(name)
            if name not in pal_set:
                err("PALETTE_INDEX",
                    f"vert {vi}: bone {name!r} not in palette", vi)
        region = _is_hand_region(vert, weights)
        if region:
            side = _side(region) or _side(
                max(weights, key=lambda t: t[1])[0])
            if side in hand_pts:
                hand_pts[side].append([float(c) for c in pos])
            for name, w, _ in weights:
                low = name.lower()
                if w < 0.05:
                    continue
                if any(t in low for t in LEAK_TOKENS):
                    err("HAND_LEAK",
                        f"vert {vi} ({region}): {w:.2f} weight on {name} "
                        f"-- hand pulled toward torso", vi)
                oside = _side(name)
                if side and oside and oside != side and (
                        "arm" in low or "hand" in low or "finger" in low):
                    err("HAND_LEAK",
                        f"vert {vi} ({region}): {w:.2f} weight on "
                        f"opposite-side {name}", vi)
            dom_name, dom_w, _ = max(weights, key=lambda t: t[1])
            if "forearm" in dom_name.lower() or "lowerarm" in dom_name.lower():
                warn("HAND_FOREARM",
                     f"vert {vi} ({region}): dominated by {dom_name} "
                     f"({dom_w:.2f}), not hand bone", vi)

    for name in palette:
        if not used.get(name):
            warn("UNUSED_BONE", f"palette slot {name!r} unused by any vert")
    for b in bones:
        if isinstance(b, dict) and "inverse_bind" not in b \
                and "inverseBind" not in b:
            warn("NO_INVERSE_BIND",
                 f"bone {b.get('name')!r} has no inverse-bind matrix")

    origins = {}
    for b in bones:
        if isinstance(b, dict) and b.get("origin") is not None:
            origins[str(b.get("name"))] = [float(c) for c in b["origin"]]
    grip = dump.get("grip") or {}
    centroids = {}
    for side, pts in hand_pts.items():
        if pts:
            centroids[side] = [sum(p[i] for p in pts) / len(pts)
                               for i in range(3)]
    for side, cen in centroids.items():
        for label, table in (("hand-bone origin", origins),
                             ("grip point", grip)):
            for key, pt in table.items():
                if "hand" in key.lower() and _side(key) == side:
                    d = math.dist(cen, [float(c) for c in pt])
                    if d > CENTROID_MAX:
                        err("HAND_CENTROID",
                            f"hand_{side} centroid {d:.3f} units from "
                            f"{label} {key} (max {CENTROID_MAX}) -- "
                            f"gun/pickup will not sit in hand")
    if len(centroids) == 2:
        for side, other in (("l", "r"), ("r", "l")):
            own = next((v for k, v in origins.items()
                        if "hand" in k.lower() and _side(k) == side), None)
            oth = next((v for k, v in origins.items()
                        if "hand" in k.lower() and _side(k) == other), None)
            if own and oth and math.dist(centroids[side], oth) < \
                    math.dist(centroids[side], own):
                err("HAND_SWAP",
                    f"hand_{side} centroid nearer hand_{other} origin "
                    f"-- mirrored hands")

    # normals length, UV range
    for vi, vert in enumerate(verts):
        nrm = vert.get("normal")
        if nrm is not None and len(nrm) == 3:
            ln = math.sqrt(sum(float(c) ** 2 for c in nrm))
            if ln > 1e-12 and abs(ln - 1.0) > 0.05:
                warn("NORMAL_LEN", f"vert {vi}: normal length {ln:.3f}", vi)
        uv = vert.get("uv")
        if uv is not None and len(uv) == 2:
            if not all(math.isfinite(float(c)) for c in uv):
                err("UV_RANGE", f"vert {vi}: non-finite uv {uv}", vi)
            elif any(float(c) < -0.001 or float(c) > 1.001 for c in uv):
                warn("UV_RANGE", f"vert {vi}: uv {uv} outside [0,1] "
                                 f"(atlas quadrant risk)", vi)
    # faces: degenerate tris, uv area, flipped normals
    faces = dump.get("faces") or dump.get("tris") or dump.get("triangles") or []
    def _pos(i):
        p = verts[i].get("pos") or verts[i].get("position") or []
        return [float(c) for c in p] if len(p) == 3 else None
    for fi, face in enumerate(faces):
        if not isinstance(face, (list, tuple)) or len(face) != 3:
            err("DEGENERATE_TRI", f"face {fi}: not a triangle {face!r}")
            continue
        if len(set(face)) != 3 or any(
                not isinstance(i, int) or not 0 <= i < len(verts)
                for i in face):
            err("DEGENERATE_TRI", f"face {fi}: bad/repeated indices {face}")
            continue
        a, b, c = (_pos(i) for i in face)
        if None in (a, b, c):
            continue
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        cr = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
        area2 = math.sqrt(sum(x*x for x in cr))
        if area2 < 1e-10:
            err("DEGENERATE_TRI", f"face {fi}: zero-area triangle {face}")
            continue
        uvs = [verts[i].get("uv") for i in face]
        if all(isinstance(t, (list, tuple)) and len(t) == 2 for t in uvs):
            (x1,y1),(x2,y2),(x3,y3) = [(float(t[0]), float(t[1])) for t in uvs]
            if abs((x2-x1)*(y3-y1) - (x3-x1)*(y2-y1)) < 1e-12:
                warn("UV_DEGENERATE", f"face {fi}: zero-area uv triangle")
        fn = [x / area2 for x in cr]
        for i in face:
            nrm = verts[i].get("normal")
            if nrm is not None and len(nrm) == 3:
                dot = sum(float(nrm[k]) * fn[k] for k in range(3))
                if dot < -0.2:
                    warn("FACE_NORMAL_FLIP",
                         f"face {fi} vert {i}: normal opposes face "
                         f"normal (dot {dot:.2f})", i)
                    break
    # gun attach: grip vs hand origin too (centroid checked above)
    for key, pt in grip.items():
        if "hand" not in key.lower():
            continue
        side = _side(key)
        own = next((v for k, v in origins.items()
                    if "hand" in k.lower() and _side(k) == side), None)
        if own is not None:
            d = math.dist([float(c) for c in pt], own)
            if d > CENTROID_MAX:
                err("GUN_ATTACH",
                    f"grip {key} {d:.3f} units from hand-bone origin "
                    f"(max {CENTROID_MAX}) -- gun floats off hand")
    ref_reports = []
    for ref in references:
        rpal, _ = _palette(ref)
        missing = [p for p in rpal if p not in pal_set]
        extra = [p for p in palette if p not in set(rpal)]
        reordered = [i for i, (a, b) in enumerate(zip(palette, rpal))
                     if a != b]
        ref_reports.append(dict(
            reference=ref.get("name", "reference"),
            palette_size=len(rpal), missing=missing, extra=extra,
            reordered_slots=reordered[:20]))
        if missing or extra or reordered:
            err("PALETTE_MISMATCH",
                f"vs {ref.get('name', 'reference')}: missing={missing} "
                f"extra={extra} reordered_slots={reordered[:20]}")

    return dict(
        name=dump.get("name", "model"), verts=len(verts), faces=len(faces),
        palette_size=len(palette),
        hand_verts={s: len(p) for s, p in hand_pts.items()},
        hand_centroids=centroids, references=ref_reports,
        errors=errors, warnings=warnings,
        error_counts=dict(Counter(e["code"] for e in errors)),
        warning_counts=dict(Counter(w["code"] for w in warnings)),
        verdict=("SKELETON ERRORS FOUND" if errors else
                 "SKELETON AUDIT CLEAN (warnings only)" if warnings else
                 "SKELETON AUDIT CLEAN"))


def report_txt(rep):
    lines = [f"Skeleton audit: {rep['name']}  verts={rep['verts']}  "
             f"palette={rep['palette_size']}  faces={rep.get('faces',0)}  "
             f"hand_verts={rep['hand_verts']}",
             f"Verdict: {rep['verdict']}  "
             f"errors={rep['error_counts']}  "
             f"warnings={rep['warning_counts']}"]
    for e in rep["errors"][:60]:
        lines.append(f"  ERROR {e['code']}: {e['message']}")
    if len(rep["errors"]) > 60:
        lines.append(f"  ... +{len(rep['errors']) - 60} more errors (JSON)")
    for w in rep["warnings"][:30]:
        lines.append(f"  warn  {w['code']}: {w['message']}")
    if len(rep["warnings"]) > 30:
        lines.append(f"  ... +{len(rep['warnings']) - 30} more warnings (JSON)")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", help="model dump JSON to audit")
    ap.add_argument("--reference", action="append", default=[],
                    metavar="FILE",
                    help="reference dump (Danny/Leo); repeatable")
    ap.add_argument("--out", default=None, help="write txt/json reports here")
    args = ap.parse_args(argv)
    try:
        dump = json.load(open(args.model, encoding="utf-8"))
        refs = [json.load(open(r, encoding="utf-8"))
                for r in args.reference]
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    rep = audit(dump, refs)
    print(report_txt(rep))
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        stem = os.path.splitext(os.path.basename(args.model))[0]
        open(os.path.join(args.out, f"skeleton-{stem}.txt"), "w",
             encoding="utf-8").write(report_txt(rep) + "\n")
        open(os.path.join(args.out, f"skeleton-{stem}.json"), "w",
             encoding="utf-8").write(json.dumps(rep, indent=2))
        print("Reports:", args.out)
    return 2 if rep["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
