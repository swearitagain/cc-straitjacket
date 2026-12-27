"""Create small authoring overlays. Originals and shared assets are always opened read-only."""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from assembly import collection, load_parts, validate
from workio import (
    ART,
    BASE,
    MODEL,
    child,
    dump,
    load,
    mkdir,
    names,
    need,
    run,
    same_id,
    sha,
    token,
    write,
)


def create(
    edition, template, key, label, profile, model_number, base="motion", model=MODEL
):
    token(edition)
    token(template)
    token(key)
    token(base)
    need(edition != base and edition != "motion", "Create a separate authoring edition")
    folder = child(model, edition)
    catalog = folder / "collection.json"
    src = edition if catalog.is_file() else base
    cfg, core, entries = collection(src, model)
    need(template in entries and key not in entries, "Unknown template or duplicate id")
    need(len(entries) < 30, "Collection already has 30 entries")
    label = label.strip()
    need(
        0 < len(label) <= 25 and not re.search(r"[\\/<>\x00-\x1f]", label),
        "Use a short wardrobe label",
    )
    template_recipe = entries[template][1]
    delta = dict(
        inherit=cfg["outfits"][template],
        id=key,
        label=label,
        name="CC皮肤·" + label,
        sourceModel=model_number,
        profile=profile,
        legacyNames=[],
        replace={},
    )
    validate({**template_recipe, **delta})
    for field in ("profile", "sourceModel", "name"):
        used = {str(o[field]).casefold() for _, o in entries.values()}
        need(str(delta[field]).casefold() not in used, f"Duplicate {field}")
    need(
        delta["name"].casefold()
        not in {
            item.casefold() for _, o in entries.values() for item in o["legacyNames"]
        },
        "Display name collides with a migration alias",
    )
    d = child(folder, "outfits/" + key)
    need(not d.exists(), "Existing module will not be overwritten")
    cfg["edition"] = edition
    cfg["outfits"][key] = d.relative_to(model).as_posix()
    dump(d / "outfit.json", delta)
    dump(catalog, cfg)
    collection(edition, model)
    return d


def asset_location(model, edition, key, asset):
    cfg, core, entries = collection(edition, model)
    need(key in entries, "Unknown outfit")
    folder = child(model, cfg["outfits"][key])
    spec = load(folder / "outfit.json")
    need(
        folder.parent.parent == child(model, edition)
        and "inherit" in spec
        and edition != "motion",
        "Make a new authoring overlay before localising assets",
    )
    root, o = entries[key]
    if asset in ("hairRig", "outfitRig", "physics", "portrait"):
        if asset == "portrait":
            path = (
                child(model, o["portraitAsset"])
                if "portraitAsset" in o
                else child(root, o["portrait"])
            )
        else:
            alt = o.get("componentAssets", {}).get(asset)
            path = child(model, alt) if alt else child(root, o[asset])
        return folder, spec, path, asset
    parts = load_parts(model, root, o)
    values = asset.split("/")
    need(len(values) == 3 and values[0] in parts, "Use bd/mesh/2 or bd/near/Material_D")
    slot, kind, key = values
    part = parts[slot]
    if kind == "mesh":
        need(
            key.isdecimal() and int(key) < len(part["geometry"]), "Invalid mesh ordinal"
        )
        row = part["geometry"][int(key)]
    else:
        need(kind in ("near", "far"), "Unknown quality")
        row = names(part["quality"][kind]["textures"]).get(key)
        need(row, "This texture is absent in the part")
    need(
        not row["source"].startswith("@face/"),
        "Edit the face once in the character template",
    )
    return folder, spec, child(model, row["source"]), row["name"]


def localise(edition, key, asset, model=MODEL):
    folder, spec, original, label = asset_location(model, edition, key, asset)
    if original.is_relative_to(folder):
        return original
    filename = re.sub(r"[^\w.-]", "_", asset + "-" + label)[:90] + original.suffix
    dest = child(folder, "assets/" + filename)
    need(not dest.exists(), "Local file already exists")
    link = dest.relative_to(model).as_posix()
    if asset == "portrait":
        spec["portraitAsset"] = link
    elif asset in ("hairRig", "outfitRig", "physics"):
        spec.setdefault("componentAssets", {})[asset] = link
    else:
        spec.setdefault("replace", {})[asset] = link
    write(dest, original.read_bytes())
    dump(folder / "outfit.json", spec)
    return dest


