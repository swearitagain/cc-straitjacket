"""A single-slot on/off option for builds where the wardrobe's post-light path is unavailable."""

import json

import numpy as np

from glow_mesh import (
    CHANNELS,
    MATERIAL,
    RUBY_TRIANGLES,
    compact,
    digest,
    require,
    select_rubies,
)
from mesh_io import j, meshes, name

LABEL = "红宝石光晕"


def skin_note():
    note = {"name": name, "parts": {"am": {"name": LABEL, "removable": True}}}
    return (json.dumps(note, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def lift(vertices, part):
    """Offset the original facets as a rigid unit, preserving seams, normals and weights."""
    # Front normals for this particular brooch and pin in bind space, in metres.
    front = np.array({"hd": (0.829, -0.141, -0.541), "bd": (-0.124, -0.615, -0.779)}[part])
    front /= np.linalg.norm(front)
    # Check the thin axis before lifting, in case the master has since been reoriented.
    points = vertices["p"].astype(float)
    _, _, axes = np.linalg.svd(points - points.mean(0), full_matrices=False)
    require(abs(axes[-1] @ front) > 0.995, "Unexpected ruby orientation")
    layer = vertices.copy()
    layer["p"] += front * (0.00027 if part == "hd" else 0.00036)
    return layer


def load(build, part):
    spec = j(build / "build" / (part + "_spec_full.json"))
    blocks = list(meshes(build / "export", part))
    require(len(blocks) == len(spec["meshes"]), "Inconsistent part mesh count")
    for (material, v, t), meta in zip(blocks, spec["meshes"]):
        require(material == spec["materials"][meta["material_index"]]["name"], "Material order changed")
        require(len(v) == meta["vert_count"] and t.size == meta["idx_count"], "Stale exported mesh")
    return spec, blocks


def layouts(build):
    body, torso = load(build, "bd")
    arms, sleeves = load(build, "am")
    head, hair = load(build, "hd")
    require(arms["nodes"] == body["nodes"] == head["nodes"], "Source nodes differ")
    require(arms["materials"] == body["materials"], "Sleeve and torso shaders differ")
    require(arms["height_scale"] == body["height_scale"] == head["height_scale"], "Scale mismatch")

    def atlas(part):
        return build / "build" / (part + "_m_7163-partsbnd-dcx") / (part.upper() + "_M_7163.tpf")

    require(digest(atlas("am")) == digest(atlas("bd")), "Cannot move sleeves across different atlases")
    pieces = []
    for part, spec, blocks in [("hd", head, hair), ("bd", body, torso)]:
        (index,) = [i for i, (mat, _, _) in enumerate(blocks) if mat == "CCS3_Ornament"]
        mat = spec["materials"][spec["meshes"][index]["material_index"]]
        slots = [t for t in mat["textures"] if t["type"] in CHANNELS]
        require(len(slots) == 4 and {t["type"]: t["path"] for t in slots} == CHANNELS, "Wrong atlas")
        _, v, t = blocks[index]
        gems, facets = compact(v, t[select_rubies(v, t)])
        require(len(facets) == RUBY_TRIANGLES[part], "Gem topology changed")
        pieces.append((MATERIAL, lift(gems, part), facets))

    # Both pieces use identical nodes, materials and textures. Preserve every original
    # mesh verbatim, with the same local vertex indices, so hiding AM leaves full arms.
    body["meshes"] = body["meshes"] + arms["meshes"]
    arms["materials"] = [{"name": MATERIAL, "mtd": MATERIAL + ".matxml", "textures": slots}]
    arms["meshes"] = [
        {"material_index": 0, "vert_count": len(v), "idx_count": t.size, "cull_backfaces": False}
        for _, v, t in pieces
    ]
    return {"bd": (body, torso + sleeves), "am": (arms, pieces)}


def write_switch_part(part, build, target):
    spec, blocks = layouts(build)[part]
    spec_path = target / (part + "_spec.json")
    geom = target / (part + "_geom.bin")
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    with geom.open("wb") as fp:
        for _, v, t in blocks:
            fp.write(v.tobytes())
            fp.write(t.tobytes())
    return spec_path, geom, sum(len(t) for _, _, t in blocks)
