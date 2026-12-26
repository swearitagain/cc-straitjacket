"""Read-only checks on the finished ZIP, its four packed parts and shader settings."""

from pathlib import Path
import sys
import hashlib
import zipfile
import tempfile
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from paths import BUILD, DIST, WITCHY_EXE, FLVER_INSPECT_EXE, BIN
from mesh_io import j, name
from glow import MATERIAL, RUBY_TRIANGLES, CHANNELS, ORDER, inspect_material, digest
from nr_skin_core import run_cmd
from verify_build import require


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
    result = {}
    with (
        zipfile.ZipFile(file) as z,
        zipfile.ZipFile(DIST / (name + ".zip")) as base,
        tempfile.TemporaryDirectory(dir=BUILD) as tmp,
    ):
        require(
            sorted(z.namelist()) == sorted(names + [mat]) and z.testzip() is None, "ZIP member mismatch"
        )
        blob = z.read(mat)
        require(hashlib.sha256(blob).hexdigest() == audit["material"], "Material checksum mismatch")
        params, slots = inspect_material(blob)
        require({k: v[1] for k, v in slots.items()} == CHANNELS, "Invalid material defaults")
        result["material"] = params
        for n, part in zip(names, ORDER):
            data = z.read(n)
            require(
                hashlib.sha256(data).hexdigest() == audit["parts"][part]["sha256"], "Unexpected DCX " + part
            )
            if part not in RUBY_TRIANGLES:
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

            def inspect(source):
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
            require(log.count(key) == 1, "Missing glow assignment")
            section = log.split(key)[1].split("--- GXLists")[0]
            require(
                section.count("Tex Type=") == 4
                and all("Tex Type=" + k + " Path=" + v in section for k, v in CHANNELS.items()),
                "Invalid FLVER texture references",
            )
            result[part] = {
                "changed": True,
                "joints": len(nb),
                "anchors": len(mb),
                "inlay_faces": audit["parts"][part]["triangles"],
            }
    return result


if __name__ == "__main__":
    print(json.dumps(validate(DIST / "glow"), indent=2))
