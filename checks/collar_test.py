"""Read-only face vs high collar intersection test.

Use --profile with the export's bind skeleton. --skin is repeatable and
expects a part 2 FinalSkinReadback. To replay the OLD captures on a modified
mesh, add --replay-profile pointing to the OLD profile. This maps head/neck/
upper torso matrices to the new bind and checks that a common translation is
sufficient. It does not simulate a new game session. --stress adds synthetic
head and neck rotations. Counts are unique face triangles per material.
"""

from __future__ import annotations
import argparse
import json
from pathlib import Path

import numpy as np
from intersection import read, load_geometry, load_snapshot, bind_world, skin_positions, intersections


def rotation(axis, deg, pivot):
    a = np.radians(deg)
    i, j = (axis + 1) % 3, (axis + 2) % 3
    r = np.eye(4)
    r[i, i] = r[j, j] = np.cos(a)
    r[i, j] = -np.sin(a)
    r[j, i] = np.sin(a)
    r[:3, 3] = pivot - r[:3, :3] @ pivot
    return r


def stress_matrix(bind, ids, yaw, pitch, roll=0):
    """Combined rotations in the bind frame, +Y up, -Z forward."""

    def around(name, weight):
        pivot = bind[ids[name], :3, 3]
        return (
            rotation(1, yaw * weight, pivot)
            @ rotation(0, -pitch * weight, pivot)
            @ rotation(2, roll * weight, pivot)
        )

    neck = around("Neck", 0.32)
    head = neck @ around("Head", 0.68)
    a = np.repeat(np.eye(4)[None, :3], len(bind), axis=0)
    a[ids["Neck"]], a[ids["Head"]] = neck[:3], head[:3]
    return {"hd": a, "bd": a}


def collar_meshes(meshes, bind, ids):
    hy = bind[ids["Head"], 1, 3]
    keys = ["hd_CCS3_Face", "bd_CCS3_Suit", "bd_CCS3_Ornament"]
    result = {}
    for name in keys:
        v, t = meshes[name]
        if name.startswith("bd"):
            t = t[v["p"][t, 1].max(axis=1) > hy - 0.100]
        used, inverse = np.unique(t.ravel(), return_inverse=True)
        result[name] = (v[used], inverse.reshape(-1, 3))
    return result


def replay(matrices, old, new, meshes):
    """Only for a common bind translation of the measured upper-body bones."""
    old_bind, new_bind = bind_world(old["target"]), bind_world(new["target"])
    idx = {b["name"]: i for i, b in enumerate(old["target"])}
    needed = {int(i) for v, _ in meshes.values() for i in np.unique(v["i"][v["w"] > 0])}
    corrections = {}
    for i in sorted(needed):
        name = new["target"][i]["name"]
        src = idx[name]
        corrections[i] = (src, old_bind[src] @ np.linalg.inv(new_bind[i]))
    common = next(iter(corrections.values()))[1]
    if not np.allclose(common[:3, :3], np.eye(3), atol=1e-5) or any(
        not np.allclose(c, common, atol=1e-5) for _, c in corrections.values()
    ):
        raise ValueError(
            "Bind offsets differ across sampled bones. Use actual matrices from the new model."
        )
    dst = {}
    for part, skin in matrices.items():
        m = np.zeros((len(new_bind), 3, 4))
        for i, (source, correction) in corrections.items():
            m[i] = skin[source] @ correction
        dst[part] = m
    return dst, (-common[:3, 3] * 1000).round(4).tolist()


def check(meshes, head, matrices):
    fv, ft = meshes["hd_CCS3_Face"]
    face_tri = skin_positions(fv, matrices.get("hd"))[ft]
    # The mouth ROI is a geometric approximation, not a segmented lip label.
    rp = fv["p"][ft].mean(axis=1) - head
    near_mouth = (abs(rp[:, 0]) < 0.017) & (abs(rp[:, 1]) < 0.007) & (rp[:, 2] < -0.0624)
    groups = {}
    all_hits = []
    for key in ["bd_CCS3_Suit", "bd_CCS3_Ornament"]:
        v, t = meshes[key]
        collar_tri = skin_positions(v, matrices.get("bd", matrices.get("hd")))[t]
        left, right = intersections(face_tri, collar_tri)
        ids = np.unique(left)
        groups[key] = dict(
            face=int(len(ids)), collar=int(len(np.unique(right))), mouth_region=int(near_mouth[ids].sum())
        )
        all_hits.append(ids)
    total = np.unique(np.concatenate(all_hits))
    return dict(face=int(len(total)), mouth_region=int(near_mouth[total].sum()), materials=groups)


def audit(export, profile, skins=(), replay_profile=None, stress=False):
    bind = bind_world(profile["target"])
    idx = {b["name"]: i for i, b in enumerate(profile["target"])}
    head = bind[idx["Head"], :3, 3]
    meshes = collar_meshes(load_geometry(Path(export)), bind, idx)
    ov, ot = meshes["bd_CCS3_Ornament"]
    ring = ov["p"][ot]
    lengths = np.linalg.norm(ring - np.roll(ring, 1, axis=1), axis=2).max(axis=1)
    result = dict(
        export=str(export),
        head_bind_mm=(1000 * head).round(3).tolist(),
        ornament_long_triangles=int((lengths > 0.030).sum()),
        ornament_max_edge_mm=round(float(lengths.max(initial=0) * 1000), 3),
        bind=check(meshes, head, {}),
        frames=[],
        stress=[],
    )
    for path in skins:
        m, _, meta = load_snapshot(Path(path), replay_profile or profile)
        meta["source_file"] = Path(path).name
        if replay_profile:
            m, meta["replayed_bind_offset_mm"] = replay(m, replay_profile, profile, meshes)
        result["frames"].append(dict(meta, **check(meshes, head, m)))
    if stress:
        for pitch in (0, 10, 20, 25, 30):
            for yaw in (-40, -25, 0, 25, 40):
                m = stress_matrix(bind, idx, yaw, pitch)
                result["stress"].append(dict(pitch=pitch, yaw=yaw, **check(meshes, head, m)))
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("export", type=Path)
    ap.add_argument("--profile", required=True, type=Path)
    ap.add_argument("--skin", action="append", default=[], type=Path)
    ap.add_argument("--replay-profile", type=Path)
    ap.add_argument("--stress", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    out = audit(
        a.export, read(a.profile), a.skin, read(a.replay_profile) if a.replay_profile else None, a.stress
    )
    if a.json:
        print(json.dumps(out, indent=2, ensure_ascii=True))
        return
    print(
        "head bind (mm)",
        out["head_bind_mm"],
        "ornament triangles with edge >30 mm",
        out["ornament_long_triangles"],
        "max (mm)",
        out["ornament_max_edge_mm"],
    )
    print("bind", out["bind"])
    for r in out["frames"]:
        source = "old matrices replayed" if "replayed_bind_offset_mm" in r else "recorded matrices"
        print(
            source,
            r["source_file"],
            "bind max err",
            r["max_bind_error"],
            "unique face",
            r["face"],
            "mouth ROI",
            r["mouth_region"],
            r["materials"],
        )
    if out["stress"]:
        failed = [r for r in out["stress"] if r["face"]]
        print(f"Synthetic samples with intersections: {len(failed)}/{len(out['stress'])}")
        for r in failed:
            print("pitch", r["pitch"], "yaw", r["yaw"], "face", r["face"], "mouth ROI", r["mouth_region"])


if __name__ == "__main__":
    main()
