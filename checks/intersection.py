"""Read-only CC hair check for the *_geom.bin intermediate meshes.

Run with Blender's Python (NumPy). Each count is a number of distinct hair
triangles cut by another mesh. Crossings are strict, bidirectional open segment
versus open triangle tests, excluding touching and coplanar overlaps. Counts
are not penetration depths, pixel coverage, or a guarantee between snapshots.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import numpy as np

VERTEX = np.dtype(
    [
        ("p", "<3f4"),
        ("normal", "<3f4"),
        ("tangent", "<4f4"),
        ("uv", "<4f4"),
        ("color", "4u1"),
        ("i", "4u1"),
        ("w", "<4f4"),
    ]
)
PARTS = ("hd", "bd", "am", "lg")
ZONES = ("rear", "side", "bangs", "crown")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load_geometry(export):
    """Return material -> (vertices, triangle indices), using exported order."""
    meshes = {}
    for part in PARTS:
        spec = read(export / (part + "_spec.json"))
        buf = (export / (part + "_geom.bin")).read_bytes()
        off = 0
        for chunk in spec["meshes"]:
            name = spec["materials"][chunk["material_index"]]["name"]
            key = part + "_" + name
            if key in meshes:
                raise ValueError(f"Duplicate material bucket: {key}")
            nv, ni = chunk["vert_count"], chunk["idx_count"]
            a = np.frombuffer(buf, dtype=VERTEX, offset=off, count=nv)
            off += VERTEX.itemsize * nv
            f = np.frombuffer(buf, dtype="<u4", offset=off, count=ni).reshape(-1, 3)
            off += 4 * ni
            if f.max() >= nv or not np.isfinite(a["p"]).all():
                raise ValueError(f"Bad geometry: {key}")
            if np.any(abs(a["w"].sum(axis=1) - 1) > 1e-4) or (a["w"] < 0).any():
                raise ValueError(f"Bad skin weights: {key}")
            meshes[key] = a, f
        if off != len(buf):
            raise ValueError(f"{part} has {len(buf) - off} unexpected bytes")
    return meshes


def bind_world(bones):
    worlds = []
    for i, bone in enumerate(bones):
        q = np.array(bone["rotation"], dtype=float)
        x, y, z, w = q / np.linalg.norm(q)
        r = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
            ]
        )
        local = np.eye(4)
        local[:3, :3] = r * np.asarray(bone.get("scale", [1, 1, 1]))
        local[:3, 3] = bone["translation"]
        parent = bone["parent"]
        if not -1 <= parent < i:
            raise ValueError(f"Not a topological bone order at {i}")
        worlds.append(local if parent == -1 else worlds[parent] @ local)
    return np.array(worlds)


def load_snapshot(path, profile):
    """Load all available matching part matrices. Reuse part 2 if a sibling is missing."""
    matrices, errors = {}, {}
    first = read(path)
    if first["part"] != 2:
        raise ValueError("Use a part2 snapshot for --skin")
    if profile and profile.get("skinIds") and first["skin"] not in profile["skinIds"]:
        raise ValueError("Snapshot skin ID not registered in this profile")
    bones = profile["target"] if profile else first["bones"]
    order = [(b["name"], b["parent"]) for b in bones]
    bind = bind_world(bones) if profile else None
    for p, part in enumerate(PARTS, 2):
        candidate = path.with_name(re.sub(r"part2(?=-)", f"part{p}", path.name))
        if p != 2 and (candidate == path or not candidate.is_file()):
            continue
        data = first if p == 2 else read(candidate)
        if data["part"] != p or any(
            data.get(k) != first.get(k)
            for k in ("pid", "skin", "frame", "ownerGeneration", "profile", "captureRequest")
        ):
            raise ValueError(f"Inconsistent snapshots: {candidate.name}")
        if data["matrixLayout"] != "rows3x4_translationW":
            raise ValueError(f"Unknown matrix layout in {candidate.name}")
        if [(b["name"], b["parent"]) for b in data["bones"]] != order:
            raise ValueError(f"Bone order or parent mismatch in {candidate.name}")
        m = np.array([b["actualSkin"] for b in data["bones"]], float).reshape(-1, 3, 4)
        if not np.isfinite(m).all():
            raise ValueError("Nonfinite actualSkin")
        if bind is not None:
            after = np.array([b["worldAfter"] for b in data["bones"]], float).reshape(-1, 3, 4)
            err = float(np.max(abs(m @ bind - after)))
            if not np.isfinite(err) or err > 5e-4:
                raise ValueError(
                    f"actualSkin @ bindWorld != worldAfter in {candidate.name}, max error {err:.7g}"
                )
            errors[part] = err
        matrices[part] = m
    info = {k: first.get(k) for k in ("pid", "skin", "frame", "bodyEnabled", "stage")}
    info["parts_read"] = list(matrices)
    info["using_hd_for"] = [p for p in PARTS if p not in matrices]
    info["max_bind_error"] = max(errors.values()) if errors else None
    info["max_matrix_delta_vs_hd"] = max(float(np.max(abs(m - matrices["hd"]))) for m in matrices.values())
    return matrices, bones, info


def skin_positions(vertices, matrix):
    points = vertices["p"].astype(float)
    if matrix is None:
        return points
    weights = vertices["w"].astype(float)
    weights /= weights.sum(axis=1, keepdims=True)
    transforms = np.einsum("ni,nijk->njk", weights, matrix[vertices["i"]])
    return np.einsum("nij,nj->ni", transforms[:, :, :3], points) + transforms[:, :, 3]


def grid_keys(lo, hi, cell):
    """All grid cells touched by each triangle's AABB. Coordinates are in metres."""
    a = np.floor(lo / cell).astype(np.int64)
    r = np.floor(hi / cell).astype(np.int64) - a + 1
    if np.max(abs(a)) >= 10**5 or r.prod(axis=1).sum() > 10**7:
        raise ValueError(
            "Unexpected model bounds or a stretched triangle; inspect the snapshot before continuing"
        )
    counts = r.prod(axis=1)
    ii = np.repeat(np.arange(len(a)), counts)
    jj = np.arange(len(ii)) - np.repeat(counts.cumsum() - counts, counts)
    coords = a[ii] + np.c_[jj % r[ii, 0], (jj // r[ii, 0]) % r[ii, 1], jj // (r[ii, 0] * r[ii, 1])]
    return coords @ np.array([1, 10**6, 10**12], np.int64), ii


def cuts(edges, faces):
    """Moller-Trumbore segment vs triangle, both orientations."""
    origin = edges[:, 0]
    direction = edges[:, 1] - origin
    e1 = faces[:, 1] - faces[:, 0]
    e2 = faces[:, 2] - faces[:, 0]
    h = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, h)
    valid = abs(det) > 1e-13
    inv = np.divide(1.0, det, out=np.zeros_like(det), where=valid)
    s = origin - faces[:, 0]
    q = np.cross(s, e1)
    u = np.einsum("ij,ij->i", s, h) * inv
    v = np.einsum("ij,ij->i", direction, q) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    eps = 1e-6
    return valid & (u > eps) & (v > eps) & (u + v < 1 - eps) & (t > eps) & (t < 1 - eps)


def intersections(a, b, cell=0.024):
    """Pairs of indices of strictly crossing triangles a[i] and b[j]."""
    amin, amax, bmin, bmax = a.min(1), a.max(1), b.min(1), b.max(1)
    # Rebase both meshes to the same local grid for numerical stability.
    origin = amin.min(0)
    ka, ia = grid_keys(amin - origin, amax - origin, cell)
    kb, ib = grid_keys(bmin - origin, bmax - origin, cell)
    order = kb.argsort()
    kb, ib = kb[order], ib[order]
    left = kb.searchsorted(ka)
    counts = kb.searchsorted(ka, "right") - left
    if counts.sum() > 30_000_000:
        raise ValueError("Excessive grid candidates; inspect the model or use a smaller cell size")
    ia = np.repeat(ia, counts)
    ib = ib[np.arange(len(ia)) + np.repeat(left - (counts.cumsum() - counts), counts)]
    keep = np.all((amax[ia] > bmin[ib]) & (bmax[ib] > amin[ia]), axis=1)
    keys = np.unique(ia[keep] * len(b) + ib[keep])
    ia, ib = keys // len(b), keys % len(b)
    hit = np.zeros(len(ia), dtype=bool)
    aa, bb = a[ia], b[ib]
    for i in range(3):
        hit |= cuts(np.roll(aa, i, axis=1), bb)
        hit |= cuts(np.roll(bb, i, axis=1), aa)
    return ia[hit], ib[hit]


def hair_zones(h, faces, bones, profile):
    """Use the motion chain, then the rest position of scalp-weighted faces."""
    points = h["p"][faces].mean(1)
    zones = np.full(len(faces), "crown", dtype="U8")
    zones[(points[:, 1] <= 1.56) & (points[:, 2] >= -0.076)] = "rear"
    zones[(points[:, 1] <= 1.56) & (points[:, 2] < -0.076)] = "side"
    zones[(points[:, 1] > 1.56) & (points[:, 2] < -0.076)] = "bangs"
    if not bones:
        return zones
    lookup = {}
    for chain in (profile or {}).get("secondaryMotion", {}).get("chains", []):
        name = chain["name"].lower()
        zone = (
            "side"
            if "side_hair" in name
            else "bangs"
            if "bang" in name
            else "rear"
            if "hair" in name
            else None
        )
        if zone:
            lookup.update({n["bone"]: zone for n in chain["nodes"]})
    classes = np.zeros((len(bones), 3))
    for i, bone in enumerate(bones):
        name = bone["name"]
        label = lookup.get(name)
        match = re.fullmatch("PB_bone([0-9]+)", name)
        if not label and match:
            number = int(match.group(1))
            label = (
                "bangs"
                if number <= 11
                else "side"
                if number <= 21
                else "rear"
                if 23 <= number <= 39
                else None
            )
        if label:
            classes[i, ZONES.index(label)] = 1
    score = np.einsum("ni,nij->nj", h["w"], classes[h["i"]])[faces].mean(1)
    strong = score.max(1) >= 0.20
    zones[strong] = np.asarray(ZONES[:3])[score[strong].argmax(1)]
    return zones


def evaluate(meshes, profile=None, snapshot=None, details=False):
    matrices = {}
    info = {"snapshot": str(snapshot) if snapshot else "bind"}
    bones = profile["target"] if profile else None
    if snapshot:
        matrices, bones, meta = load_snapshot(snapshot, profile)
        info.update(meta)
    if bones and any(a["i"].max() >= len(bones) for a, f in meshes.values()):
        raise ValueError("Mesh index outside target skeleton")
    hair_keys = [key for key in meshes if key.lower().endswith("_hair")]
    if len(hair_keys) != 1:
        raise ValueError(f"Expected one hair bucket, found {hair_keys}")
    hair = hair_keys[0]
    h, faces = meshes[hair]
    zones = hair_zones(h, faces, bones, profile)
    hp = skin_positions(h, matrices.get("hd"))
    a = hp[faces]
    info["hair_triangles"] = len(a)
    b, names, indices = [], [], []
    for key, (vertices, tri) in meshes.items():
        if key == hair:
            continue
        points = skin_positions(vertices, matrices.get(key[:2], matrices.get("hd")))
        t = points[tri]
        keep = np.all((t.max(1) >= hp.min(0)) & (t.min(1) <= hp.max(0)), axis=1)
        names.append(key)
        indices.append(np.full(int(keep.sum()), len(names) - 1, int))
        b.append(t[keep])
    ia, ib = intersections(a, np.concatenate(b))
    destination = np.concatenate(indices)[ib]

    def summarize(ids):
        ids = np.unique(ids)
        stats = {"unique": int(len(ids))}
        stats.update({name: int(np.sum(zones[ids] == name)) for name in ZONES})
        if details and len(ids):
            xyz = h["p"][faces[ids]].mean(1)
            stats["bind_y_mm"] = (
                np.round(np.array([xyz[:, 1].min(), xyz[:, 1].max()]) * 1000).astype(int).tolist()
            )
            if bones:
                v = h[faces[ids].ravel()]
                top = v["i"][np.arange(len(v)), v["w"].argmax(axis=1)]
                stats["top_vertex_bones"] = dict(Counter(bones[i]["name"] for i in top).most_common(8))
                fixed = np.array([bones[i]["name"] == "Head" for i in top]) & (v["w"].max(1) >= 0.99)
                stats["head_fixed"] = int(fixed.reshape(-1, 3).all(axis=1).sum())
        return stats

    hd = np.array([name.startswith("hd_") for name in names])[destination]
    info["body"] = summarize(ia[~hd])
    info["head"] = summarize(ia[hd])
    info["materials"] = {name: summarize(ia[destination == j]) for j, name in enumerate(names)}
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("export", type=Path)
    ap.add_argument("--profile", type=Path, help="PoseRetarget JSON for bind matrix verification")
    ap.add_argument(
        "--skin",
        type=Path,
        action="append",
        default=[],
        help="Part 2 final skin snapshot; repeat for more poses",
    )
    ap.add_argument("--details", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    meshes = load_geometry(args.export)
    prof = read(args.profile) if args.profile else None
    results = [evaluate(meshes, prof, skin, args.details) for skin in [None, *args.skin]]
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=True))
        return
    for result in results:
        print(Path(result["snapshot"]).name)
        if "parts_read" in result:
            print(
                "  ",
                {
                    k: result[k]
                    for k in (
                        "frame",
                        "parts_read",
                        "using_hd_for",
                        "max_bind_error",
                        "max_matrix_delta_vs_hd",
                    )
                },
            )
        for key, row in [("body", result["body"]), ("head", result["head"]), *result["materials"].items()]:
            if key in ("body", "head") or row["unique"] or args.details:
                print(f"  {key:24} {row}")


if __name__ == "__main__":
    main()
