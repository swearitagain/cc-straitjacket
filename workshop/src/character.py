"""Single CC source rig, facial mesh assembly and versioned outfit deltas."""

from __future__ import annotations

import copy
import math
import struct

from hkx import read_skeleton_hkx, write_skeleton_hkx
from workio import child, encode, load, mkdir, names, need, same_id, write

FACES = ("CCS3_Face", "CCS3_Eye", "CCS3_Slice")
CHANNELS = ("translation", "rotation", "scale")


# The engine's extrinsic X-Z-Y decomposition has multiple equally valid solutions.
# Keep an Euler hint to retain exact FLVER bytes, but never apply a stale hint to a new rotation.
def euler_xzy(quat, hint=None):
    norm = math.sqrt(sum(t * t for t in quat))
    x, y, z, w = (a / norm for a in quat)
    if hint is not None:
        sx, sy, sz = (math.sin(a / 2) for a in hint)
        cx, cy, cz = (math.cos(a / 2) for a in hint)
        q = (
            cy * cz * sx + sy * sz * cx,
            cy * sz * sx + sy * cz * cx,
            cy * sz * cx - sy * cz * sx,
            cy * cz * cx - sy * sz * sx,
        )
        if (
            min(sum((a - s * b) ** 2 for a, b in zip(q, (x, y, z, w))) for s in (1, -1))
            < 1e-11
        ):
            return hint
    a = 2 * (x * y + z * w)
    rz = math.asin(min(1, max(-1, a)))
    if abs(a) >= 1 - 1e-14:
        return (0, math.atan2(2 * (x * z + y * w), 1 - 2 * (x * x + y * y)), rz)
    return (
        math.atan2(2 * (x * w - y * z), 1 - 2 * (x * x + z * z)),
        math.atan2(2 * (y * w - x * z), 1 - 2 * (y * y + z * z)),
        rz,
    )


def rest_transforms(target, hints):
    need(set(hints) <= set(names(target)), "Euler hints refer to missing nodes")
    return b"".join(
        struct.pack(
            "<9f",
            *b["translation"],
            *euler_xzy(b["rotation"], hints.get(b["name"])),
            *b["scale"],
        )
        for b in target
    )


def named(bones):
    """Convert each index to a name in its own skeleton, never another outfit's index."""
    result = {}
    for i, record in enumerate(bones):
        name = record["name"]
        need(name and name not in result, f"Duplicate or empty bone {name!r}")
        parent = record["parent"]
        need(
            type(parent) is int and -1 <= parent < i,
            f"Bad parent index at {name} ({parent})",
        )
        result[name] = dict(
            record, parent=bones[parent]["name"] if parent >= 0 else None
        )
    return result


def indexed(table, order):
    need(
        len(order) == len(set(order)) == len(table) and set(table) == set(order),
        f"Order and named bones differ. Missing {list(set(order) - set(table))[:5]}, unused {list(set(table) - set(order))[:5]}",
    )
    pos = {n: i for i, n in enumerate(order)}
    out = []
    for i, n in enumerate(order):
        r = table[n]
        p = r["parent"]
        need(
            r["name"] == n and (p is None and i == 0 or p in pos and pos[p] < i),
            f"Bone {n} must follow its parent {p}",
        )
        for field in CHANNELS:
            arr = r[field]
            need(
                len(arr) == (4 if field == "rotation" else 3)
                and all(math.isfinite(x) for x in arr),
                f"Invalid {field} for {n}",
            )
        need(
            abs(sum(x * x for x in r["rotation"]) - 1) < 0.0001,
            f"Unnormalised orientation for {n}",
        )
        out.append(dict(r, parent=-1 if p is None else pos[p]))
    return out


def exact_order(values, keys):
    need(
        len(keys) == len(set(keys)) and set(values) == set(keys),
        "Serialization order is not a permutation",
    )
    return {k: values[k] for k in keys}


def combine(*groups):
    result = {}
    for group in groups:
        errors = result.keys() & group.keys()
        need(not errors, f"Conflicting definitions {list(errors)[:4]}")
        result.update(group)
    return result


