"""Build a wardrobe-adjustable material for the two ruby inlays on a verified white outfit."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import struct
import tempfile
import zipfile
from pathlib import Path

import nr_skin_core as core
from glow_mesh import (
    CHANNELS,
    MATERIAL,
    ORDER,
    RUBY_TRIANGLES,
    SHADER,
    digest,
    require,
    write_part,
)
from glow_switch import skin_note, write_switch_part
from mesh_io import name
from paths import BIN, BUILD, DIST, FLVER_BUILD_EXE, REF_UNPACKED, WITCHY_EXE

GENERATOR_SHA256 = "478634cebaa76884b972e71218c2b2d984e57cfc99917b5c915d147307d103f0"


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


def generate_part(part, build, stage, *, writer=write_part, glowing=True):
    spec, geom, count = writer(part, build, stage)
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
    require(log.count("MTD=" + MATERIAL + ".matxml") == int(glowing), "Unexpected ruby material count")
    if glowing:
        for k, v in CHANNELS.items():
            require("Tex Type=" + k + " Path=" + v in log, "Missing material channel " + k)
    return packed, {
        "triangles": count,
        "flver": digest(unpacked / mesh),
        "tpf": digest(unpacked / (upper + ".tpf")),
        "anibnd": digest(unpacked / (upper + ".anibnd")),
    }


def add_entry(archive, member, raw):
    # Do not let the wall clock or OS change otherwise identical distribution files.
    info = zipfile.ZipInfo(member, (1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def create(strength=None, halo=None, *, switch=False):
    strength = strength if strength is not None else (0.20 if switch else 0.23)
    halo = halo if halo is not None else (1.25 if switch else 1.40)
    build = BUILD / "revised"
    seed = DIST / (name + ".zip")
    profile = DIST / (name + ".json")
    require(digest(profile) == digest(build / "candidate.json"), "Run rebuild.py --package first")
    output = DIST / ("glow-switch" if switch else "glow")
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
                if switch and part in ("am", "bd"):
                    src, audit["parts"][part] = generate_part(
                        part, build, work, writer=write_switch_part, glowing=part == "am"
                    )
                elif not switch and part in RUBY_TRIANGLES:
                    src, audit["parts"][part] = generate_part(part, build, work)
                else:
                    audit["parts"][part] = {"unchanged": True}
                audit["parts"][part]["sha256"] = digest(src)
                add_entry(z, "parts/" + f, src.read_bytes())
            add_entry(z, "material/" + mat.name, mat.read_bytes())
            if switch:
                note = skin_note()
                audit["switch"] = hashlib.sha256(note).hexdigest()
                add_entry(z, "skin.json", note)
        with zipfile.ZipFile(bundle) as z:
            require(len(z.namelist()) == 5 + int(switch) and z.testzip() is None, "Invalid workshop ZIP")
        audit["zip"] = digest(bundle)
        for p in [bundle, profile]:
            temp = output / (p.name + ".tmp")
            shutil.copyfile(p, temp)
            temp.replace(output / p.name)
        (output / "audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--switch", action="store_true", help="Also allow in-game on/off using a removable layer"
    )
    cli.add_argument("--strength", type=float)
    cli.add_argument("--halo", type=float)
    args = cli.parse_args()
    create(args.strength, args.halo, switch=args.switch)
