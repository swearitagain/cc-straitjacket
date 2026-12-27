"""The production builder uses only the core, outfits and individual library assets."""

from __future__ import annotations

import concurrent.futures as futures
import copy
import json
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path

from character import FACES, build_character
from workio import (
    ART,
    BASE,
    EXE,
    MODEL,
    SLOTS,
    child,
    dump,
    encode,
    load,
    mkdir,
    names,
    need,
    run,
    same_id,
    sha,
    token,
    write,
    write_entry,
)


def validate(o):
    key = token(o["id"])
    need(o["schema"] == 1 and o["hero"] == -1, "Unsupported recipe")
    need(
        isinstance(o["sourceModel"], int) and 7155 <= o["sourceModel"] <= 7184,
        "Source model outside the 30 supported source numbers",
    )
    need(
        re.fullmatch(r"CC_[A-Za-z][A-Za-z0-9_]{0,47}", o["profile"]),
        f"Profile name for {key}",
    )
    need(
        o["name"].startswith("CC皮肤") and o["label"].strip(), "Display labels required"
    )
    need(
        set(o["pieces"]) == set(SLOTS) and set(o["parts"]) <= set(SLOTS),
        "Expected hd, bd, am and lg",
    )
    switch = {p for p, v in o["parts"].items() if v.get("removable", False)}
    need(
        switch in ({"am"}, set()) or (key == "gothic_witch" and switch == {"am", "lg"}),
        "Unexpected detachable part",
    )
    need(
        (o["hands"] == "bd" if switch else o["hands"] == "am"),
        f"{key} would lose hands toggling its accessory",
    )
    need(bool(o["amFeature"]) == bool(switch), "AM feature and part switch disagree")
    need(
        not o["hasGlowSwitch"] or (o["glow"] and switch),
        "Glow switch needs an independent accessory",
    )
    need(
        o["skinEol"] in ("\n", "\r\n") and o["poseEol"] in ("\n", "\r\n"),
        "Unsupported line endings",
    )
    need(
        o["bodyShape"]["arm"] > 0 and o["bodyShape"]["shoulder"] >= 0,
        "Invalid arm/shoulder fit",
    )
    need(
        isinstance(o["lowerNeckMM"], (int, float)) and 0 <= o["lowerNeckMM"] <= 30,
        "Invalid neck adjustment",
    )
    need(
        abs(o["lowerNeckMM"] - o.get("fittedAt", o["lowerNeckMM"])) <= 4,
        "New collar fitting required",
    )
    need(set(o.get("componentLayouts", {})) <= set(SLOTS), "Unknown part layout")
    return o


def resolve(model, sub, visited=()):
    directory = child(model, sub)
    need(
        directory not in visited and len(visited) < 8,
        "Circular or deep outfit inheritance",
    )
    spec = load(directory / "outfit.json")
    if "inherit" not in spec:
        return directory, validate(spec)
    template, o = resolve(model, spec["inherit"], (*visited, directory))
    need(
        set(spec)
        <= {
            "inherit",
            "id",
            "label",
            "name",
            "profile",
            "sourceModel",
            "legacyNames",
            "replace",
            "portraitAsset",
            "bodyShape",
            "notes",
            "componentAssets",
            "materialAssets",
            "componentLayouts",
            "lowerNeckMM",
        },
        "Use a complete module for skeleton or part-role changes",
    )
    o = copy.deepcopy(o)
    if "lowerNeckMM" in spec:
        o.setdefault("fitStyle", load(template / "outfit.json")["id"])
        o.setdefault("fittedAt", o["lowerNeckMM"])
    o["replace"] = {**o.get("replace", {}), **spec.get("replace", {})}
    for attr in ("componentAssets", "materialAssets", "componentLayouts"):
        o[attr] = {**o.get(attr, {}), **spec.get(attr, {})}
    o.update(
        {
            k: v
            for k, v in spec.items()
            if k
            not in (
                "inherit",
                "replace",
                "componentAssets",
                "materialAssets",
                "componentLayouts",
            )
        }
    )
    return template, validate(o)