def from_blender(
    edition,
    key,
    blend,
    assets,
    program=None,
    topology=False,
    duplicate_uv=False,
    model=MODEL,
):
    from assembly import resolve, source_hash
    from mesh import Garment

    need(assets and len(set(assets)) == len(assets), "Select each mesh once")
    need(not duplicate_uv or topology, "--duplicate-uv is reserved for topology mode")
    blend = Path(blend).resolve()
    need(
        blend.suffix.lower() == ".blend" and blend.is_file(),
        "Choose a saved .blend file",
    )
    exe = program or shutil.which("blender")
    need(exe and Path(exe).is_file(), "Specify --blender")
    cfg, core, entries = collection(edition, model)
    directory = child(model, cfg["outfits"][key])
    delta = load(directory / "outfit.json")
    need("inherit" in delta, "Make a new overlay first")
    parent, description = resolve(model, delta["inherit"])
    identity = source_hash(model, core, parent, description)
    order = load(child(parent, description["outfitRig"]))["order"]
    with tempfile.TemporaryDirectory(prefix="blend-", dir=mkdir(ART / "scratch")) as td:
        target = Path(td)
        tasks = []
        for j, asset in enumerate(assets):
            need(
                re.fullmatch(r"(bd|am|lg|hd)/mesh/(0|[1-9][0-9]*)", asset),
                f"Choose a mesh: {asset}",
            )
            base, _, mesh, label = asset_location(model, edition, key, asset)
            need(
                base == directory and not label.startswith("CCS3_Face"), "Not a garment"
            )
            tasks.append(
                dict(
                    asset=asset,
                    material=label,
                    input=str(mesh),
                    output=str(target / f"part{j}.ccmesh"),
                )
            )
        job = target / "tasks.json"
        dump(
            job,
            dict(
                blend=str(blend),
                tasks=tasks,
                bones=order,
                hash=identity,
                parent=description["id"],
                topology=topology,
                duplicateUV=duplicate_uv,
            ),
        )
        # Work in a separate Blender process and do not run text blocks from a .blend file.
        run(
            exe,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--threads",
            "2",
            "--python-exit-code",
            "3",
            "--python",
            BASE / "scripts/blender_read.py",
            "--",
            job,
            timeout=510,
        )
        updates = []
        for task in tasks:
            path = Path(task["output"])
            edit = Garment(path)
            summary = load(path.with_suffix(".json"))
            same_id("New geometry", summary["sha"], sha(path))
            if summary["sha"] == sha(Path(task["input"])):
                summary["changed"] = False
            else:
                summary["changed"] = True
                leaf = (
                    task["asset"].replace("/", "-")
                    + "-"
                    + summary["sha"][:18]
                    + ".ccmesh"
                )
                final = child(directory, "assets/" + leaf)
                if final.exists():
                    same_id("Existing local result", sha(final), summary["sha"])
                else:
                    write(final, bytes(edit.buf))
                delta.setdefault("replace", {})[task["asset"]] = final.relative_to(
                    model
                ).as_posix()
            updates.append(summary)
        if any(x["changed"] for x in updates):
            dump(directory / "outfit.json", delta)
    return updates


def inventory(edition, key, model=MODEL):
    _, _, entries = collection(edition, model)
    need(key in entries, "Unknown outfit")
    root, o = entries[key]
    for slot, p in load_parts(model, root, o).items():
        for j, g in enumerate(p["geometry"]):
            print(f"{slot}/mesh/{j}", g["name"], g["source"], sep="\t")
        for lev, q in p["quality"].items():
            for row in q["textures"]:
                print(f"{slot}/{lev}/" + row["name"], row["source"], sep="\t")
