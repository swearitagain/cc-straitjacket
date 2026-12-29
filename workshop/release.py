"""Local build stages. Content is provided by the author outside the Git repository."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tomllib

WORKSPACE = Path(__file__).resolve().parent
MANAGER = WORKSPACE.parent / "manager"
sys.path[:0] = [str(WORKSPACE / "src"), str(MANAGER / "src")]

import archive  # noqa: E402
import assembly  # noqa: E402
import outfits  # noqa: E402
import pack  # noqa: E402
import slot_tables  # noqa: E402
from workio import ART, EXE, MODEL, child, dump, load, mkdir, need, same_id, sha  # noqa: E402

LABELS = {
    "straitjacket": "白色拘束服",
    "pilot": "机师服",
    "ashford": "阿什福德校服",
    "traveler": "旅人装",
    "chess_gown": "晚宴礼服",
    "gothic_witch": "觉醒魔女",
}
RELEASE_VERSION = "2.1.0"
NOTES = "六套衣装长直发与跑停动态调整。支持基米 2.8.2 beta11 和新版启动器，支持单独恢复姿态登记。"


def shape(edition, entries, target):
    poses = {}
    for key, (root, item) in entries.items():
        folder = ART / "build" / edition / "outfits" / key
        path, poses[key], portrait = outfits.rebuild(folder, target, root, item)
        print(key, sha(path), sha(portrait), flush=True)
    for key, pose in outfits.common_order(poses).items():
        dump(target / key / "pose.json", pose)


def specs(edition, entries, target):
    result = []
    for key, (root, desc) in entries.items():
        folder = ART / "build" / edition / "outfits" / key
        report = load(folder / "build.json")
        same_id(
            "Source inputs",
            report["sourceHash"],
            assembly.source_hash(MODEL, MODEL / "core", root, desc),
        )
        same_id("Portrait", report["portrait"], sha(folder / "portrait.png"))
        skin = target / key / (desc["profile"] + ".zip")
        recipe = {
            k: desc[k]
            for k in ("id", "name", "legacyNames", "hasGlowSwitch", "amFeature")
        }
        recipe.update(
            label=LABELS.get(key, desc["label"]),
            poseFile=desc["profile"] + ".json",
            skinZip=skin,
            poseJson=target / key / "pose.json",
            portrait=folder / "portrait.png",
            tablesDir=ART / "tables" / key / sha(skin),
        )
        result.append(recipe)
    return result


def tables(items, entries, kit, lab, threads, beta11_app=None):
    slot_tables.KIT, slot_tables.LAB, slot_tables.GAME_STUB = kit, lab, lab / "Game"
    folder = mkdir(ART / "scratch")
    jobs = []
    for row in items:
        dest = mkdir(row["tablesDir"])
        spec = dict(
            id=row["id"],
            name=row["name"],
            source=entries[row["id"]][1]["sourceModel"],
            zip=row["skinZip"],
            out=dest,
            beta11App=beta11_app,
        )
        for beta in (8, 9, 11):
            for slot in range(30):
                jobs.append((spec, beta, slot, folder))
    with ThreadPoolExecutor(threads) as pool:
        for n, result in enumerate(pool.map(slot_tables.run_one, jobs), 1):
            if n % 15 == 0:
                print(n, "of", len(jobs), *result, flush=True)
    for row in items:
        pack.load_slot_table(row["tablesDir"], row["name"])


def pose_index(lab):
    index = {}
    for beta in (8, 9, 11):
        root = (
            lab
            / f"beta{beta}/Launcher/App/Data/Runtime/Native/SponsorPose/pose-retarget"
        )
        # Cache only fixtures. Do not embed local user registrations from a live reference.
        if beta == 11 and not (root / "config.toml").exists():
            continue
        registry = tomllib.loads((root / "config.toml").read_text(encoding="utf-8-sig"))
        for row in registry["profiles"]:
            path = child(root, row["file"])
            if path.is_file() and sha(path) == row["sha256"].lower():
                data = load(path)
                index[sha(path)] = [data["name"], data["skinIds"]]
    return index


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["list", "build", "combine", "tables", "compress", "sign"]
    )
    parser.add_argument("--edition", default="motion")
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=2)
    parser.add_argument("--kit", type=Path, default=MANAGER / "dist/CC皮肤")
    parser.add_argument("--lab", type=Path, default=MANAGER / "lab")
    parser.add_argument("--beta11-app", type=Path, help="Read compiler references from the installed beta11 Launcher/App")
    parser.add_argument("--key", type=Path, default=pack.LOCAL_KEY)
    parser.add_argument("--library", type=Path, default=ART / "encoded")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--with-voice", action="store_true")
    opt = parser.parse_args()
    cfg, core, entries = assembly.collection(opt.edition)
    target = (
        ART / "outfits" if opt.edition == "motion" else ART / "variants" / opt.edition
    )
    if opt.action == "list":
        for key, (_, item) in entries.items():
            print(key, item["name"], item["sourceModel"])
        return
    if opt.action == "build":
        assembly.build(opt.edition, workers=opt.jobs)
    if opt.action in ("build", "combine"):
        shape(opt.edition, entries, target)
        if opt.edition == "motion":
            import long_hair
            for key in entries:
                long_hair.rebuild_parts(key, WORKSPACE, ART / "long-hair")
        return
    if opt.edition == "motion":
        target = ART / "long-hair"
        cfg = dict(cfg, version=RELEASE_VERSION)
    kit, lab = opt.kit.resolve(), opt.lab.resolve()
    items = specs(opt.edition, entries, target)
    if opt.action == "tables":
        tables(items, entries, kit, lab, opt.jobs, opt.beta11_app)
    elif opt.action == "compress":
        library = archive.Library(mkdir(opt.library.resolve()), EXE, threads=opt.jobs)
        for row in items:
            library.skin(row["id"], row["skinZip"])
        library.finish()
    elif opt.action == "sign":
        destination = (
            opt.out
            or ART
            / "packages"
            / cfg["version"]
            / ("voice" if opt.with_voice else "wardrobe")
            / "CC皮肤.ccpack"
        )
        need(not destination.exists(), "Specify a new output path")
        note = (
            NOTES if opt.with_voice else NOTES + "衣装版保留已有语音。"
        )
        info = pack.build_pack(
            out_path=destination,
            version=cfg["version"],
            variant=cfg["variant"] if opt.with_voice else "wardrobe",
            notes=note,
            voice_file=child(core, cfg["voice"]["nrvoiceName"])
            if opt.with_voice
            else None,
            voice_icon=child(core, cfg["voice"]["iconName"])
            if opt.with_voice
            else None,
            versions_file=pack.VERSIONS_FILE,
            key_file=opt.key,
            bridge_exe=kit / "Bridge.exe",
            outfit_specs=items,
            library_dir=opt.library.resolve(),
            pose_index=pose_index(lab),
        )
        print(info["version"], info["sha256"])


if __name__ == "__main__":
    main()
