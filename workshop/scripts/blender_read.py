"""Load a user-edited .blend in a clean Blender process. Export one garment mesh, never the pose."""

import struct
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mesh import Garment
from workio import dump, load, need, sha, write


def axes(a):
    return np.ascontiguousarray(a[:, [0, 2, 1]], dtype="<f4")


def field(collection, name, dim, dtype="f"):
    a = np.empty(len(collection) * dim, dtype=dtype)
    collection.foreach_get(name, a)
    return a.reshape(-1, dim)


def normalized(a):
    return a / np.maximum(1.0e-20, np.linalg.norm(a, axis=-1, keepdims=True))


def unit8(a):
    q = np.rint(np.clip(a, -1, 1) * 127.0) / 127.0
    # A zero SNORM8 has no sign bit.
    q[q == 0.0] = 0.0
    return q


def skin_weights(obj, bones):
    ids = {g.index: bones.index(g.name) for g in obj.vertex_groups if g.name in bones}
    data = []
    for v in obj.data.vertices:
        values = [
            (ids[g.group], g.weight)
            for g in v.groups
            if g.group in ids and g.weight > 1.0e-7
        ]
        need(0 < len(values) <= 4, f"Vertex {v.index} must have 1 to 4 bone weights")
        need(
            max(i for i, w in values) < 256,
            "The template uses direct byte bone indices",
        )
        total = sum(w for i, w in values)
        need(total > 0.99 and total < 1.01, "Normalize garment weights")
        data.append(sorted((i, w / total) for i, w in values))
    return data


