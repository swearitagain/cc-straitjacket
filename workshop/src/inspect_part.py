"""Validate the rebuilt models by reading their exported geometry and skeletons."""

from pathlib import Path

from workio import load, need, same_id, sha


def inspect_part(out, part, expected, job):
    rec = load(out / "part.json")
    # Resolve the binder back to an editable, fully split mesh and compare each channel.
    need(
        [m["material"] for m in rec["meshes"]] == job["materials"],
        "Material table shifted",
    )
    need(
        [t["name"] for t in rec["textures"]] == job["textureNames"],
        "Texture table shifted",
    )
    same_id(
        "DDS bodies",
        [sha(Path(q)) for q in job["dds"]],
        [t["sha256"] for t in rec["textures"]],
    )
    for i, (src, desc) in enumerate(zip(job["geometry"], rec["meshes"], strict=True)):
        same_id(
            f"Mesh bytes in {part}/{i} {desc['material']}",
            sha(Path(src)),
            desc["sha256"],
        )
    same_id("Bind transform bytes", sha(Path(job["rest"])), sha(out / "rest.bin"))
    same_id("Skeleton", sha(Path(job["hkx"])), sha(out / "bind.hkx"))
    same_id(
        "Attachment coordinates", job["attachmentHash"], sha(out / "attachments.json")
    )
    fields = load(out / "nodes.json")
    same_id("Skeleton order", job["bones"], [q["name"] for q in fields])
    same_id("Parent map", job["parents"], [q["parent"] for q in fields])
    skin = {b for m in rec["meshes"] for b in m["bones"]} & {"L_Hand", "R_Hand"}
    same_id("Hands in " + part, 2 if job["ownsHands"] else 0, len(skin))
    need(
        all(
            ("_M_" + str(job["renameTo"])) in member.upper()
            for member in rec["members"]
        ),
        "Internal member still targets another outfit",
    )
    if expected:
        for key in ("flver", "tpf", "animation", "hkx", "members"):
            same_id(part + "/" + key, expected[key], rec[key])
        same_id("Nodes", expected["joints"], sha(out / "nodes.json"))
        same_id("Meshes", expected["geometry"], [m["sha256"] for m in rec["meshes"]])
        same_id(
            "Textures", expected["textures"], [m["sha256"] for m in rec["textures"]]
        )
    return {
        "raw": rec["original"],
        "geometry": rec["flver"],
        "maps": rec["tpf"],
        "skeleton": rec["hkx"],
        "meshCount": len(rec["meshes"]),
        "ddsCount": len(rec["textures"]),
        "dummies": len(load(out / "attachments.json")),
        "vertices": sum(t["vertices"] for t in rec["meshes"]),
        "hands": sorted(skin),
    }
