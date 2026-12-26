"""Motion correction applied to the existing Blender master export, in NR game coordinates (m)."""

import sys
import json
import hashlib
import shutil
from pathlib import Path
import numpy as np
import nr_skin_core as c
from mesh_io import name, j, meshes
from paths import BUILD as ws, MASTER as old, SEED, DIST
import copy
import math
import tailor
from scipy.interpolate import PchipInterpolator

out = ws / "revised"
dst = out / "export"
base = j(SEED / (name + ".json"))

c.DELIVER_DIR = DIST
if not __debug__:
    raise RuntimeError("Run with Python assertions enabled")
if (
    len(base["target"]) != 248
    or base["target"][93]["name"] != "PB_bone23"
    or base["target"][109]["name"] != "PB_bone39"
):
    raise ValueError("Expected the white outfit's original 248-bone master, not a finished profile")
assert j(old / "verify/rig-report.json")["bd"]["hkx"][2]["name"] == "Pelvis"
dst.mkdir(exist_ok=True, parents=True)
for f in (old / "export").iterdir():
    if f.is_file() and (f.name.endswith(("_geom.bin", "_spec.json")) or f.name == "textures.json"):
        shutil.copyfile(f, dst / f.name)
world = c.fk_world(base["target"])
names = [b["name"] for b in base["target"]]
delta = 0.010 - world["Pelvis"][0][2]
bias = np.array([0, 0, delta])
assert abs(delta - 0.0991) < 0.0001


