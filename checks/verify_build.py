"""Check the published four parts, measured joints and optional reference export."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

import numpy as np
from intersection import bind_world, load_geometry, read

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("hd", "bd", "am", "lg")
NAME = "CC_Straitjacket"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def same_rig(expected, candidate):
    def identity(nodes):
        return [(b["name"], b["parent"]) for b in nodes]

    require(identity(expected) == identity(candidate), "Joint name or parent changed")
    delta = np.max(np.abs(bind_world(expected) - bind_world(candidate)))
    require(delta < 1e-5, f"Maximum world transform error {delta}")
    return float(delta)


def payload(file):
    with zipfile.ZipFile(file) as z:
        names = [f"parts/{s}_m_7163.partsbnd.dcx" for s in PARTS]
        require(sorted(z.namelist()) == sorted(names), "Unexpected or duplicate ZIP member")
        require(z.testzip() is None, "ZIP integrity failure")
        return {k: hashlib.sha256(z.read(k)).hexdigest() for k in names}


def validate(compare=None):
    build = ROOT / "build/revised"
    output = ROOT / "dist"
    profile = read(output / (NAME + ".json"))
    targets = profile["target"]
    require(not profile["skinIds"], "A published template must not bind a player's slots")
    require(len(targets) == 280 and len(profile["source"]) == 150, "Unexpected skeleton")
    physics = profile["secondaryMotion"]
    owned = [n["bone"] for c in physics["chains"] for n in c["nodes"]]
    require(len(owned) == len(set(owned)) == 129, "Unexpected physical bone set")
    require(len(physics["colliders"]) == 35, "Unexpected collider set")
    require(all(c["shapeType"] == 1 for c in physics["colliders"]), "Non-capsule shape")
    meshes = load_geometry(build / "export")
    for key, (v, t) in meshes.items():
        require(v["i"].max() <= 245 and len(t) > 0, key + " vertex layout")
        require(np.isfinite(v["normal"]).all() and np.isfinite(v["tangent"]).all(), key + " shading")
    checksums = payload(output / (NAME + ".zip"))
    if compare:
        require(
            (output / (NAME + ".json")).read_bytes() == (compare / (NAME + ".json")).read_bytes(),
            "Profile is not byte-identical",
        )
        require(payload(compare / (NAME + ".zip")) == checksums, "A part changed")
    report = read(build / "verify/rig-report.json")
    errors = {}
    for s in PARTS:
        require(set(report[s]) == {"flver", "hkx"}, "Missing independent readback")
        errors[s] = {fmt: same_rig(targets, report[s][fmt]) for fmt in ("flver", "hkx")}
        p = build / "verify/readback" / (s + "_m_7163.partsbnd.dcx")
        require(
            hashlib.sha256(p.read_bytes()).hexdigest() == checksums["parts/" + p.name],
            "ZIP differs from checked part " + s,
        )
    m = build / "verify/mounts.json"
    flver = build / "verify/readback/bd_m_7163-partsbnd-dcx/BD_M_7163.flver"
    subprocess.run([str(ROOT / ".local/bin/mount.exe"), str(m), str(flver)], check=True)
    dummies = read(m)[0]["dummies"]
    require(
        len(dummies) == 44 and all(d["parent"] == "MeshCarrier" and d["attachID"] >= 0 for d in dummies),
        "Check attachment frames",
    )
    return {
        "parts": checksums,
        "max_world_error": errors,
        "mounts": len(dummies),
        "triangles": sum(len(t) for v, t in meshes.values()),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--compare", type=Path, help="Known-good folder containing both ZIP and template")
    print(json.dumps(validate(cli.parse_args().compare), indent=2))