def collection(edition="motion", model=MODEL):
    cfg = load(child(model, token(edition)) / "collection.json")
    need(cfg["schema"] == 1 and cfg["edition"] == edition, "Edition mismatch")
    core = child(model, cfg["core"])
    entries = {}
    used = {"sourceModel": set(), "profile": set(), "name": set()}
    for key, sub in cfg["outfits"].items():
        root, o = resolve(model, sub)
        same_id("outfit folder", token(key), o["id"])
        for field in used:
            v = str(o[field]).casefold()
            need(v not in used[field], f"Duplicate {field}: {o[field]}")
            used[field].add(v)
        entries[key] = (root, o)
    need(entries and len(entries) <= 30, "Invalid outfit count")
    return cfg, core, entries


def load_parts(model, root, o):
    # Geometry positions in the lists are stable even if a material is shared.
    parts = {}
    for slot, ref in o["pieces"].items():
        p = load(child(root, ref))
        patch = o.get("componentLayouts", {}).get(slot, {})
        need(
            set(patch) <= {"layout", "near", "far", "attachmentHash"},
            "Unsafe layout change",
        )
        for name, value in patch.items():
            if name in ("near", "far"):
                p["quality"][name]["layout"] = value
            else:
                p[name] = value
        same_id("slot", slot, p["slot"])
        need(
            p["codec"] == "DCX_KRAK" and p["animationCodec"] == "None",
            "Unsupported encoder",
        )
        need(
            set(p["quality"]) == {"near", "far"} and p["geometry"],
            "Both distances are required",
        )
        for q in p["quality"].values():
            names(q["textures"])
        parts[slot] = p
    for key, link in o.get("replace", {}).items():
        item = key.split("/")
        need(len(item) == 3 and item[0] in parts, f"Bad asset reference {key}")
        slot, kind, index = item
        p = parts[slot]
        if kind == "mesh":
            need(
                index.isdecimal()
                and int(index) < len(p["geometry"])
                and link.endswith(".ccmesh"),
                f"Bad geometry key {key}",
            )
            ref = p["geometry"][int(index)]
            need(
                not ref["source"].startswith("@face/"),
                "Change expressions through the shared character",
            )
        else:
            need(
                kind in ("near", "far") and link.endswith(".dds"),
                "Expected near or far DDS",
            )
            ref = names(p["quality"][kind]["textures"]).get(index)
            need(ref is not None, f"Missing texture name {key}")
        need(child(model, link).is_file(), f"Missing replacement {link}")
        ref["source"] = link
    assigned = []
    for slot, p in parts.items():
        for mesh in p["geometry"]:
            n = mesh["name"]
            if n in FACES:
                need(
                    slot == "hd" and mesh["source"] == "@face/" + n,
                    "Unbound head morph",
                )
                assigned.append(n)
            else:
                need(mesh["source"].endswith(".ccmesh"), "Expected geometry source")
    same_id("expression meshes", list(FACES), assigned)
    return parts


def contents(root, o):
    rows = load(child(root, o["archive"]))
    need(len(names(rows, "path")) == len(rows), "Duplicate archive name")
    expected = {
        f"parts/{s}_m_{o['sourceModel']}{q}.partsbnd.dcx"
        for s in SLOTS
        for q in ("", "_l")
    } | {"face.glb", "skin.json"}
    mats = []
    for row in rows:
        key = row["path"]
        if key.startswith("parts/"):
            need(
                re.fullmatch(r"parts/(am|lg|hd|bd)_m_\d{4}(_l)?\.partsbnd\.dcx", key),
                key,
            )
            row["path"] = re.sub(r"_m_\d{4}", "_m_" + str(o["sourceModel"]), key)
        elif key.startswith("material/"):
            need(re.fullmatch(r"material/[a-zA-Z_0-9.-]+\.matbin", key), key)
            mats.append(key)
    need(
        set(names(rows, "path")) == expected | set(mats),
        "Archive has absent or unsupported entries",
    )
    need(bool(mats) == o["glow"], "Missing or unexpected glow material")
    return rows, mats


def fill_character(model, core, root, o, work):
    # Inherited outfits may replace body-specific components independently.
    if o.get("componentAssets"):
        extra = o["componentAssets"]
        fields = {"hairRig", "outfitRig", "physics"}
        need(set(extra) <= fields, "Invalid rig component")
        local = mkdir(work / "rig")
        for key in fields:
            source = child(model, extra[key]) if key in extra else child(root, o[key])
            write(child(local, o[key]), source.read_bytes())
        base = local
    else:
        base = root
    profile = build_character(core, base, o, work)
    if "fittedAt" in o:
        from adjust import refit

        refit(model, work, o, load_parts(model, root, o), profile)
    return profile