def take_rows(parts, order, name):
    table = combine(*(names(p[name]) for p in parts))
    need(
        len(order) == len(set(order)) and set(order) == set(table),
        f"Invalid {name} order",
    )
    return [table[k] for k in order]


def compose(character, outfit, hair, rig, physics):
    body = copy.deepcopy(character["body"])
    for name, patch in rig["overrides"].items():
        need(
            name in body and set(patch) <= set(CHANNELS), f"Unknown body change {name}"
        )
        body[name].update(patch)
    targets = combine(body, character["support"], hair["bones"], rig["extras"])
    target = indexed(targets, rig["order"])
    source = character["source"]
    need(
        len(names(source)) == 150 and set(names(source)) == set(body),
        "The 150 human source and target names must agree",
    )
    require = set(targets)
    for d in character["twistDrivers"]:
        need(
            all(d[k] in require for k in ("start", "end", "helper"))
            and 0 <= d["ratio"] <= 1,
            "Unbound twist helper",
        )
    groups = character["physics"], hair["physics"], physics["groups"]
    rebuilt = dict(character["physicsDefaults"])
    for kind in ("chains", "colliders"):
        rebuilt[kind] = take_rows(groups, physics["order"][kind], kind)
    rebuilt["constraints"] = physics["constraints"]
    rebuilt = exact_order(rebuilt, physics["fields"])
    colliders = names(rebuilt["colliders"])
    for key, c in colliders.items():
        need(c["bone"] in require, f"Unattached collider {key}")
        need(
            c["shapeType"] == 1
            and c["radius"] > 0
            and c["height"] + 1.0e-6 >= 2 * c["radius"],
            f"Bad capsule {key}",
        )
    driven = set()
    for chain in rebuilt["chains"]:
        for name in chain.get("colliders", []):
            need(name in colliders, f"Missing collider {name} for {chain['name']}")
        need(len(chain["nodes"]) > 0, f"Empty motion chain {chain['name']}")
        for q in chain["nodes"]:
            need(
                q["bone"] in require
                and (q.get("child") is None or q["child"] in require),
                f"Unbound node in {chain['name']}: {q['bone']}",
            )
            need(q["bone"] not in driven, f"Duplicate dynamic driver {q['bone']}")
            driven.add(q["bone"])
            need(
                q["radiusBegin"] >= 0 and q["radiusEnd"] >= 0,
                "Invalid collision radius",
            )
    need(len(driven) <= 512, "Dynamic bone limit exceeded")
    pose = dict(
        character["defaults"],
        name=outfit["profile"],
        skinIds=[],
        source=source,
        target=target,
        bodyShape=outfit["bodyShape"],
        secondaryMotion=rebuilt,
        twistDrivers=character["twistDrivers"],
    )
    return exact_order(pose, outfit["poseFields"])


def skin_description(character, outfit):
    skin = dict(name=outfit["name"], face=character["events"])
    if outfit["parts"]:
        skin["parts"] = outfit["parts"]
    return exact_order(skin, outfit["skinFields"])


def split_glb(raw):
    need(
        raw[:4] == b"glTF" and struct.unpack_from("<II", raw, 4) == (2, len(raw)),
        "Invalid glTF 2 file",
    )
    size, kind = struct.unpack_from("<I4s", raw, 12)
    end = 20 + size
    need(
        kind == b"JSON"
        and raw[end + 4 : end + 8] == b"BIN\0"
        and struct.unpack_from("<I", raw, end)[0] == len(raw) - end - 8,
        "Invalid GLB sections",
    )
    import json

    return json.loads(raw[20:end]), bytearray(raw[end + 8 :])


def resolve_positions(meta, mesh):
    prim = mesh["primitives"][0]
    a = meta["accessors"][prim["attributes"]["POSITION"]]
    view = meta["bufferViews"][a["bufferView"]]
    need(
        a["componentType"] == 5126
        and a["type"] == "VEC3"
        and view.get("byteStride", 12) == 12
        and view.get("buffer", 0) == 0,
        "Contiguous float32 positions required",
    )
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    return a, start, a["count"]