def smooth(x):
    u = np.clip(x, 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def rear(x, y, z):
    return (
        0.047
        * smooth((1.565 - y) / 0.14)
        * (1.0 - 0.65 * smooth((1.33 - 0.135 * smooth((abs(x) - 0.05) / 0.07) - y) / 0.18))
        * smooth((z + 0.085) / 0.060)
    )


def front(y):
    return -(0.026 + 0.013 * smooth((1.41 - y) / 0.1)) * smooth((1.56 - y) / 0.14)


def alter(p, mask):
    x, y, z = p.T
    return np.where(mask, front(y), rear(x, y, z))


def rownorm(q):
    return q / np.maximum(np.linalg.norm(q, axis=1)[:, None], 1e-8)


def reshape_hair(v):
    p = v["p"].astype(float)
    idx = v["i"]
    is_front = (((idx >= 83) & (idx <= 92)) & (v["w"] > 0)).any(1)
    off = alter(p, is_front)
    # Jacobian of z' = z + offset. Use the inverse transpose for normals and forward differential for tangents.
    d = np.eye(3) * 0.00002
    dx = (alter(p + d[0], is_front) - alter(p - d[0], is_front)) / 0.00004
    dy = (alter(p + d[1], is_front) - alter(p - d[1], is_front)) / 0.00004
    dz = 1 + (alter(p + d[2], is_front) - alter(p - d[2], is_front)) / 0.00004
    assert dz.min() > 0.8
    n = v["n"].astype(float)
    n[:, 2] /= dz
    n[:, 1] -= dy * n[:, 2]
    n[:, 0] -= dx * n[:, 2]
    t = v["tg"][:, :3].astype(float)
    t[:, 2] = dx * t[:, 0] + dy * t[:, 1] + dz * t[:, 2]
    v["n"] = rownorm(n)
    v["tg"][:, :3] = rownorm(t)
    v["p"][:, 2] += off
    # A common smooth weight field across split normals/UVs prevents tears at duplicated vertices.
    x, y, z = p.T
    on_rear = (~is_front) & (y < 1.552) & (z > -0.070)
    assert not np.any((~on_rear[:, None]) & (idx >= 93) & (idx <= 109) & (v["w"] > 0))
    x = x[on_rear]
    y = y[on_rear]

    # Move outer ends inward where the elbows swing by. Keep the scalp and the shoulder line continuous.
    def slim(p):
        q = p.copy()
        x, y, z = p.T
        g = smooth((1.546 - y) / 0.19)
        q[:, 0] *= 1.0 - 0.34 * g
        q[:, 2] = z * (1 - 0.365 * g) + 0.365 * g * 0.068 + 0.013 * smooth((abs(x) - 0.065) / 0.08) * g
        return q

    vr = v[on_rear]
    tailor.deform(vr, slim)
    v[on_rear] = vr
    q = np.clip(x / width(y), -1.0, 1.0) * 3.0 + 3.0
    l = np.minimum(np.floor(q).astype(int), 5)
    s = q - l
    r = np.clip((1.496 - y) / 0.072 - 0.36, -1, 6)
    k = np.minimum(np.floor(r).astype(int), 5)
    f = r - k
    f[k < 0] = smooth((1.537 - y[k < 0]) / 0.091)
    inf = np.stack([np.where(h < 0, 38, 93 + lane * 7 + h) for h in (k, k + 1) for lane in (l, l + 1)], 1)
    wt = np.stack([(1 - s) * (1 - f), s * (1 - f), (1 - s) * f, s * f], 1)
    # merge identical Head entries near the roots
    m = k < 0
    wt[m, 0] += wt[m, 1]
    wt[m, 1] = 0
    wt[wt < 0.001] = 0
    order = np.argsort(-wt, axis=1)
    v["i"][on_rear] = np.take_along_axis(np.where(wt > 0, inf, 0), order, axis=1)
    v["w"][on_rear] = np.take_along_axis(wt / wt.sum(1)[:, None], order, axis=1)
    # Soft chest guide on face-framing locks. Keep the tips mobile and the roots on Head.
    mask = is_front & (p[:, 1] < 1.56)
    mix = (0.705 * smooth((1.56 - p[mask, 1]) / 0.14))[:, None]
    ids = np.column_stack([v["i"][mask], np.full(mask.sum(), 15)])
    weights = np.column_stack([v["w"][mask] * (1 - mix), mix])
    rank = np.argsort(-weights, axis=1)[:, :4]
    keep = np.take_along_axis(weights, rank, axis=1)
    v["i"][mask] = np.take_along_axis(ids, rank, axis=1)
    v["w"][mask] = keep / keep.sum(1)[:, None]
    print("Reshaped/reweighted rear", len(y), "front", sum(is_front), "max delta", max(off))


# 7 longitudinal lanes with 7 controllable segments each. Center them on the actual inner surface of the curtain.
width = PchipInterpolator(
    [0.95, 1.05, 1.14, 1.26, 1.34, 1.42, 1.51, 1.57],
    [0.173, 0.178, 0.197, 0.180, 0.148, 0.121, 0.086, 0.072],
)
heights = 1.496 - 0.072 * np.arange(8)
path = []
for lane in range(7):
    f = (lane - 3) / 3
    yy = heights.copy()
    yy[-1] += 0.029 * f * f
    cz = [0.025, 0.056, 0.069, 0.074, 0.077, 0.083, 0.088, 0.104]
    edge = [0.003, 0.046, 0.059, 0.059, 0.061, 0.067, 0.074, 0.084]
    zz = np.array(cz) + (np.array(edge) - cz) * f * f
    path.append(np.stack([f * width(yy) * (1.0 - 0.34 * smooth((1.546 - yy) / 0.19)), yy, zz + delta], 1))


def hair_id(lane, k):
    return "CC_Back_%02d_%02d" % (lane, k)


target = []
attached = set()
for i, b in enumerate(base["target"]):
    if i == 93:
        for lane, points in enumerate(path):
            for k, p in enumerate(points[:-1]):
                target.append(
                    dict(
                        name=hair_id(lane, k),
                        parent=15 if k == 0 else len(target) - 1,
                        world_pos=p.tolist(),
                        world_rot=world["Spine2"][1],
                        flags=8,
                    )
                )
    if 93 <= i <= 109:
        continue
    nm = b["name"]
    pos, rot = world[nm]
    # Keep all nonbody rig controls and the mesh carrier in native coordinates.
    if 110 <= i <= 145:
        pos = tailor.sleeve(np.array(pos), world)
    if nm == "Spine1":
        pos = (np.array(world["Spine"][0]) + world["Spine2"][0]) / 2
    if 83 <= i <= 92:
        pos = np.array(pos) + [0, 0, front(pos[1])]
    parent = b["parent"]
    if nm in ("Pelvis", "Spine") or parent in attached:
        attached.add(i)
        pos = (np.asarray(pos) + bias).tolist()
    target.append(
        dict(
            name=nm,
            parent=parent + (32 if parent >= 110 else 0),
            world_pos=list(pos),
            world_rot=list(rot),
            flags=12 if nm == "MeshCarrier" else 8,
        )
    )
indices = {b["name"]: i for i, b in enumerate(target)}
for i, b in enumerate(target):
    nm = b["name"]
    par = b["parent"]
    p = target[par]
    if nm in ("Master", "RootPos", "RootRotY", "RootRotXZ"):
        t = base["target"][names.index(nm)]
        r = t["rotation"]
        v = t["translation"]
    elif par >= 0:
        inv = c.qconj(p["world_rot"])
        v = c.qrot(inv, c.vsub(b["world_pos"], p["world_pos"]))
        r = c.qnorm(c.qmul(inv, b["world_rot"]))
    b.update(
        translation=v,
        rotation=r,
        rotation_euler=c.quat_to_flver_euler_yzx(r),
        scale=base["target"][names.index(nm)]["scale"] if nm in names else [1.0, 1.0, 1.0],
    )
sk = set()
for part in ("hd", "bd", "am", "lg"):
    for mat, v, tri in meshes(dst, part, True):
        assert (v["i"] < 157).all()
        v["i"][v["i"] >= 110] += 32
        if mat == "CCS3_Hair":
            reshape_hair(v)
        else:
            assert not ((v["i"] >= 93) & (v["i"] <= 141)).any()
        if part in ("bd", "am") and mat == "CCS3_Suit" or part == "bd" and mat == "CCS3_Ornament":
            tailor.collar(v, tri, mat == "CCS3_Ornament")
        if part == "am" and mat in ("CCS3_Suit", "CCS3_Ornament"):
            tailor.deform(v, lambda pts: tailor.sleeve(pts, world))
        v["p"] += bias
        # Redistribute only mixed lumbar weights, preserving total weight and angular first moment.
        ids = v["i"]
        wt = v["w"]
        m = (ids == 13).any(1) & (ids == 15).any(1) & (wt == 0).any(1)
        if m.any():
            w = wt[m]
            ii = ids[m]
            a = np.arange(len(ii))
            u = (ii == 13).argmax(1)
            z = (ii == 15).argmax(1)
            q = w.argmin(1)
            transfer = 0.55 * np.minimum(w[a, u], w[a, z])
            w[a, u] -= transfer
            w[a, z] -= transfer
            w[a, q] = 2 * transfer
            ii[a, q] = 14
            order = np.argsort(-w, 1)
            wt[m] = np.take_along_axis(w, order, 1)
            ids[m] = np.take_along_axis(ii, order, 1)
        assert np.max(abs(wt.sum(1) - 1)) < 2e-6 and np.min(wt) >= 0 and ids.max() <= 245
        sk.update(ids[wt > 0].tolist())
assert [target[k]["name"] for k in [13, 14, 15]] == ["Spine", "Spine1", "Spine2"]
print("Total/skinned/max", len(target), len(sk), max(sk), "rear missing", set(range(93, 142)) - sk)
phys = copy.deepcopy(base["secondaryMotion"])
pby = {b["name"]: b for b in target}


def local(nm, vec):
    return c.qrot(c.qconj(pby[nm]["world_rot"]), list(vec))


def capsule(key, bone, hw, y, z, rad):
    b = pby[bone]
    center = local(bone, c.vsub([0.0, y, z + delta], b["world_pos"]))
    ax = local(bone, [1, 0, 0])
    rot = c.qnorm([ax[2], 0.0, -ax[0], 1.0 + ax[1]]) if ax[1] > -0.999999 else [1.0, 0.0, 0.0, 0.0]
    return dict(
        name=key,
        bone=bone,
        shapeType=1,
        position=center,
        rotation=rot,
        radius=rad,
        height=2 * (rad + hw),
        insideBounds=False,
        bonesAsSpheres=False,
    )


cs = {b["name"]: b for b in phys["colliders"]}
for vals in [
    ("PB_Spine", "Spine1", 0.050, 1.194, -0.107, 0.060),
    ("CC_Nape", "Spine2", 0.047, 1.462, -0.036, 0.045),
    ("CC_Shoulders", "Spine2", 0.102, 1.409, -0.038, 0.059),
    ("CC_Back", "Spine2", 0.084, 1.327, -0.052, 0.071),
    ("CC_Mid", "Spine1", 0.066, 1.222, -0.081, 0.065),
    ("CC_Waist", "Spine", 0.070, 1.127, -0.082, 0.069),
    ("CC_Hip", "Pelvis", 0.082, 1.029, -0.049, 0.080),
    ("CC_Bib", "Spine2", 0.060, 1.315, -0.135, 0.062),
    ("CC_Belt", "Spine2", 0.063, 1.239, -0.144, 0.052),
]:
    cs[vals[0]] = capsule(*vals)
for side in "LR":
    for limb, rad in [("UpperArm", 0.057), ("Forearm", 0.059)]:
        k = "PB_" + side + "_" + limb
        new = copy.deepcopy(cs[k])
        new["name"] = "CC_" + side + "_" + limb
        new["height"] += 2 * (rad - new["radius"])
        new["radius"] = rad
        cs[new["name"]] = new
for side in "LR":
    for bone, r in [("Thigh0", 0.084), ("Thigh1", 0.065)]:
        col = copy.deepcopy(cs["PB_" + side + "_" + bone])
        col["name"] = "CC_" + side + "_" + bone
        col["height"] += 2 * (r - col["radius"])
        col["radius"] = r
        cs[col["name"]] = col
phys["colliders"] = list(cs.values())
oldchain = next(x for x in phys["chains"] if x["name"].startswith("hair_"))
phys["chains"] = [x for x in phys["chains"] if not x["name"].startswith("hair_")]


def nodevec(node, direction):
    v = local(node["bone"], direction)
    lx, ly = c._ortho_basis_from_y(v)
    node.update(vector=v, limitAxisX=lx, limitAxisY=ly)


for ch in phys["chains"]:
    if ch["name"].startswith("sleeve_"):
        ch["colliders"] += [
            "CC_Hip",
            "CC_Waist",
            "CC_Mid",
            "CC_Belt",
            "CC_L_Thigh0",
            "CC_R_Thigh0",
            "CC_L_Thigh1",
            "CC_R_Thigh1",
        ]
        for k, n in enumerate(ch["nodes"]):
            bone = pby[n["bone"]]
            pivot = np.array(bone["world_pos"])
            if n["child"]:
                d = np.array(pby[n["child"]]["world_pos"]) - pivot
            else:
                d = pivot - target[bone["parent"]]["world_pos"]
                d = tailor.unit(d) * (0.036 if len(ch["nodes"]) == 1 else 0.048)
            nodevec(n, d)
            f = n["boneRatio"]
            n.update(
                pull=0.53 - 0.22 * f,
                stiffness=0.21 - 0.11 * f,
                gravity=0.018 + 0.052 * f,
                spring=0.29,
                immobile=0.89,
                radiusBegin=0.014,
                radiusEnd=0.016,
                maxAngle=[10 + 7 * f, 13 + 7 * f],
            )
    if ch["name"].startswith("side_hair_"):
        ch["colliders"] = [
            "PB_Head",
            "PB_Neck",
            "PB_Chest",
            "CC_Bib",
            "CC_Belt",
            "PB_L_UpperArm",
            "PB_R_UpperArm",
            "PB_L_Forearm",
            "PB_R_Forearm",
        ]
        for k, n in enumerate(ch["nodes"]):
            v = (
                np.array(pby[n["child"]]["world_pos"]) - pby[n["bone"]]["world_pos"]
                if n["child"]
                else [0, -0.078, 0.005]
            )
            nodevec(n, v)
            n.update(
                pull=0.53 - 0.065 * k,
                stiffness=0.185 - 0.026 * k,
                spring=0.32,
                gravity=0.045 + 0.017 * k,
                radiusBegin=0.012,
                radiusEnd=0.013,
                maxAngle=[9.0 + 2 * k, 10.0 + 2 * k],
            )
for lane, pts in enumerate(path):
    ch = copy.deepcopy(oldchain)
    ch.update(name="CC_BackHair_%02d" % lane, nodes=[], immobileVertical=0.90, collisionIterations=4)
    ch["colliders"] = [
        "PB_Neck",
        "CC_Nape",
        "CC_Shoulders",
        "CC_Back",
        "CC_Mid",
        "CC_Waist",
        "CC_Hip",
        "CC_L_UpperArm",
        "CC_R_UpperArm",
        "CC_L_Forearm",
        "CC_R_Forearm",
        "PB_L_Thigh0",
        "PB_R_Thigh0",
    ]
    for k in range(7):
        f = k / 6.0
        r = 0.020 + 0.009 * math.sin(math.pi * (0.08 + 0.78 * f))
        n = copy.deepcopy(oldchain["nodes"][0])
        n.update(
            bone=hair_id(lane, k),
            child=hair_id(lane, k + 1) if k < 6 else None,
            pull=0.44 - 0.30 * f,
            spring=0.285 + 0.075 * f,
            stiffness=0.245 - 0.17 * f,
            gravity=0.040 + 0.145 * f,
            immobile=0.91 - 0.085 * f,
            radiusBegin=r,
            radiusEnd=r,
            maxAngle=[11 + 16 * f, 12 + 17 * f],
            boneRatio=f,
            transformRatio=f,
        )
        nodevec(n, pts[k + 1] - pts[k])
        ch["nodes"].append(n)
    phys["chains"].append(ch)
# The final fit is evaluated in the exact intermediate coordinate system of the p2 measurements.
import finish

finish.postprocess(dst, target, np.array([0.0, 0.0, 0.016]))
import soft_hair

soft_hair.sculpt(dst, phys)


# identical input textures and existing DDS cache, no change to surface materials
def use_cache(png_path, out_dir, is_srgb, max_dim=2048):
    src = old / "build/dds_cache" / (png_path.stem + ".dds")
    assert src.is_file()
    out_dir.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copy2(src, out_dir / src.name))