def native_job(model, work, o, p, level, profile):
    asset = lambda path: str(child(model, path))
    q = p["quality"][level]
    gen = work / "generated"
    rows = p["geometry"]
    geoms = []
    for j, m in enumerate(rows):
        local = gen / (p["slot"] + f"-{j}.ccmesh")
        if m["source"].startswith("@face/"):
            geoms.append(str(gen / (m["name"] + ".ccmesh")))
        elif local.exists():
            geoms.append(str(local))
        else:
            geoms.append(asset(m["source"]))
    return dict(
        container=asset(p["container"]),
        animation=asset(p["animation"]),
        layout=asset(p["layout"]),
        textures=asset(q["layout"]),
        hkx=str(gen / "skeleton.hkx"),
        rest=str(gen / "bind.bin"),
        geometry=geoms,
        dds=[asset(t["source"]) for t in q["textures"]],
        materials=[m["name"] for m in rows],
        textureNames=[t["name"] for t in q["textures"]],
        bones=[x["name"] for x in profile["target"]],
        parents=[x["parent"] for x in profile["target"]],
        codec=p["codec"],
        animationCodec=p["animationCodec"],
        attachmentHash=p["attachmentHash"],
        renameFrom=p["model"],
        renameTo=o["sourceModel"],
        profileFrom=p["profile"],
        profileTo=o["profile"],
        handOwner=o["hands"],
        ownsHands=p["slot"] == o["hands"],
        extendBounds=p["model"] != o["sourceModel"] or "fittedAt" in o,
    )


def source_hash(model, core, root, o):
    """Identify only reachable inputs, so edits to one outfit never invalidate its siblings."""
    plan, mats = contents(root, o)
    pieces = load_parts(model, root, o)
    inputs = set()
    for field in ("physics", "outfitRig", "hairRig"):
        ref = o.get("componentAssets", {}).get(field)
        inputs.add(child(model, ref) if ref else child(root, o[field]))
    inputs.add(
        child(model, o["portraitAsset"])
        if "portraitAsset" in o
        else child(root, o["portrait"])
    )
    for leaf in mats:
        alt = o.get("materialAssets", {}).get(leaf)
        inputs.add(child(model, alt) if alt else child(root, leaf))
    for p in pieces.values():
        for field in ("layout", "container", "animation"):
            inputs.add(child(model, p[field]))
        for m in p["geometry"]:
            if not m["source"].startswith("@face/"):
                inputs.add(child(model, m["source"]))
        for qual in p["quality"].values():
            inputs.add(child(model, qual["layout"]))
            inputs.update(child(model, t["source"]) for t in qual["textures"])
    core_hashes = {f.name: sha(f) for f in sorted(core.iterdir()) if f.is_file()}
    refs = {p.relative_to(model).as_posix(): sha(p) for p in sorted(inputs)}
    return sha(
        encode(
            dict(outfit=o, archive=plan, parts=pieces, assets=refs, core=core_hashes)
        )
    )


def build_part(work, member, job, expect=None):
    jobpath = work / (member + ".json")
    dest = mkdir(work / "parts") / (member + ".partsbnd.dcx")
    dump(jobpath, job)
    result = json.loads(run(EXE, "build", jobpath, dest))
    need(result["sha256"] == sha(dest), f"Disk mismatch on {member}")
    for k in ("binder", "flver", "tpf", "animation", "hkx"):
        if expect:
            same_id(member + " " + k, expect[k], result[k])
    # Hash every data input independent of binder metadata.
    result.update(
        geometry=[sha(Path(p)) for p in job["geometry"]],
        textures=[sha(Path(p)) for p in job["dds"]],
    )
    if expect:
        for key in ("geometry", "textures"):
            same_id(member + " " + key, expect[key], result[key])
    return result