def make_face(template, amount, palette, events):
    need(math.isfinite(amount) and 0 <= amount <= 30, "Neck lowering is in millimetres")
    meta, data = split_glb(template)
    drop = struct.unpack("<f", struct.pack("<f", amount * 0.001))[0]
    bases = {}
    need(
        [q["name"] for q in meta["meshes"]] == list(FACES),
        "Face, eyes and pizza meshes required, in order",
    )
    for mesh in meta["meshes"]:
        name = mesh["name"]
        a, start, count = resolve_positions(meta, mesh)
        keys = mesh["extras"]["targetNames"]
        same_id("Expression order", palette, keys)
        need(
            len(mesh["primitives"]) == 1
            and len(keys)
            == len(set(keys))
            == len(mesh["primitives"][0]["targets"])
            == 17,
            "Require all 17 morphs",
        )
        need(
            all(
                k in keys
                for values in events.values()
                for k in (values if isinstance(values, list) else [values])
            ),
            "Unknown expression in event map",
        )
        need(start + count * 12 <= len(data), "Truncated expression positions")
        lo, hi = [math.inf] * 3, [-math.inf] * 3
        for j in range(start, start + count * 12, 12):
            y = struct.unpack_from("<f", data, j + 4)[0]
            struct.pack_into("<f", data, j + 4, y - drop)
            for i, f in enumerate(struct.unpack_from("<3f", data, j)):
                lo[i] = min(lo[i], f)
                hi[i] = max(hi[i], f)
        a.update(min=lo, max=hi)
        bases[name] = bytes(data[start : start + count * 12])
    block = encode(meta, pretty=False)
    block += b" " * (-len(block) % 4)
    glb = (
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(block) + len(data), len(block), b"JSON"
        )
        + block
    )
    glb += struct.pack("<I4s", len(data), b"BIN\0") + data
    return glb, bases


def assign_positions(raw, positions):
    buf = bytearray(raw)
    sig, n, stride = struct.unpack_from("<4sII", buf, 0)
    need(
        sig == b"CCM1" and stride >= 64 and 12 * n == len(positions),
        "Expression mesh and body vertex count differ",
    )
    for i in range(n):
        off = 32 + i * stride
        buf[off : off + 12] = positions[i * 12 : i * 12 + 12]
    return bytes(buf)


def validate_hkx(target, hkx):
    rows = read_skeleton_hkx(hkx)
    same_id("Havok bone count", len(target), len(rows))
    for q, r in zip(target, rows):
        need(
            q["name"] == r["name"] and q["parent"] == r["parent"],
            f"Havok parent mismatch for {q['name']}",
        )
        for field in CHANNELS:
            need(
                max(abs(v - w) for v, w in zip(q[field], r[field])) < 0.000005,
                f"Havok {field} mismatch for {q['name']}",
            )


def build_character(core, recipe, outfit, work):
    ch = load(core / "character.json")
    get = lambda k: load(child(recipe, outfit[k]))
    hair, rig = get("hairRig"), get("outfitRig")
    profile = compose(ch, outfit, hair, rig, get("physics"))
    skin = skin_description(ch, outfit)
    glb, positions = make_face(
        (core / "face.glb").read_bytes(),
        outfit["lowerNeckMM"],
        ch["morphs"],
        ch["events"],
    )
    data = mkdir(work / "generated")
    for name in FACES:
        raw = assign_positions(
            (core / (name + ".ccmesh")).read_bytes(), positions[name]
        )
        write(data / (name + ".ccmesh"), raw)
    hints = combine(ch["eulerHints"], hair["eulerHints"], rig["eulerHints"])
    hints.update(rig["overrideHints"])
    write(data / "bind.bin", rest_transforms(profile["target"], hints))
    skeleton = data / "skeleton.hkx"
    write_skeleton_hkx(profile["target"], skeleton, core / "havok.type")
    validate_hkx(profile["target"], skeleton)
    write(work / "skin.json", encode(skin, eol=outfit["skinEol"]))
    write(work / "pose.json", encode(profile, eol=outfit["poseEol"]))
    write(work / "face.glb", glb)
    return profile
