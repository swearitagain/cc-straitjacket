"""Build a wardrobe-adjustable material for the two ruby inlays on a verified white outfit."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import tempfile
import zipfile

import numpy as np

import nr_skin_core as core
from mesh_io import j, meshes, name
from paths import BIN, BUILD, DIST, FLVER_BUILD_EXE, REF_UNPACKED, WITCHY_EXE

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
GENERATOR_SHA256 = "478634cebaa76884b972e71218c2b2d984e57cfc99917b5c915d147307d103f0"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def text_at(raw, index):
    require(0 <= index < len(raw) and not index % 2, "Invalid UTF-16 offset")
    end = index
    while end + 1 < len(raw) and raw[end : end + 2] != b"\0\0":
        end += 2
    require(end + 1 < len(raw), "Truncated string")
    return raw[index:end].decode("utf-16-le")


def inspect_material(raw):
    require(raw[:4] == b"MAB\0" and 56 <= len(raw) <= 1024**2, "Invalid MATBIN")
    version, shader, source, _, nparams, nsamplers = struct.unpack_from("<iqqIii", raw, 4)
    require(version == 2 and nparams in range(1, 256) and nsamplers == 4, "Unexpected MATBIN header")
    require(
        text_at(raw, shader) == SHADER + ".spx" and text_at(raw, source) == MATERIAL + ".matxml",
        "Unexpected shader or material name",
    )
    values = {}
    fields = {
        "GXFT_Emissive": (0, "<?"),
        "g_GlowScale": (11, "<4f"),
        "C_AMSN__Glow_snp_0_float_1": (8, "<f"),
    }
    for i in range(nparams):
        key, val, _, kind = struct.unpack_from("<qqIi", raw, 56 + i * 40)
        k = text_at(raw, key)
        if k in fields:
            require(kind == fields[k][0] and val >= 0, "Invalid parameter " + k)
            values[k] = struct.unpack_from(fields[k][1], raw, val)
    require(
        set(fields) == set(values) and values["GXFT_Emissive"] == (True,), "Missing emissive parameters"
    )
    require(all(0 < v <= 4 for v in values["g_GlowScale"]), "Invalid glow scale")
    require(0 < values["C_AMSN__Glow_snp_0_float_1"][0] <= 1, "Invalid emissive strength")
    slots = {}
    for i in range(nsamplers):
        key, path = struct.unpack_from("<qq", raw, 56 + 40 * nparams + 48 * i)
        slots[text_at(raw, key)] = (path, text_at(raw, path))
    require(slots.keys() == CHANNELS.keys(), "Sampler names mismatch")
    return values, slots


def make_material(work, strength, halo):
    require(math.isfinite(strength) and 0 < strength <= 1, "Strength must be in (0, 1]")
    require(math.isfinite(halo) and 0 < halo <= 4, "Halo must be in (0, 4]")
    generator = BIN / "make_matbin.py"
    require(
        digest(generator) == GENERATOR_SHA256,
        "Unexpected workshop tool. See README for the tested version.",
    )
    core.run_cmd(
        [
            str(core.PYTHON_EXE),
            "-I",
            str(generator),
            MATERIAL,
            "-o",
            str(work),
            "--color",
            "1",
            "0.88",
            "0.86",
            "--strength",
            str(strength),
            "--halo",
            str(halo),
        ]
    )
    path = work / (MATERIAL + ".matbin")
    raw = bytearray(path.read_bytes())
    # Use the exact same four textures in the shader defaults and FLVER. No new texture files.
    _, slots = inspect_material(raw)
    for key, (pos, old) in slots.items():
        new = CHANNELS[key]
        require(len(new) <= len(old), "Sampler path cannot fit")
        raw[pos : pos + 2 * len(old)] = new.ljust(len(old), "\0").encode("utf-16-le")
    values, slots = inspect_material(raw)
    require({k: v[1] for k, v in slots.items()} == CHANNELS, "Atlas paths mismatch")
    require(all(math.isclose(v, halo, rel_tol=1e-6) for v in values["g_GlowScale"]), "Halo readback failed")
    require(
        math.isclose(values["C_AMSN__Glow_snp_0_float_1"][0], strength, rel_tol=1e-6),
        "Strength readback failed",
    )
    path.write_bytes(raw)
    return path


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
    spec["materials"].append(dict(name=MATERIAL, mtd=MATERIAL + ".matxml", textures=channels))
    other, faces = compact(v, t[~selected])
    gems, facets = compact(v, t[selected])
    require(len(gems) + len(other) == len(v), "A vertex belongs to more than one material")
    old_meshes[index] = (original["name"], other, faces)
    old_meshes.append((MATERIAL, gems, facets))
    spec["meshes"][index].update(vert_count=len(other), idx_count=faces.size)
    spec["meshes"].append(
        dict(
            material_index=len(spec["materials"]) - 1,
            vert_count=len(gems),
            idx_count=facets.size,
            cull_backfaces=False,
        )
    )
    spec_path = target / (part + "_spec.json")
    geom = target / (part + "_geom.bin")
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    with geom.open("wb") as fp:
        for _, vv, tt in old_meshes:
            fp.write(vv.tobytes())
            fp.write(tt.tobytes())
    return spec_path, geom, count


def generate_part(part, build, stage):
    spec, geom, count = write_part(part, build, stage)
    stem = part + "_m_7163"
    upper = stem.upper()
    filename = stem + ".partsbnd.dcx"
    baseline = build / "build" / (stem + "-partsbnd-dcx")
    bnd = stage / baseline.name
    bnd.mkdir()
    for f in [upper + ".tpf", upper + ".anibnd", "_witchy-bnd4.xml"]:
        shutil.copyfile(baseline / f, bnd / f)
    template = REF_UNPACKED / (part + "_m_7800-partsbnd-dcx") / (part.upper() + "_M_7800.flver")
    mesh = upper + ".flver"
    core.run_cmd(list(map(str, [FLVER_BUILD_EXE, spec, geom, template, bnd / mesh])))
    core.run_cmd([str(WITCHY_EXE), "-s", str(bnd)])
    check = stage / "readback"
    check.mkdir(exist_ok=True)
    packed = stage / filename
    shutil.copyfile(packed, check / filename)
    core.run_cmd([str(WITCHY_EXE), "-s", str(check / filename)])
    unpacked = check / bnd.name
    for suffix in (".anibnd", ".tpf"):
        require(
            digest(unpacked / (upper + suffix)) == digest(baseline / (upper + suffix)),
            "Skeleton or atlas changed",
        )
    require(digest(unpacked / mesh) == digest(bnd / mesh), "Packed mesh mismatch")
    log = core.run_cmd([str(core.FLVER_INSPECT_EXE), str(unpacked / mesh)])
    require(log.count("MTD=" + MATERIAL + ".matxml") == 1, "Expected a single ruby material")
    for k, v in CHANNELS.items():
        require("Tex Type=" + k + " Path=" + v in log, "Missing material channel " + k)
    return packed, dict(
        triangles=count,
        flver=digest(unpacked / mesh),
        tpf=digest(unpacked / (upper + ".tpf")),
        anibnd=digest(unpacked / (upper + ".anibnd")),
    )


def create(strength=0.055, halo=0.36):
    build = BUILD / "revised"
    seed = DIST / (name + ".zip")
    profile = DIST / (name + ".json")
    require(digest(profile) == digest(build / "candidate.json"), "Run rebuild.py --package first")
    output = DIST / "glow"
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="glow-", dir=BUILD) as tmp:
        work = Path(tmp)
        mat = make_material(work, strength, halo)
        bundle = work / (name + ".zip")
        audit = {
            "strength": strength,
            "halo": halo,
            "material": digest(mat),
            "profile": digest(profile),
            "parts": {},
        }
        with (
            zipfile.ZipFile(seed) as base,
            zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as z,
        ):
            for part in ORDER:
                f = part + "_m_7163.partsbnd.dcx"
                old = build / "build" / f
                require(
                    hashlib.sha256(base.read("parts/" + f)).hexdigest() == digest(old), "Stale baseline DCX"
                )
                src = old
                if part in RUBY_TRIANGLES:
                    src, audit["parts"][part] = generate_part(part, build, work)
                else:
                    audit["parts"][part] = {"unchanged": True}
                audit["parts"][part]["sha256"] = digest(src)
                z.writestr("parts/" + f, src.read_bytes())
            z.writestr("material/" + mat.name, mat.read_bytes())
        with zipfile.ZipFile(bundle) as z:
            require(len(z.namelist()) == 5 and z.testzip() is None, "Invalid workshop ZIP")
        audit["zip"] = digest(bundle)
        for p in [bundle, profile]:
            temp = output / (p.name + ".tmp")
            shutil.copyfile(p, temp)
            temp.replace(output / p.name)
        (output / "audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--strength", type=float, default=0.055)
    cli.add_argument("--halo", type=float, default=0.36)
    args = cli.parse_args()
    create(args.strength, args.halo)