def build_one(model, core, root, o, dest, work, workers=2, golden=None):
    t = time.monotonic()
    k = o["id"]
    rows, mats = contents(root, o)
    fingerprint = source_hash(model, core, root, o)
    pieces = load_parts(model, root, o)
    profile = fill_character(model, core, root, o, work)
    for leaf in mats:
        source = (
            child(model, o["materialAssets"][leaf])
            if leaf in o.get("materialAssets", {})
            else child(root, leaf)
        )
        write(child(work, leaf), source.read_bytes())
    portrait = (
        child(model, o["portraitAsset"])
        if "portraitAsset" in o
        else child(root, o["portrait"])
    )
    need(portrait.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "Expected PNG portrait")
    parts = {}
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {}
        for slot, p in pieces.items():
            for level in ("near", "far"):
                member = f"{slot}_m_{o['sourceModel']}" + (
                    "_l" if level == "far" else ""
                )
                item = golden["parts"][member] if golden else None
                job = native_job(model, work, o, p, level, profile)
                pending[pool.submit(build_part, work, member, job, item)] = member
        for fut in futures.as_completed(pending):
            m = pending[fut]
            v = fut.result()
            parts[m] = v
            if golden and golden["parts"][m]["original"] != v["sha256"]:
                print(
                    k,
                    m,
                    "compressed DCX differs",
                    v["bytes"],
                    v["sha256"][:12],
                    flush=True,
                )
    archive = work / (o["profile"] + ".zip")
    hashes = {}
    with zipfile.ZipFile(archive, "w") as z:
        for row in rows:
            leaf = row["path"]
            blob = child(work, leaf).read_bytes()
            hashes[leaf] = sha(blob)
            write_entry(z, row, blob)
    with zipfile.ZipFile(archive) as z:
        same_id("archive readback", hashes, {q: sha(z.read(q)) for q in z.namelist()})
    same_id(
        "Source changed while assembling " + k,
        fingerprint,
        source_hash(model, core, root, o),
    )
    report = dict(
        id=k,
        sourceHash=fingerprint,
        skin=sha(archive),
        pose=sha(work / "pose.json"),
        portrait=sha(portrait),
        entries=hashes,
        targets=len(profile["target"]),
        motion=len(profile["secondaryMotion"]["chains"]),
        parts={m: parts[m] for m in sorted(parts)},
        hands=o["hands"],
        switch=o["parts"].get("am"),
        model=o["sourceModel"],
        neck=o["lowerNeckMM"],
    )
    if golden:
        for name in ("id", "pose", "portrait", "targets", "motion"):
            same_id(name, golden[name], report[name])
        for key in hashes:
            if not key.startswith("parts/"):
                same_id(k + "/" + key, golden["entries"][key], hashes[key])
        report["sameArchive"] = report["skin"] == golden["skin"]
        report["sameDecoded"] = True
    mkdir(dest)
    os.replace(archive, dest / archive.name)
    write(dest / (o["profile"] + ".json"), (work / "pose.json").read_bytes())
    write(dest / "portrait.png", portrait.read_bytes())
    dump(dest / "build.json", report)
    print(
        f"{k} {report['skin'][:14]} | {len(parts)} parts | {report['targets']} joints | {time.monotonic() - t:.1f}s",
        "same archive = " + str(report["sameArchive"]) if golden else "",
        flush=True,
    )
    return report


def build(edition, keys=(), workers=2, check=False, model=MODEL, out=None):
    cfg, core, modules = collection(edition, model)
    keys = keys or list(modules)
    need(
        1 <= workers <= 6 and len(set(keys)) == len(keys) and set(keys) <= set(modules),
        "Invalid job count or outfit list",
    )
    need(EXE.is_file(), "Compile scripts/compile.ps1 first")
    output = out or ART / "build" / edition
    results = {}
    for k in keys:
        with tempfile.TemporaryDirectory(
            prefix=k + "-", dir=mkdir(ART / "scratch")
        ) as wd:
            golden = (
                load(BASE / "baselines" / edition / (k + ".json")) if check else None
            )
            root, o = modules[k]
            results[k] = build_one(
                model, core, root, o, output / "outfits" / k, Path(wd), workers, golden
            )

    complete = {k: v["skin"] for k, v in results.items()}
    dump(output / "last-run.json", dict(edition=edition, checked=check, files=complete))
    if check:
        need(all(v["sameDecoded"] for v in results.values()), "Decoded data differs")
        print(
            "Verified all payloads after decompression. Matching ZIPs:",
            sum(r["sameArchive"] for r in results.values()),
            "/",
            len(results),
        )
    return results
