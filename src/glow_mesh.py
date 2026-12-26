"""Shared mesh extraction and texture contracts for the two ruby build modes."""

import copy
import hashlib
import json
from pathlib import Path

import numpy as np

from mesh_io import j, meshes

# U bands in the ornament atlas are gold, silver, ruby, and leather, in that order.
MATERIAL = "CCS3_CrimsonGlow"
SHADER = "C[AMSN]_Glow"
RUBY_TRIANGLES = {"hd": 60, "bd": 76}
ORDER = ("hd", "bd", "am", "lg")
CHANNELS = {
    "C_AMSN__Glow_snp_Texture2D_2_AlbedoMap_0": "CCS3_Orn_D.tif",
    "C_AMSN__Glow_snp_Texture2D_0_MetallicMap_0": "CCS3_Orn_M.tif",
    "C_AMSN__Glow_snp_Texture2D_7_NormalMap_4": "CCS3_Orn_N.tif",
    "C_AMSN__Glow_snp_Texture2D_1_EmissiveMap": "CCS3_Orn_E.tif",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def select_rubies(vertices, triangles):
    u = vertices["uv"][:, 0]
    require(np.isfinite(u).all(), "Non-finite U")
    inlay = (u >= 0.50) & (u < 0.75)
    region = inlay[triangles]
    require(np.array_equal(region.any(1), region.all(1)), "A triangle crosses the inlay boundary")
    selected = region.all(1)
    require(selected.any() and not selected.all(), "Missing or unbounded inlay")
    return selected


def compact(vertices, triangles):
    original, reverse = np.unique(triangles.ravel(), return_inverse=True)
    indices = reverse.astype("<u4").reshape(-1, 3)
    require(np.array_equal(original[indices], triangles), "Reindexing changed triangle membership")
    return vertices[original], indices


def write_part(part, build, target):
    spec = j(build / "build" / (part + "_spec_full.json"))
    old_meshes = list(meshes(build / "export", part))
    require(len(old_meshes) == len(spec["meshes"]), "Mesh order mismatch")
    (index,) = [i for i, (mat, _, _) in enumerate(old_meshes) if mat == "CCS3_Ornament"]
    _, v, t = old_meshes[index]
    selected = select_rubies(v, t)
    count = int(selected.sum())
    require(count == RUBY_TRIANGLES[part], f"Unexpected {part} inlay size")
    original = spec["materials"][spec["meshes"][index]["material_index"]]
    channels = [copy.deepcopy(tx) for tx in original["textures"] if tx["type"] in CHANNELS]
    require(len(channels) == 4 and {x["type"]: x["path"] for x in channels} == CHANNELS, "Invalid atlas")
    spec["materials"].append({"name": MATERIAL, "mtd": MATERIAL + ".matxml", "textures": channels})
    other, faces = compact(v, t[~selected])
    gems, facets = compact(v, t[selected])
    require(len(gems) + len(other) == len(v), "A vertex belongs to more than one material")
    old_meshes[index] = (original["name"], other, faces)
    old_meshes.append((MATERIAL, gems, facets))
    spec["meshes"][index].update(vert_count=len(other), idx_count=faces.size)
    spec["meshes"].append(
        {
            "material_index": len(spec["materials"]) - 1,
            "vert_count": len(gems),
            "idx_count": facets.size,
            "cull_backfaces": False,
        }
    )
    spec_path = target / (part + "_spec.json")
    geom = target / (part + "_geom.bin")
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    with geom.open("wb") as fp:
        for _, vv, tt in old_meshes:
            fp.write(vv.tobytes())
            fp.write(tt.tobytes())
    return spec_path, geom, count
