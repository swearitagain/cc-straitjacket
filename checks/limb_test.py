"""CCS3 arm and leg intersection test. Pass the export folder and --profile.

Repeat --skin for part2 snapshot files. By default actualSkin is checked against
the matching profile and a bind row is always included. --replay-profile OLD
maps captured old matrices by bone name to a modified mesh, correcting only
the pelvis-origin shift. Optional --swing-deg and --spread-mm apply synthetic
extra arm clearance in the RootPos frame (or Spine2 with --chest-frame).
These are physical units, not game
bodyShape settings. Replay cannot predict new dynamics, IK, or other drivers.

Counts are distinct triangles on each side of a strict surface intersection,
not depth, visible pixels or between-frame guarantees. The original elbow seam
already intersects the enclosed forearm in bind pose. Inspect it separately
from fingers and palms. Positive bind X is anatomical left.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import numpy as np
import intersection as ix


BUCKETS = {
    "sleeve": "am_CCS3_Suit",
    "arm_skin": "am_CCS3_Skin",
    "arm_trim": "am_CCS3_Ornament",
    "torso": "bd_CCS3_Suit",
    "belt": "bd_CCS3_Ornament",
    "pants": "lg_CCS3_Suit",
    "leg_trim": "lg_CCS3_Ornament",
}
PAIRS = (
    ("sleeve", "pants"),
    ("arm_skin", "pants"),
    ("sleeve", "arm_skin"),
    ("sleeve", "torso"),
    ("arm_skin", "torso"),
    ("sleeve", "leg_trim"),
    ("arm_trim", "pants"),
    ("arm_skin", "leg_trim"),
    ("sleeve", "belt"),
    ("arm_trim", "torso"),
    ("arm_trim", "leg_trim"),
    ("torso", "pants"),
)


def crossing(a, b):
    # Cut down the spatial grid before pairing the triangle edges.
    def overlap(one, other):
        return np.flatnonzero(
            ((one.max(1) >= other.min((0, 1))) & (one.min(1) <= other.max((0, 1)))).all(1)
        )

    aa, bb = overlap(a, b), overlap(b, a)
    if not len(aa) or not len(bb):
        return np.empty(0, int), np.empty(0, int)
    i, j = ix.intersections(a[aa], b[bb], cell=0.016)
    return aa[i], bb[j]


def categories(label, v, t, bones, ref):
    centers = v["p"][t].mean(1)
    left = centers[:, 0] >= 0
    names = [b["name"] for b in bones]
    zone = np.full(len(t), label, dtype="U20")
    if label == "sleeve":
        for prefix, mask in (("L_", left), ("R_", ~left)):
            elbow = ref[names.index(prefix + "Forearm"), :3, 3]
            d = ref[names.index(prefix + "Hand"), :3, 3] - elbow
            a = (centers - elbow) @ d / np.dot(d, d)
            zone[mask & (a < 0)] = "upper_sleeve"
            zone[mask & (a >= 0) & (a < 0.6)] = "elbow"
            zone[mask & (a >= 0.6)] = "bell"
    if label in ("arm_skin", "pants"):
        match = ("_Finger", "_Hand") if label == "arm_skin" else ("_Thigh",)
        selected = np.array([any(s in n for s in match) for n in names])
        weight = (selected[v["i"]] * v["w"]).sum(1)[t].mean(1)
        zone[:] = "forearm" if label == "arm_skin" else "pants_other"
        zone[weight >= 0.5] = "hand" if label == "arm_skin" else "thigh"
    dominant = v["i"][np.arange(len(v)), v["w"].argmax(1)]
    return left, zone, np.asarray(names)[dominant[t]]


def simulate(matrices, captured, target, used, swing, spread, chest_frame=False):
    """Optional old-pose replay and rigid UPPERARM branch adjustment."""
    old = [b["name"] for b in captured]
    new = [b["name"] for b in target]
    ref = ix.bind_world(captured)
    delta = ix.bind_world(target)[new.index("Pelvis"), :3, 3] - ref[old.index("Pelvis"), :3, 3]
    indices = np.zeros(len(new), dtype=int)
    for i in used:
        indices[i] = old.index(new[i])
    result = {}
    for part, m in matrices.items():
        w = m @ ref
        axes = w[old.index("RootPos"), :, :3]
        if chest_frame:
            # In this native reference, the Spine2 axes are up, left, forward.
            axes = w[old.index("Spine2"), :, :3] @ np.array([[0, 1, 0], [1, 0, 0], [0, 0, -1]])
        u, _, vt = np.linalg.svd(axes)
        root = u @ vt
        y = m.copy()
        for sign, side in ((1, "L_"), (-1, "R_")):
            top = old.index(side + "UpperArm")
            subtree = np.arange(len(old)) == top
            for i, b in enumerate(captured):
                if b["parent"] >= 0:
                    subtree[i] |= subtree[b["parent"]]
            a = np.radians(sign * swing)
            c, s = np.cos(a), np.sin(a)
            r = root @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ root.T
            pivot = w[top, :, 3]
            y[subtree] = r @ m[subtree]
            y[subtree, :, 3] += pivot - r @ pivot + root[:, 0] * (sign * spread / 1000)
        y[:, :, 3] -= y[:, :, :3] @ delta
        result[part] = y[indices]
    return result


def evaluate(
    meshes, profile, path=None, replay_profile=None, swing=0, spread=0, details=False, chest_frame=False
):
    target = profile["target"]
    bind = ix.bind_world(target)
    mats = {}
    meta = {"snapshot": "bind", "mode": "bind"}
    if path:
        mats, captured, info = ix.load_snapshot(path, replay_profile or profile)
        meta.update(info)
        meta.update(snapshot=str(path), mode="captured", ownerGeneration=ix.read(path)["ownerGeneration"])
        if replay_profile or swing or spread:
            used = set(int(i) for name in BUCKETS.values() for i in np.unique(meshes[name][0]["i"]))
            mats = simulate(mats, captured, target, used, swing, spread, chest_frame)
            meta.update(
                mode="synthetic_replay",
                extra_swing_deg=swing,
                extra_spread_mm=spread,
                basis="Spine2" if chest_frame else "RootPos",
            )
    zones, tris = {}, {}
    for label, key in BUCKETS.items():
        v, t = meshes[key]
        zones[label] = categories(label, v, t, target, bind)
        tris[label] = ix.skin_positions(v, mats.get(key[:2], mats.get("hd")))[t]
    rows = {}

    def summary(name, ids):
        ids = np.unique(ids)
        out = {"unique": len(ids), "regions": dict(Counter(zones[name][1][ids]))}
        if details and len(ids):
            out["dominant_vertex_bones"] = dict(Counter(zones[name][2][ids].ravel()).most_common(8))
        return out

    for a, b in PAIRS:
        i, j = crossing(tris[a], tris[b])
        row = {}
        for sign, side in ((True, "L"), (False, "R")):
            take = zones[a][0][i] == sign
            row[side] = {a: summary(a, i[take]), b: summary(b, j[take])}
        rows[a + "_vs_" + b] = row
    for label in ("sleeve", "arm_skin"):
        left = np.flatnonzero(zones[label][0])
        right = np.flatnonzero(~zones[label][0])
        i, j = crossing(tris[label][left], tris[label][right])
        rows[label + "_vs_" + label] = {
            "L": {label: summary(label, left[i])},
            "R": {label: summary(label, right[j])},
        }
    meta["pairs"] = rows
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("export", type=Path)
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--skin", type=Path, action="append", default=[])
    ap.add_argument("--replay-profile", type=Path)
    ap.add_argument("--swing-deg", type=float, default=0)
    ap.add_argument("--spread-mm", type=float, default=0)
    ap.add_argument("--chest-frame", action="store_true")
    ap.add_argument("--details", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    meshes = ix.load_geometry(args.export)
    profile = ix.read(args.profile)
    old = ix.read(args.replay_profile) if args.replay_profile else None
    results = [
        evaluate(meshes, profile, p, old, args.swing_deg, args.spread_mm, args.details, args.chest_frame)
        for p in (None, *args.skin)
    ]
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=True))
        return
    print("Anatomical L/R. Counts are unique triangles of FIRST mesh, by region, not visibility.")
    for r in results:
        print(Path(r["snapshot"]).name, r["mode"], "parts", r.get("parts_read", []))
        for key, row in r["pairs"].items():
            a, b = key.split("_vs_")
            if args.details or any(x[a]["unique"] for x in row.values()) or (a, b) in PAIRS[:3]:
                print(
                    f"  {key:24}",
                    " ".join(f"{s} {x[a]['unique']} {x[a]['regions']}" for s, x in row.items()),
                )
                if args.details:
                    print("    ", row)


if __name__ == "__main__":
    main()