def fit(obj, g, weights):
    m = obj.data
    need(
        len(m.vertices) == g.n and len(m.uv_layers) == 1,
        "Vertex count or UV layers changed. Use topology mode for a new piece.",
    )
    vertices = np.frombuffer(
        g.buf, "<f4", count=g.n * (g.stride // 4), offset=32
    ).reshape(g.n, -1)
    before = vertices[:, :3].astype("f8")
    after = axes(field(m.vertices, "co", 3)).astype("f8")
    tri = np.array(list(g.triangles()), dtype="i")
    loops = field(m.loops, "vertex_index", 1, "i").ravel()
    need(
        len(loops) == tri.size
        and len(m.polygons) == len(tri)
        and all(len(p.vertices) == 3 for p in m.polygons),
        "Triangles changed",
    )
    need(
        np.array_equal(np.sort(loops.reshape(-1, 3), axis=1), np.sort(tri, axis=1)),
        "Triangle order or indices changed",
    )
    uv = field(m.uv_layers[0].data, "uv", 2)
    uv[:, 1] = 1 - uv[:, 1]
    need(
        np.max(np.abs(uv - vertices[loops, 20:22])) < 0.000001,
        "UV editing requires topology mode",
    )
    for i, row in enumerate(weights):
        old = sorted((n, w) for n, w in g.weights(i) if w > 1.0e-7)
        need(
            len(row) == len(old)
            and all(a == b and abs(c - d) < 0.0001 for (a, c), (b, d) in zip(row, old)),
            f"Skin weights changed at {i}",
        )
    shift = np.linalg.norm(after - before, axis=1)
    need(
        np.isfinite(shift).all() and shift.max() < 0.15,
        "Use metres, bind-space geometry, and a close-fitting base",
    )
    active = (shift[tri] > 1.0e-8).any(1)
    if active.any():
        t = tri[active]

        def edges(p):
            a, b, c = p[t].transpose(1, 0, 2)
            e1 = b - a
            e2 = c - a
            n = np.cross(e1, e2)
            return np.stack(
                [normalized(e1), normalized(e2), normalized(n)], axis=-1
            ), np.linalg.norm(n, axis=1)

        old, area0 = edges(before)
        new, area = edges(after)
        ok = area0 > 1.0e-12
        need(np.all(area[ok] > area0[ok] * 0.055), "A face collapsed")
        need(
            np.all((old[ok, :, 2] * new[ok, :, 2]).sum(1) > 0.0),
            "A face flipped. Modify a smaller section or use topology mode.",
        )
        # Best-fit rigid part of the local deformation transports the artist's split normals.
        W = area0[:, None, None] * (new @ old.transpose(0, 2, 1))
        total = np.zeros((g.n, 3, 3))
        for j in range(3):
            np.add.at(total, t[:, j], W)
        rows = np.flatnonzero(np.linalg.norm(total, axis=(1, 2)) > 1.0e-12)
        u, s, v = np.linalg.svd(total[rows])
        u[:, :, 2] *= np.where(np.linalg.det(u @ v) < 0, -1, 1)[:, None]
        r = u @ v
        for fieldname in (slice(3, 6), slice(16, 19)):
            frame = np.einsum("nij,nj->ni", r, vertices[rows, fieldname])
            vertices[rows, fieldname] = unit8(frame)
        vertices[:, :3] = after
    return g.buf, dict(
        vertices=g.n,
        faces=len(tri),
        moved=int((shift > 1.0e-8).sum()),
        maxMM=round(float(shift.max() * 1000), 6),
    )


def replace(obj, g, weights, duplicate_uv):
    """Rebuild triangle indices for a new panel. Split mesh vertices at loop normals and UV seams."""
    m = obj.data
    need(
        len(m.vertices) > 0 and len(m.polygons) > 0 and len(m.materials) == 1,
        "One nonempty garment material required",
    )
    need(
        len(m.uv_layers) == 2 or len(m.uv_layers) == 1 and duplicate_uv,
        "Supply two UVs or explicitly choose --duplicate-uv",
    )
    need(
        len(g.indices) == 6 and all(n == g.indices[0][1] for _, n in g.indices),
        "Unexpected face-set layout",
    )
    m.calc_loop_triangles()
    m.calc_tangents(uvmap=m.uv_layers[0].name)
    positions = axes(field(m.vertices, "co", 3))
    need(np.isfinite(positions).all() and np.max(np.abs(positions)) < 5.0, "Use metres")
    loopids = field(m.loops, "vertex_index", 1, "i").ravel()
    old = np.frombuffer(g.buf, "<f4", count=g.n * 30, offset=32).reshape(-1, 30)
    ti = np.array(list(g.triangles()))
    p, q, r = old[ti, :3].transpose(1, 0, 2)
    original = (np.cross(q - p, r - p) * old[ti, 3:6].sum(1)).sum(1)
    # XZY is a reflection. Make the front side agree with the shader already bound to this slot.
    winding = np.mean(original < 0) < 0.5
    norm = unit8(axes(field(m.corner_normals, "vector", 3)))
    tangent = unit8(axes(field(m.loops, "tangent", 3)))
    sign = field(m.loops, "bitangent_sign", 1).ravel()
    uv = []
    for layer in (m.uv_layers[0], m.uv_layers[-1]):
        u = field(layer.data, "uv", 2)
        u[:, 1] = 1 - u[:, 1]
        need(np.isfinite(u).all() and np.max(np.abs(u)) < 15.9, "Invalid UV coordinate")
        discrete = np.rint(u * 2048.0) / 2048.0
        discrete[discrete == 0.0] = 0.0
        uv.append(discrete)
    need(
        np.min(np.linalg.norm(tangent, axis=1)) > 0.95,
        "Degenerate tangents. Check UV seams.",
    )
    vertices = bytearray()
    indices = []
    table = {}
    for tri in m.loop_triangles:
        loops = list(tri.loops)
        if winding:
            loops.reverse()
        for j in loops:
            idx = loopids[j]
            row = weights[idx]
            values = [w * 255.0 for i, w in row]
            w = [int(v) for v in values]
            for b in sorted(range(len(w)), key=lambda i: w[i] - values[i])[
                : 255 - sum(w)
            ]:
                w[b] += 1
            ids = [i if wi else 0 for (i, weight), wi in zip(row, w)]
            ids.extend([0] * (4 - len(ids)))
            w.extend([0] * (4 - len(w)))
            blob = struct.pack(
                "<3f3fi4f4B4f4f3f3f4f",
                *positions[idx],
                *norm[j],
                0,
                0,
                0,
                0,
                0,
                *ids,
                *(v / 255.0 for v in w),
                *tangent[j],
                sign[j],
                *uv[0][j],
                0.0,
                *uv[1][j],
                0.0,
                1.0,
                1.0,
                1.0,
                1.0,
            )
            key = idx, blob
            if key not in table:
                table[key] = len(table)
                vertices.extend(blob)
            indices.append(table[key])
    m.free_tangents()
    need(0 < len(table) < 65535, "Too many split vertices. Reduce or split the panel.")
    facebytes = (
        struct.pack("<I", len(indices)) + np.asarray(indices, dtype="<u4").tobytes()
    )
    result = (
        struct.pack("<4s7I", b"CCM1", len(table), 120, 1, 2, 1, 6, 0)
        + vertices
        + facebytes * 6
    )
    return result, dict(
        vertices=len(table), faces=len(indices) // 3, sourceVertices=len(positions)
    )


def main(job):
    bpy.ops.wm.open_mainfile(filepath=job["blend"], load_ui=False, use_scripts=False)
    sc = bpy.context.scene
    need(
        sc.get("module_id") == job["parent"] and sc.get("module_hash") == job["hash"],
        "The .blend file belongs to another module or revision",
    )
    for task in job["tasks"]:
        slot, _, idx = task["asset"].split("/")
        obj = [
            a
            for a in sc.objects
            if a.type == "MESH"
            and a.get("part_id") == slot
            and a.get("mesh_index") == int(idx)
        ]
        need(len(obj) == 1, "Exactly one editable object required per material slot")
        obj = obj[0]
        need(
            obj.get("source_material") == task["material"] and not obj.data.shape_keys,
            "Wrong mesh or expression mesh",
        )
        need(
            np.allclose(np.array(obj.matrix_world), np.eye(4), atol=1.0e-7),
            "Apply object transforms first",
        )
        need(
            all(mod.type == "ARMATURE" for mod in obj.modifiers),
            "Apply extra modifiers to the garment first",
        )
        mesh = Garment(Path(task["input"]))
        need(
            mesh.stride == 120 and (mesh.nt, mesh.nu, mesh.nc) == (1, 2, 1),
            "Unsupported mesh template",
        )
        weights = skin_weights(obj, job["bones"])
        if job["topology"]:
            buf, stats = replace(obj, mesh, weights, job["duplicateUV"])
        else:
            buf, stats = fit(obj, mesh, weights)
        out = Path(task["output"])
        write(out, bytes(buf))
        dump(out.with_suffix(".json"), dict(stats, asset=task["asset"], sha=sha(out)))
        print("Garment", task["asset"], stats, flush=True)


if __name__ == "__main__":
    main(load(Path(sys.argv[sys.argv.index("--") + 1])))
