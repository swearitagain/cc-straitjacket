"""Read-only checks on the finished ZIP, its four packed parts and shader settings."""

import argparse
import hashlib
import json
import math
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from verify_build import require

from glow import CHANNELS, MATERIAL, ORDER, RUBY_TRIANGLES, digest, inspect_material
from glow_switch import skin_note
from mesh_io import j, name
from nr_skin_core import run_cmd
from paths import BIN, BUILD, DIST, FLVER_INSPECT_EXE, WITCHY_EXE


def validate(folder):
    file = folder / (name + ".zip")
    audit = j(folder / "audit.json")
    require(digest(file) == audit["zip"], "ZIP does not match its audit")
    require(
        digest(folder / (name + ".json")) == digest(DIST / (name + ".json")) == audit["profile"],
        "Pose changed",
    )
    mat = "material/" + MATERIAL + ".matbin"
    names = [f"parts/{part}_m_7163.partsbnd.dcx" for part in ORDER]
    switch = "switch" in audit
    altered = {"bd", "am"} if switch else set(RUBY_TRIANGLES)
    emitting = {"am"} if switch else set(RUBY_TRIANGLES)
    result = {}
    with (
        zipfile.ZipFile(file) as z,
        zipfile.ZipFile(DIST / (name + ".zip")) as base,
        tempfile.TemporaryDirectory(dir=BUILD) as tmp,
    ):
        require(
            sorted(z.namelist()) == sorted(names + [mat] + (["skin.json"] if switch else []))
            and z.testzip() is None,
            "ZIP member mismatch",
        )
        if switch:
            note = z.read("skin.json")
            require(
                note == skin_note() and hashlib.sha256(note).hexdigest() == audit["switch"],
                "Switch settings mismatch",
            )
        blob = z.read(mat)
        require(hashlib.sha256(blob).hexdigest() == audit["material"], "Material checksum mismatch")
        params, slots = inspect_material(blob)
        require({k: v[1] for k, v in slots.items()} == CHANNELS, "Invalid material defaults")
        require(
            all(math.isclose(v, audit["halo"], rel_tol=1e-6) for v in params["g_GlowScale"]),
            "Unexpected glow scale",
        )
        require(
            math.isclose(params["C_AMSN__Glow_snp_0_float_1"][0], audit["strength"], rel_tol=1e-6),
            "Unexpected emission",
        )
        result["material"] = params
        for n, part in zip(names, ORDER):
            data = z.read(n)
            require(
                hashlib.sha256(data).hexdigest() == audit["parts"][part]["sha256"], "Unexpected DCX " + part
            )
            if part not in altered:
                require(data == base.read(n), "Unrelated geometry changed")
                result[part] = {"changed": False}
                continue
            path = Path(tmp) / Path(n).name
            path.write_bytes(data)
            run_cmd([str(WITCHY_EXE), "-s", str(path)])
            unpacked = path.parent / (part + "_m_7163-partsbnd-dcx")
            ref = BUILD / "revised/build" / unpacked.name
            stem = part.upper() + "_M_7163"
            for ext in (".anibnd", ".tpf"):
                require(
                    digest(unpacked / (stem + ext)) == digest(ref / (stem + ext)),
                    "Skeleton or TPF mismatch",
                )

            def inspect(source, stem=stem, part=part):
                mesh = source / (stem + ".flver")
                out = Path(tmp) / ("nodes-" + part + ".json")
                desc = run_cmd([str(FLVER_INSPECT_EXE), str(mesh), "--bones-json", str(out)])
                mounts = Path(tmp) / ("mounts-" + part + ".json")
                run_cmd([str(BIN / "mount.exe"), str(mounts), str(mesh)])
                return j(out), j(mounts)[0]["dummies"], desc

            nb, mb, log = inspect(unpacked)
            na, ma, _ = inspect(ref)
            require(na == nb and ma == mb, "FLVER skeleton or equipment anchors changed")
            require(len(nb) == 280 and len(mb) == (44 if part == "bd" else 0), "Unexpected layout")
            require(
                digest(unpacked / (stem + ".flver")) == audit["parts"][part]["flver"], "Unexpected FLVER"
            )
            key = "MTD=" + MATERIAL + ".matxml"
            require(log.count(key) == int(part in emitting), "Unexpected glow assignment")
            count = 0
            if part in emitting:
                section = log.split(key)[1].split("--- GXLists")[0]
                require(
                    section.count("Tex Type=") == 4
                    and all("Tex Type=" + k + " Path=" + v in section for k, v in CHANNELS.items()),
                    "Invalid FLVER texture references",
                )
                count = sum(RUBY_TRIANGLES.values()) if switch else RUBY_TRIANGLES[part]
                require(count == audit["parts"][part]["triangles"], "Wrong inlay count")
            result[part] = {
                "changed": True,
                "joints": len(nb),
                "anchors": len(mb),
                "inlay_faces": count,
            }
        if switch:

            def mesh_at(root, p):
                return root / f"{p}_m_7163-partsbnd-dcx" / (p.upper() + "_M_7163.flver")

            base_meshes = [mesh_at(BUILD / "revised/build", p) for p in ("hd", "bd", "am")]
            new_meshes = [mesh_at(Path(tmp), p) for p in ("bd", "am")]
            result["layer"] = run_cmd(
                list(map(str, [BIN / "verify_layer.exe", *base_meshes, *new_meshes]))
            ).strip()
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--switch", action="store_true")
    args = cli.parse_args()
    print(json.dumps(validate(DIST / ("glow-switch" if args.switch else "glow")), indent=2))
