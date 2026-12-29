"""Combine legs and shoes with the clothing and reserve detachable slots for accessories."""

import copy
import json
import tempfile
import zipfile
from pathlib import Path

import assembly
from character import indexed, named
from inspect_part import inspect_part
from workio import (
    ART,
    MODEL,
    dump,
    encode,
    load,
    mkdir,
    need,
    run,
    same_id,
    sha,
    unpack_file,
    write,
)

CUT = ART / "tools/Cut.exe"


def merge_clothing(root, desc, target, *, character_builder=None):
    """Build a single body module from the editable body and leg source meshes."""
    parts = assembly.load_parts(MODEL, root, desc)

    def layout(key):
        o = parts[key]
        return dict(
            mesh=str(MODEL / o["layout"]),
            **{n: str(MODEL / o["quality"][n]["layout"]) for n in ["near", "far"]},
        )

    job = layout("bd")
    job["dst"] = job.pop("mesh")
    job["selected"] = [
        dict(**layout(s), index=j)
        for s in ["bd", "lg"]
        for j in range(len(parts[s]["geometry"]))
    ]
    merged = copy.deepcopy(parts["bd"])
    merged["geometry"].extend(parts["lg"]["geometry"])
    same_id("leg attachment list", sha(b"[]"), parts["lg"]["attachmentHash"])
    job.update(
        outMesh=str(target / "merged.layout"),
        outNear=str(target / "near.layout"),
        outFar=str(target / "far.layout"),
    )
    dump(target / "cut.json", job)
    maps = json.loads(run(CUT, "cut", target / "cut.json"))
    mat = json.loads(run(CUT, job["outMesh"]))
    same_id(
        "material order",
        [q["name"] for q in merged["geometry"]],
        [q["name"] for q in mat],
    )
    need(all(a["material"] == a["index"] for a in mat), "Ambiguous material order")
    builder = character_builder or assembly.fill_character
    profile = builder(MODEL, MODEL / "core", root, desc, target)
    if "lg" in desc["parts"]:
        skin = load(target / "skin.json")
        del skin["parts"]["lg"]
        write(target / "skin.json", encode(skin, eol=desc["skinEol"]))
    jobs = {}
    for level in ["near", "far"]:
        textures = {}
        for slot in ["bd", "lg"]:
            for item in parts[slot]["quality"][level]["textures"]:
                previous = textures.setdefault(item["name"], item)
                same_id("duplicate material", previous["source"], item["source"])
        merged["quality"][level]["textures"] = [textures[n] for n in maps["names"]]
        spec = assembly.native_job(MODEL, target, desc, merged, level, profile)
        spec.update(layout=job["outMesh"], textures=job["out" + level.title()])
        name = "bd_m_" + str(desc["sourceModel"]) + ("_l" if level == "far" else "")
        assembly.build_part(target, name, spec)
        jobs["parts/" + name + ".partsbnd.dcx"] = spec
    return jobs


def rebuild(source, out, root, desc):
    target = mkdir(out / desc["id"])
    archive = source / (desc["profile"] + ".zip")
    report = load(source / "build.json")
    pose = source / (desc["profile"] + ".json")
    for k, path in [
        ("skin", archive),
        ("pose", pose),
        ("portrait", source / "portrait.png"),
    ]:
        same_id(k, report[k], sha(path))
    same_id(
        "outfit recipe",
        report["sourceHash"],
        assembly.source_hash(MODEL, MODEL / "core", root, desc),
    )
    dest = target / archive.name
    separate = desc["parts"].get("lg", {}).get("removable", False)
    if separate:
        write(dest, archive.read_bytes())
    else:
        with tempfile.TemporaryDirectory(dir=mkdir(ART / "scratch")) as temp:
            work = Path(temp)
            jobs = merge_clothing(root, desc, work)
            same_id("pose during merge", sha(pose), sha(work / "pose.json"))
            new = work / "out.zip"
            with zipfile.ZipFile(archive) as base, zipfile.ZipFile(new, "w") as z:
                for item in base.infolist():
                    name = item.filename
                    if not name.startswith("parts/lg_"):
                        data = (
                            (work / name).read_bytes()
                            if name in jobs or name == "skin.json"
                            else base.read(name)
                        )
                        z.writestr(item, data)
            with zipfile.ZipFile(new) as z:
                same_id("face", (work / "face.glb").read_bytes(), z.read("face.glb"))
                for member, spec in jobs.items():
                    data = unpack_file(z, member, mkdir(work / "check"))
                    inspect_part(data, "bd", None, spec)
            write(dest, new.read_bytes())
    with zipfile.ZipFile(dest) as z:
        need(z.testzip() is None, "ZIP integrity")
        same_id(
            "part count",
            8 if separate else 6,
            sum(n.startswith("parts/") for n in z.namelist()),
        )
    return dest, load(pose), source / "portrait.png"


def common_order(profiles):
    """Maintain a common target palette while retaining each model's exact joint hierarchy."""
    shared, families = {}, {}
    for profile in profiles.values():
        for key, record in named(profile["target"]).items():
            same_id(key, shared.setdefault(key, record)["parent"], record["parent"])
        order = tuple(t["name"] for t in profile["target"])
        parents = [t["parent"] for t in profile["target"]]
        same_id("parent sequence", families.setdefault(order, parents), parents)
    result = {}
    for outfit, profile in profiles.items():
        own = named(profile["target"])
        target = indexed({**shared, **own}, list(shared))
        result[outfit] = dict(
            profile,
            target=target,
            partBoneOrders=[list(o) for o in families],
            partBoneParents=list(families.values()),
        )
    return result