c.convert_png_to_dds = use_cache
body_fit = {"shoulder": 0.30, "arm": 1.62}
profile = {
    **base,
    "bodyShape": body_fit,
    "target": [{k: b[k] for k in ["name", "parent", "translation", "rotation", "scale"]} for b in target],
    "secondaryMotion": phys,
}


def emit(path):
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


emit(out / "candidate.json")
if "--package" in sys.argv:
    assert out.resolve().parent == ws.resolve() and out.name == "revised"
    c.package_and_verify_character(
        out,
        "cc_motion_04",
        "7163",
        name,
        target,
        base["source"],
        phys,
        body_fit,
        j(old / "build/bd_spec_full.json")["height_scale"],
    )
    final_path = c.DELIVER_DIR / (name + ".json")
    emit(final_path)
    meta_path = out / "verify/build_summary.json"
    meta = j(meta_path)
    meta["profile_sha256"] = hashlib.sha256(final_path.read_bytes()).hexdigest()
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        c.run_cmd(
            [
                str(c.PYTHON_EXE),
                str(c.SKIN_TOOL_PY),
                "check",
                "--zip",
                str(c.DELIVER_DIR / (name + ".zip")),
                "--profile",
                str(c.DELIVER_DIR / (name + ".json")),
                "--readback",
                str(out / "verify/rig-report.json"),
                "--reference",
                str(c.REF_PROFILE_JSON),
            ]
        )
    )
