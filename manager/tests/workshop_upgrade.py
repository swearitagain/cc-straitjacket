"""Exercise the actual published manager and the replacement in throwaway local fixtures."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import tomllib
import zipfile

BASELINE = "1.1.1"
PUBLISHED_HASH = "50a374f63530b860c57df985f10576abf762d151029b7022c20c2634279ef9e0"
VERSION = "2.1.2"
WARDROBE_SHA256 = "791b5b5f28a0275d7e206e9c7f589f68d2536d6ead0026eedddfb035ff6feb62"
NAMES = (
    "CC皮肤",
    "CC皮肤·机师服",
    "CC皮肤·校服",
    "CC皮肤·旅人装",
    "CC皮肤·晚宴礼服",
    "CC皮肤·觉醒魔女",
)


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def snapshot(root):
    return {
        x.relative_to(root).as_posix(): digest(x)
        for x in root.rglob("*")
        if x.is_file()
    }


def extract(archive, dest):
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        for name in z.namelist():
            assert name.startswith("CC皮肤/") and (
                dest / name
            ).resolve().is_relative_to(dest.resolve())
        z.extractall(dest)
    return dest / "CC皮肤"


def clone(lab, beta, root):
    source = lab / f"beta{beta}/Launcher/App"
    assert source.is_dir() and not source.is_symlink()
    app = root / "Launcher/App"
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        assert not path.is_symlink()
        dest = app / path.relative_to(source)
        dest.parent.mkdir(exist_ok=True, parents=True)
        if path.suffix.lower() in {".dll", ".exe", ".ttf", ".webp", ".pdb"}:
            try:
                os.link(path, dest)
                continue
            except OSError:
                pass
        shutil.copyfile(path, dest)
    (app / "Data/.cc-test-lab").write_text("test\n", encoding="ascii")
    return app


def seed(app, slots):
    entries = []
    for slot in slots:
        model = 7900 + slot
        h = hashlib.sha256(f"dummy-{slot}".encode()).hexdigest()
        entries.append(
            dict(
                slot=slot,
                model=model,
                name=f"Peer{slot:02d}",
                source=7000 + slot,
                hero=-1,
                print=h[:32],
                parts=["bd"],
                glow=False,
                imported="2026-12-25T06:00:00.0000000+00:00",
                files=[
                    dict(
                        name=f"bd_m_{model}{suffix}.partsbnd.dcx", length=1024, sha256=h
                    )
                    for suffix in ("", "_l")
                ],
            )
        )
    doc = {
        "schema": "EldenNR.UserSkins.v1",
        "skins": [x for x in entries if x["slot"] < 10],
    }
    if any(s >= 10 for s in slots):
        doc["more"] = [x for x in entries if x["slot"] >= 10]
    dest = app / "Data/Skins/_user/user-skins.json"
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return entries


def registry(data):
    doc = json.loads((data / "Skins/_user/user-skins.json").read_bytes())
    entries = (doc.get("skins") or []) + (doc.get("more") or [])
    return {x["name"]: x for x in entries if x}


def validate(data, package, expected):
    db = registry(data)
    user = data / "Skins/_user"
    poses = data / "Runtime/Native/SponsorPose/pose-retarget"
    config = tomllib.loads((poses / "config.toml").read_text(encoding="utf-8-sig"))
    profile_hashes = {r["file"]: r["sha256"].lower() for r in config["profiles"]}
    with zipfile.ZipFile(package) as z:
        doc = json.loads(z.read("manifest.json"))
    assert doc["version"] == VERSION
    selected = doc["outfits"][: len(expected)]
    assert [o["skin"]["name"] for o in selected] == list(NAMES[: len(expected)])
    count = 0
    for outfit, slot in zip(selected, expected, strict=True):
        skin = outfit["skin"]
        row = db[skin["name"]]
        assert row["slot"] == slot and row["model"] == 7900 + slot
        assert row["parts"] == skin["parts"]
        assert (row.get("partInfo") or {}) == skin["partInfo"]
        assert not any(row["partInfo"].get(key, {}).get("hide") for key in ["hd", "bd"])
        if outfit["id"] == "gothic_witch":
            assert all(row["partInfo"][key]["hide"] for key in ["am", "lg"])
        st = skin["slots"][str(slot)]
        files = {r["name"]: r["sha256"] for r in row["files"]}
        assert files == {k: v["sha256"] for k, v in st["files"].items()}
        assert all(digest(user / "content/parts" / k) == h for k, h in files.items())
        count += len(files)
        face = user / "faces" / f"{7900 + slot}.bin"
        assert digest(face) == st["faceSha256"]
        blob = face.read_bytes()
        assert blob[:8] == b"NRMORPH2" and struct.unpack_from("<3I", blob, 8) == (
            2,
            17,
            17,
        )
        ids = [1720001 + slot + 100 * i for i in range(10)]
        assert list(struct.unpack_from("<10I", blob, 144)) == ids
        profile = poses / outfit["pose"]["file"]
        assert digest(profile) == profile_hashes[profile.name]
        meta = json.loads(profile.read_bytes())
        assert meta["skinIds"] == ids and meta["facial"]["enabled"]
    return count


def run(lab, kit_zip, baseline_zip, beta, mode, tmp, tool=None):
    assert __debug__ and beta in (8, 9, 11, 13, 14)
    with tempfile.TemporaryDirectory(prefix="CC 测试 ", dir=tmp) as test:
        root = Path(test).resolve()
        app = clone(lab, beta, root)
        data, state = app / "Data", root / "state"
        assert data.resolve().is_relative_to(root)
        kit = extract(kit_zip, root / "player")
        manager = extract(tool, root / "tool") if tool else kit
        pack = kit / "CC皮肤.ccpack"
        upgrade = mode != "clean"
        old = None
        events = []
        assert digest(pack) == WARDROBE_SHA256, "Use the published wardrobe payload"
        if upgrade:
            assert digest(baseline_zip) == PUBLISHED_HASH
            old = extract(baseline_zip, root / "original")
        if upgrade:
            used = [0, 1, 2, 3, 4, 5, 7]
            expected = [6, 8, 9, 10, 11, 12] if mode == "upgrade" else [6]
        else:
            used, expected = list(range(24)), list(range(24, 30))
        peers = seed(app, used)
        choices = "straitjacket" if mode == "white" else "all"

        def action(command, prior=False):
            folder = old if prior else manager
            args = [
                str(folder / "runtime/python.exe"),
                "-I",
                "-B",
                "-X",
                "utf8",
                str(folder / "manager.py"),
                command,
                "--app",
                str(app),
                "--state-dir",
                str(state),
                "--voice",
                "1",
                "--test-ignore-running",
            ]
            if not prior:
                args.extend(["--outfits", choices])
                if tool:
                    args.extend(["--pack", str(pack)])
            start = time.monotonic()
            res = subprocess.run(
                args,
                cwd=folder,
                capture_output=True,
                encoding="utf-8-sig",
                timeout=420,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert res.stdout.strip(), res.stderr[-550:]
            row = json.loads(res.stdout.strip().splitlines()[-1])
            item = dict(
                program=BASELINE if prior else VERSION,
                action=command,
                status=row.get("status"),
                version=row.get("installedVersion"),
                seconds=round(time.monotonic() - start, 2),
            )
            events.append(item)
            print(item, flush=True)
            assert res.returncode == 0 and row["ok"], row.get("message")
            return row

        if upgrade:
            action("install", True)
            info = action("check", True)
            assert info["installedVersion"] == BASELINE
            assert registry(data)["CC皮肤"]["slot"] == 6
        before = snapshot(data)
        prior_receipts = list(state.rglob("receipt.json"))
        if upgrade:
            assert len(prior_receipts) == 1
            receipt = prior_receipts[0].read_bytes()
            owner = json.loads(receipt)
            assert owner["schema"] == "CCSkin.Receipt.v1" and owner["voiceInstalled"]
        voice = {k: v for k, v in before.items() if "27163" in k or "_voices" in k}
        if upgrade:
            assert voice
        found = action("scan")
        assert found["canInstall"] and found["canStage"]
        assert found["gameVersion"] in (f"2.8.2 beta{beta}",f"2.8.2-preview-{beta}")
        if upgrade:
            assert found["status"] == "待更新" and found["installedVersion"] == BASELINE
            assert found["outfits"][0]["slot"] == 6 and found["outfits"][0]["upgrade"]
        assert before == snapshot(data)
        action("install")
        info = action("check")
        assert (
            info["installedCount"] == len(expected)
            and info["installedVersion"] == VERSION
        )
        assert not info["canRepair"] and not info["canInstall"]
        db = registry(data)
        assert all(db[r["name"]]["slot"] == r["slot"] for r in peers)
        count = validate(data, pack, expected)
        assert count == (6 if mode == "white" else 38)
        after = snapshot(data)
        with zipfile.ZipFile(pack) as z:
            voiced = json.loads(z.read("manifest.json"))["voice"].get("included", True)
        if not voiced:
            assert {
                k: v for k, v in after.items() if "27163" in k or "_voices" in k
            } == voice
        if upgrade and not voiced:
            assert json.loads(prior_receipts[0].read_bytes())["voiceInstalled"]
        action("undo")
        assert before == snapshot(data)
        if upgrade:
            assert receipt == prior_receipts[0].read_bytes()
            assert action("check", True)["installedVersion"] == BASELINE
        return dict(
            beta=beta,
            mode=mode,
            archive=digest(kit_zip),
            tool=bool(tool),
            parts=count,
            existingPeers=len(peers),
            slots=[i + 1 for i in expected],
            events=events,
            originalVoiceFiles=len(voice),
            originalPreserved=True,
            restored=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lab", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--tool", type=Path)
    parser.add_argument("--beta", type=int, choices=[8, 9, 11, 13, 14], default=9)
    parser.add_argument(
        "--mode", choices=["clean", "upgrade", "white"], default="upgrade"
    )
    parser.add_argument("--temp", type=Path)
    opts = parser.parse_args()
    if opts.mode != "clean" and not opts.baseline:
        parser.error("Provide the published workshop ZIP for the upgrade test")
    print(
        json.dumps(
            run(
                opts.lab,
                opts.package,
                opts.baseline,
                opts.beta,
                opts.mode,
                opts.temp,
                opts.tool,
            ),
            ensure_ascii=False,
        )
    )
