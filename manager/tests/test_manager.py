"""Comprehensive end-to-end test suite for CC皮肤 安装管理器 (beta8 & beta9 isolated fixtures).

Uses same-volume NTFS hardlinks for read-only runtime binaries and 4-worker parallel execution.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "CC皮肤"
EMBED_PY = DIST / "runtime" / "python.exe"
MANAGER_PY = DIST / "manager.py"
DEFAULT_PACK = DIST / "CC皮肤.ccpack"
LAB = ROOT / "lab"
LEGACY_DIR = LAB / "legacy"
UI_TEST_EXE = ROOT / "ui" / "test" / "CC皮肤管理器.exe"

sys.path.insert(0, str(ROOT / "src"))
import pack as pack_builder  # noqa: E402

IMMUTABLE_EXTS = {".dll", ".exe", ".ttf", ".webp", ".pdb"}


def sha256_file(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run_mgr(
    action: str,
    app: Path,
    state_dir: Path,
    voice: bool = True,
    pack_path: Path | None = None,
    ignore_running: bool = True,
) -> tuple[int, dict]:
    cmd = [
        str(EMBED_PY),
        "-I",
        "-B",
        "-X",
        "utf8",
        str(MANAGER_PY),
        action,
        "--app",
        str(app),
        "--voice",
        "1" if voice else "0",
        "--state-dir",
        str(state_dir),
    ]
    if pack_path is not None:
        cmd.extend(["--pack", str(pack_path)])
    if ignore_running:
        cmd.append("--test-ignore-running")
    proc = subprocess.run(cmd, cwd=str(DIST), capture_output=True, encoding="utf-8-sig", errors="replace", timeout=180)
    out = proc.stdout.strip()
    assert out, f"No stdout for {action}: rc={proc.returncode} stderr={proc.stderr}"
    last = out.splitlines()[-1]
    rep = json.loads(last)
    return proc.returncode, rep


def clone_host(beta: int, dest_root: Path) -> Path:
    """Clone beta8/beta9 fixture rapidly by hardlinking immutable read-only binaries on same volume."""
    src_app = LAB / f"beta{beta}" / "Launcher" / "App"
    dst_app = dest_root / "Launcher" / "App"
    for dirpath, dirnames, filenames in os.walk(src_app):
        rel_dir = Path(dirpath).relative_to(src_app)
        out_dir = dst_app / rel_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        in_voice_packs = "voice-packs" in rel_dir.parts
        for fn in filenames:
            src_f = Path(dirpath) / fn
            dst_f = out_dir / fn
            ext = src_f.suffix.lower()
            can_link = (ext in IMMUTABLE_EXTS) or (in_voice_packs and ext == ".nrvoice")
            if can_link:
                try:
                    os.link(src_f, dst_f)
                    continue
                except OSError:
                    pass
            shutil.copy2(src_f, dst_f)
    (dst_app / "Data" / ".cc-test-lab").write_text("lab\n", encoding="ascii")
    return dst_app


def seed_legacy(app: Path) -> None:
    data = app / "Data"
    dst_user = data / "Skins" / "_user"
    if dst_user.exists():
        shutil.rmtree(dst_user)
    shutil.copytree(LEGACY_DIR / "Skins" / "_user", dst_user)
    pose_dir = data / "Runtime" / "Native" / "SponsorPose" / "pose-retarget"
    for f in LEGACY_DIR.iterdir():
        if f.is_file():
            shutil.copy2(f, pose_dir / f.name)


def seed_dummy_slots(app: Path, slots: list[int], extra_rows: list[dict] | None = None) -> None:
    rows = []
    for s in slots:
        h = hashlib.sha256(f"dummy-{s}".encode()).hexdigest()
        rows.append(
            {
                "slot": s,
                "model": 7900 + s,
                "name": f"DummySkin{s:02d}",
                "source": 7000 + s,
                "hero": -1,
                "print": h[:32],
                "parts": ["bd"],
                "imported": "2026-12-25T06:00:00.0000000+00:00",
                "files": [
                    {"name": f"bd_m_{7900 + s}{suf}.partsbnd.dcx", "length": 1024, "sha256": h}
                    for suf in ("", "_l")
                ],
                "glow": False,
            }
        )
    if extra_rows:
        rows.extend(extra_rows)
    skins = sorted((r for r in rows if r["slot"] < 10), key=lambda x: x["slot"])
    more = sorted((r for r in rows if r["slot"] >= 10), key=lambda x: x["slot"])
    doc = {"schema": "EldenNR.UserSkins.v1", "skins": skins}
    if more:
        doc["more"] = more
    p = app / "Data" / "Skins" / "_user" / "user-skins.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def snapshot_tree(root: Path) -> dict[str, str]:
    snap = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            snap[p.relative_to(root).as_posix()] = sha256_file(p)
    return snap


def make_test_v120_pack(tmp: Path) -> Path:
    pose_obj = json.loads((ROOT / "assets" / "pose.json").read_bytes().decode("utf-8-sig"))
    pose_obj["bodyShape"]["shoulder"] = 0.31
    pose_v120 = tmp / "pose-v120.json"
    pose_v120.write_text(json.dumps(pose_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out = tmp / "CC皮肤-v1.2.0.ccpack"
    pack_builder.build_pack(
        out_path=out,
        version="1.2.0",
        variant="glow-switch",
        notes="测试离线升级包 v1.2.0",
        skin_zip=ROOT / "assets" / "glow-switch.zip",
        pose_json=pose_v120,
        voice_file=ROOT / "assets" / "27163-1.0.0-full.nrvoice",
        voice_icon=ROOT / "assets" / "27163.png",
        portrait_file=ROOT / "assets" / "portrait.png",
        tables_dir=LAB / "tables",
        versions_file=ROOT / "src" / "versions.json",
        key_file=ROOT / ".local" / "pack-signing.xml",
        bridge_exe=DIST / "Bridge.exe",
    )
    return out


def case_fresh(tmp: Path, beta: int) -> dict:
    case_dir = tmp / f"fresh-b{beta}"
    state = tmp / f"state-fresh-b{beta}"
    app = clone_host(beta, case_dir)
    before_snap = snapshot_tree(app / "Data")

    rc, rep = run_mgr("check", case_dir, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "未安装" and rep["canInstall"], rep
    assert rep["gameVersion"] == f"2.8.2 beta{beta}", rep
    assert rep["app"] == str(app), rep

    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "已安装", rep
    assert rep["installedVersion"] == "1.1.1" and rep["slot"] == "第 1 格 · 7900", rep
    assert not rep["canInstall"] and not rep["canRepair"] and rep["canUninstall"] and rep["canUndo"], rep

    us = json.loads((app / "Data/Skins/_user/user-skins.json").read_bytes())
    assert us["skins"][0]["name"] == "CC皮肤", us["skins"][0]
    nr = (app / "Data/Skins/_voices/27163-1.0.0-full.nrvoice").read_bytes()
    lbl_len = struct.unpack_from("<I", nr, 36)[0]
    assert nr[40 : 40 + lbl_len].decode("utf-8") == "CC皮肤"
    assert (app / "Data/Runtime/Native/WardrobePanel/WardrobePanel/icons/27163.png").is_file()

    rc, rep = run_mgr("undo", app, state)
    assert rc == 0 and rep["ok"], rep
    assert snapshot_tree(app / "Data") == before_snap, f"beta{beta} undo mismatch!"
    rc, rep = run_mgr("check", app, state)
    assert rc == 0 and rep["status"] == "未安装" and not rep["canUndo"], rep
    return {"case": f"fresh_install_and_undo_beta{beta}", "pass": True}


def case_legacy(tmp: Path, beta: int) -> dict:
    case_dir = tmp / f"legacy-b{beta}"
    state = tmp / f"state-legacy-b{beta}"
    app = clone_host(beta, case_dir)
    seed_legacy(app)
    before_snap = snapshot_tree(app / "Data")
    orig_us = json.loads((app / "Data/Skins/_user/user-skins.json").read_bytes())
    orig_other_rows = [r for r in orig_us["skins"] if r["slot"] != 6]
    orig_cfg = tomllib.loads((app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml").read_text("utf-8-sig"))

    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "待更新", rep
    assert rep["installedVersion"] == "旧版" and rep["slot"] == "第 7 格 · 7906", rep
    assert rep["canInstall"] and not rep["canUninstall"], rep

    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "已安装" and rep["slot"] == "第 7 格 · 7906", rep

    new_us = json.loads((app / "Data/Skins/_user/user-skins.json").read_bytes())
    assert [r for r in new_us["skins"] if r["slot"] != 6] == orig_other_rows
    row6 = next(r for r in new_us["skins"] if r["slot"] == 6)
    assert row6["name"] == "CC皮肤" and row6["model"] == 7906
    assert (app / "Data/Skins/_user/faces/7906.bin").is_file()

    cfg = tomllib.loads((app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml").read_text("utf-8-sig"))
    assert [p for p in cfg["profiles"] if p["file"] != "CC_Straitjacket.json"] == [
        p for p in orig_cfg["profiles"] if p["file"] != "CC_Straitjacket.json"
    ]
    pose_now = json.loads((app / "Data/Runtime/Native/SponsorPose/pose-retarget/CC_Straitjacket.json").read_bytes())
    assert pose_now.get("facial") == {"enabled": True}

    rc, rep = run_mgr("undo", app, state)
    assert rc == 0 and rep["ok"], rep
    assert snapshot_tree(app / "Data") == before_snap, f"legacy beta{beta} undo mismatch!"
    return {"case": f"legacy_inplace_upgrade_and_undo_beta{beta}", "pass": True}


def case_mixed_launcher134_beta8(tmp: Path) -> dict:
    case_dir = tmp / "mixed-l134-b8"
    state = tmp / "state-mixed-l134-b8"
    app = clone_host(8, case_dir)
    b9_app = LAB / "beta9" / "Launcher" / "App"
    for dll_file in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll"):
        dst = app / dll_file
        if dst.exists():
            dst.unlink()
        shutil.copy2(b9_app / dll_file, dst)
    seed_legacy(app)
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "待更新" and rep["canInstall"], rep
    assert "1.3.4" in rep["items"][1]["detail"] and "beta8" in rep["items"][1]["detail"], rep["items"][1]
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装" and rep["slot"] == "第 7 格 · 7906", rep
    return {"case": "mixed_launcher134_on_beta8_upgrade", "pass": True}


def case_30slot(tmp: Path, label: str, occupied: list[int], expected_slot: int) -> dict:
    case_dir = tmp / label
    state = tmp / f"state-{label}"
    app = clone_host(9, case_dir)
    seed_dummy_slots(app, occupied)
    rc, rep = run_mgr("install", app, state, voice=False)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=False)
    assert rc == 0 and rep["status"] == "已安装", rep
    assert rep["slot"] == f"第 {expected_slot + 1} 格 · {7900 + expected_slot}", rep
    us = json.loads((app / "Data/Skins/_user/user-skins.json").read_bytes())
    assert any(r["slot"] == expected_slot and r["name"] == "CC皮肤" for r in us.get("more", []))
    return {"case": f"30slot_{label}", "pass": True}


def case_30slot_full(tmp: Path) -> dict:
    case_dir = tmp / "full30"
    state = tmp / "state-full30"
    app = clone_host(8, case_dir)
    seed_dummy_slots(app, list(range(30)))
    rc, rep = run_mgr("check", app, state)
    assert rc == 0 and rep["status"] == "槽位已满" and not rep["canInstall"], rep
    rc, rep = run_mgr("install", app, state)
    assert rc != 0 and not rep["ok"], rep
    return {"case": "30slot_full_guard", "pass": True}


def case_offline_upgrade(tmp: Path, v120_pack: Path) -> dict:
    case_dir = tmp / "upgrade-pack"
    state = tmp / "state-upgrade-pack"
    app = clone_host(9, case_dir)
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"]
    v110_snap = snapshot_tree(app / "Data")

    rc, rep = run_mgr("check", app, state, voice=True, pack_path=v120_pack)
    assert rc == 0 and rep["status"] == "待更新" and rep["installedVersion"] == "1.1.1" and rep["packageVersion"] == "1.2.0" and rep["canInstall"], rep

    rc, rep = run_mgr("install", app, state, voice=True, pack_path=v120_pack)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True, pack_path=v120_pack)
    assert rc == 0 and rep["status"] == "已安装" and rep["installedVersion"] == "1.2.0", rep
    pose_now = json.loads((app / "Data/Runtime/Native/SponsorPose/pose-retarget/CC_Straitjacket.json").read_bytes())
    assert pose_now["bodyShape"]["shoulder"] == 0.31

    rc, rep = run_mgr("check", app, state, voice=True, pack_path=DEFAULT_PACK)
    assert rc == 0 and rep["status"] == "不兼容" and not rep["canInstall"], rep
    rc, rep = run_mgr("install", app, state, voice=True, pack_path=DEFAULT_PACK)
    assert rc != 0 and not rep["ok"], rep

    rc, rep = run_mgr("undo", app, state)
    assert rc == 0 and rep["ok"], rep
    assert snapshot_tree(app / "Data") == v110_snap
    rc, rep = run_mgr("check", app, state, voice=True, pack_path=DEFAULT_PACK)
    assert rc == 0 and rep["status"] == "已安装" and rep["installedVersion"] == "1.1.1", rep

    for tamper_kind in ("manifest", "sig", "payload", "extra"):
        bad_pack = tmp / f"tampered-{tamper_kind}.ccpack"
        with zipfile.ZipFile(DEFAULT_PACK, "r") as zin, zipfile.ZipFile(bad_pack, "w") as zout:
            for info in zin.infolist():
                data = bytearray(zin.read(info.filename))
                if tamper_kind == "manifest" and info.filename == "manifest.json":
                    data[-2] ^= 1
                elif tamper_kind == "sig" and info.filename == "manifest.sig":
                    data[0] ^= 0xFF
                elif tamper_kind == "payload" and info.filename == "payload/pose.json":
                    data[10] ^= 1
                zout.writestr(info, bytes(data))
            if tamper_kind == "extra":
                zout.writestr("payload/unsigned.txt", b"evil")
        rc, rep = run_mgr("check", app, state, pack_path=bad_pack)
        assert rep["status"] == "更新包无效" and not rep["canInstall"] and not rep["canRepair"], (tamper_kind, rep)
        rc, rep = run_mgr("install", app, state, pack_path=bad_pack)
        assert rc != 0 and not rep["ok"], (tamper_kind, rep)
    return {"case": "offline_upgrade_downgrade_tamper_undo", "pass": True}


def case_repair(tmp: Path) -> dict:
    case_dir = tmp / "repair-cases"
    state = tmp / "state-repair"
    app = clone_host(8, case_dir)
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"]

    lod_p = app / "Data/Skins/_user/content/parts/hd_m_7900_l.partsbnd.dcx"
    b = bytearray(lod_p.read_bytes())
    b[128] ^= 0x55
    lod_p.write_bytes(bytes(b))
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "需修复" and rep["canRepair"], rep
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装", rep

    (app / "Data/Skins/_user/faces/7900.bin").unlink()
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "需修复" and rep["canRepair"], rep
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装", rep

    cfg_p = app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml"
    cfg_txt = cfg_p.read_text("utf-8")
    pose_sha = sha256_file(app / "Data/Runtime/Native/SponsorPose/pose-retarget/CC_Straitjacket.json")
    cfg_p.write_text(cfg_txt.replace(pose_sha, "0" * 64), encoding="utf-8")
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "需修复" and rep["canRepair"], rep
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装", rep

    (app / "Data/Runtime/Native/WardrobePanel/WardrobePanel/icons/27163.png").write_bytes(b"corrupted")
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "需修复" and rep["canRepair"], rep
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装", rep
    return {"case": "corruption_detection_and_repair", "pass": True}


def case_voice(tmp: Path) -> dict:
    case_dir = tmp / "voice-cases"
    state = tmp / "state-voice"
    app = clone_host(8, case_dir)
    rc, rep = run_mgr("install", app, state, voice=False)
    assert rc == 0 and rep["ok"]
    rc, rep = run_mgr("check", app, state, voice=False)
    assert rc == 0 and rep["status"] == "已安装" and not rep["canInstall"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "待更新" and rep["canInstall"], rep
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装" and rep["voice"], rep

    for v_tag, v_dir in [
        ("cc-integration", ROOT.parent / "cc-integration/out/voice/local"),
        ("cc-release", ROOT.parent / "cc-release/out/voice/local"),
    ]:
        legacy_v = v_dir / "27163-1.0.0-full.nrvoice"
        legacy_i = v_dir / "27163.png"
        if legacy_v.is_file() and legacy_i.is_file():
            case_dir2 = tmp / f"voice-legacy-{v_tag}"
            state2 = tmp / f"state-voice-legacy-{v_tag}"
            app2 = clone_host(8, case_dir2)
            shutil.copy2(legacy_v, app2 / "Data/Skins/_voices/27163-1.0.0-full.nrvoice")
            shutil.copy2(legacy_i, app2 / "Data/Runtime/Native/WardrobePanel/WardrobePanel/icons/27163.png")
            rc, rep = run_mgr("install", app2, state2, voice=True)
            assert rc == 0 and rep["ok"], (v_tag, rep)
            rc, rep = run_mgr("check", app2, state2, voice=True)
            assert rc == 0 and rep["status"] == "已安装" and rep["voice"], (v_tag, rep)

    case_dir3 = tmp / "voice-conflict"
    state3 = tmp / "state-voice-conflict"
    app3 = clone_host(8, case_dir3)
    (app3 / "Data/Skins/_voices/27163-foreign.nrvoice").write_bytes(b"foreign")
    rc, rep = run_mgr("check", app3, state3, voice=True)
    assert rc == 0 and rep["status"] == "存在冲突" and not rep["canInstall"], rep
    return {"case": "voice_optional_legacy_upgrade_and_conflict", "pass": True}


def case_safety_guards(tmp: Path) -> dict:
    # Stranger same-name conflict
    case_dir = tmp / "stranger"
    state = tmp / "state-stranger"
    app = clone_host(8, case_dir)
    stranger = {
        "slot": 0, "model": 7900, "name": "CC皮肤", "source": 8888, "hero": -1,
        "print": "deadbeef" * 4, "parts": ["bd"], "imported": "2026-12-25T06:00:00.0000000+00:00",
        "files": [{"name": "bd_m_7900.partsbnd.dcx", "length": 100, "sha256": "a" * 64}], "glow": False,
    }
    seed_dummy_slots(app, [], extra_rows=[stranger])
    rc, rep = run_mgr("check", app, state)
    assert rc == 0 and rep["status"] == "存在冲突" and not rep["canInstall"], rep

    # Uninstall guard while equipped + shared material preservation + undo restores
    case_dir = tmp / "uninstall-guard"
    state = tmp / "state-uninstall"
    app = clone_host(9, case_dir)
    shared_peer = {
        "slot": 0, "model": 7900, "name": "OtherGlowSkin", "source": 7001, "hero": -1,
        "print": "11112222333344445555666677778888", "parts": ["bd"],
        "imported": "2026-12-25T06:00:00.0000000+00:00",
        "files": [{"name": "bd_m_7900.partsbnd.dcx", "length": 100, "sha256": "b" * 64}],
        "materials": [{"key": "9atr92c0coipc1lv", "shader": "C[AMSN]_Glow",
                       "sha256": "bdbe65ab09267824e43c7ea90cd9a58b1c27b59a479c89555e74607c33b4047f"}],
        "glow": True,
    }
    seed_dummy_slots(app, [], extra_rows=[shared_peer])
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep

    sel_file = app / "Data/Runtime/Native/WardrobePanel/WardrobePanel/selections.txt"
    sel_file.write_text("10 -1 7901 -1 -1 -1 -1 -2 -1 27163 -1 -1 50\n", encoding="utf-8")
    rc, rep = run_mgr("uninstall", app, state)
    assert rc != 0 and not rep["ok"] and "换回原装" in rep["message"], rep

    sel_file.write_text("10 -1 -1 -1 -1 -1 -1 -2 -1 -1 -1 -1 50\n", encoding="utf-8")
    rc, rep = run_mgr("uninstall", app, state)
    assert rc == 0 and rep["ok"], rep
    assert (app / "Data/Skins/_user/materials/9atr92c0coipc1lv.matbin").is_file()
    assert not (app / "Data/Skins/_user/faces/7901.bin").exists()
    assert not (app / "Data/Skins/_voices/27163-1.0.0-full.nrvoice").exists()

    rc, rep = run_mgr("undo", app, state)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "已安装" and rep["slot"] == "第 2 格 · 7901", rep

    # External drift blocks undo
    case_dir = tmp / "undo-drift"
    state = tmp / "state-undo-drift"
    app = clone_host(8, case_dir)
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"]
    cfg_p = app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml"
    cfg_p.write_text(cfg_p.read_text("utf-8") + "\n# external mod update\n", encoding="utf-8")
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and not rep["canUndo"], rep
    rc, rep = run_mgr("undo", app, state)
    assert rc != 0 and not rep["ok"], rep

    # Unsupported version blocked for fresh install (even in compat mode!)
    case_dir = tmp / "bad-ver"
    state = tmp / "state-bad-ver"
    app = clone_host(9, case_dir)
    rv = app / "Data/Runtime/release-version.json"
    rv_obj = json.loads(rv.read_bytes())
    rv_obj["releaseId"] = "2.8.2-preview-99"
    rv.write_text(json.dumps(rv_obj), encoding="utf-8")
    rc, rep = run_mgr("check", app, state)
    assert rep["status"] == "版本不支持" and not rep["canInstall"], rep
    return {"case": "safety_guards_conflicts_uninstall_drift_version", "pass": True}


def case_future_beta10_compat_repair(tmp: Path) -> dict:
    """Simulate Hajimi updating to future beta10 (unknown DLLs) wiping config.toml -> compat repair succeeds!"""
    case_dir = tmp / "future-beta10"
    state = tmp / "state-future-beta10"
    app = clone_host(9, case_dir)
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep

    # Simulate Hajimi update to 2.8.2-preview-10 overwriting config.toml and changing runtime DLL bytes
    rv = app / "Data/Runtime/release-version.json"
    rv_obj = json.loads(rv.read_bytes())
    rv_obj["releaseId"] = "2.8.2-preview-10"
    rv_obj["previewSequence"] = 10
    rv.write_text(json.dumps(rv_obj), encoding="utf-8")
    # Overwrite config.toml with fresh official beta9 config (wiping CC_Straitjacket.json)
    cfg_dst = app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml"
    shutil.copy2(LAB / "beta9/Launcher/App/Data/Runtime/Native/SponsorPose/pose-retarget/config.toml", cfg_dst)
    # Replace DLLs with modified copies (unlink hardlink first!)
    for rel_dll in ("NightreignModLauncher.Core.dll", "Data/Runtime/Native/WardrobePanel/WardrobePanel.dll"):
        p = app / rel_dll
        raw = p.read_bytes()
        p.unlink()
        p.write_bytes(raw + b"\x00")
    wiped_snap = snapshot_tree(app / "Data")

    # Check must detect update + compat mode and enable repair!
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "需修复" and rep["canRepair"], rep
    assert "2.8.2-preview-10" in rep["message"] and "config.toml" in rep["message"], rep["message"]

    # Repair succeeds WITHOUT invoking Bridge.exe / Import*.dll!
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "已安装" and not rep["canRepair"], rep

    # Undo restores wiped state cleanly
    rc, rep = run_mgr("undo", app, state)
    assert rc == 0 and rep["ok"], rep
    assert snapshot_tree(app / "Data") == wiped_snap

    # Also verify that if a DCX file IS corrupted on unverified beta10, repair is safely refused!
    lod_p = app / "Data/Skins/_user/content/parts/hd_m_7900_l.partsbnd.dcx"
    b = bytearray(lod_p.read_bytes())
    b[64] ^= 0xAA
    lod_p.write_bytes(bytes(b))
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["status"] == "版本不支持" and not rep["canRepair"], rep
    return {"case": "future_beta10_compat_pose_repair_and_dcx_guard", "pass": True}


def case_beta9_recovers_other_7_custom_skins(tmp: Path) -> dict:
    """Simulate beta8->beta9 wiping config.toml across 8 co-installed custom skins -> recovers ALL 8 & undo."""
    case_dir = tmp / "recover-7-peers"
    state = tmp / "state-recover-7"
    app = clone_host(9, case_dir)
    seed_legacy(app)
    # First upgrade CC皮肤 normally
    rc, rep = run_mgr("install", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep

    # Now simulate Hajimi updater wiping config.toml back to official 62-profile beta9 table
    cfg_dst = app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml"
    orig_official = (LAB / "beta9/Launcher/App/Data/Runtime/Native/SponsorPose/pose-retarget/config.toml").read_bytes()
    cfg_dst.write_bytes(orig_official)
    official_count = len(tomllib.loads(orig_official.decode("utf-8-sig"))["profiles"])
    wiped_snap = snapshot_tree(app / "Data")

    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "需修复" and rep["canRepair"], rep
    peer_row = next(r for r in rep["items"] if r["name"] == "其他自制姿态")
    assert peer_row["state"] == "缺失" and "7 套" in peer_row["detail"], peer_row

    # Repair restores BOTH CC皮肤 and all 7 other custom skins!
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"], rep
    cfg_after = tomllib.loads(cfg_dst.read_text("utf-8-sig"))
    assert len(cfg_after["profiles"]) == official_count + 8, (len(cfg_after["profiles"]), official_count)
    rc, rep = run_mgr("check", app, state, voice=True)
    assert rc == 0 and rep["ok"] and rep["status"] == "已安装", rep
    assert next(r for r in rep["items"] if r["name"] == "其他自制姿态")["state"] == "正常"

    # Undo restores wiped config.toml byte-for-byte
    rc, rep = run_mgr("undo", app, state)
    assert rc == 0 and rep["ok"], rep
    assert snapshot_tree(app / "Data") == wiped_snap

    # Re-repair, then uninstall CC皮肤 -> verify the OTHER 7 custom skins stay registered!
    rc, rep = run_mgr("repair", app, state, voice=True)
    assert rc == 0 and rep["ok"]
    rc, rep = run_mgr("uninstall", app, state)
    assert rc == 0 and rep["ok"], rep
    cfg_post_uninst = tomllib.loads(cfg_dst.read_text("utf-8-sig"))
    assert len(cfg_post_uninst["profiles"]) == official_count + 7
    assert all(p["file"] != "CC_Straitjacket.json" for p in cfg_post_uninst["profiles"])
    return {"case": "beta9_recovers_all_7_other_custom_skins_and_preserves_on_uninstall", "pass": True}


def case_gui_probe(tmp: Path) -> dict:
    assert UI_TEST_EXE.is_file(), f"Missing {UI_TEST_EXE}"
    gui_dir = tmp / "gui-mirror"
    shutil.copytree(DIST, gui_dir)
    shutil.copy2(UI_TEST_EXE, gui_dir / "CC皮肤管理器-test.exe")
    for beta in (8, 9):
        probe_app = clone_host(beta, tmp / f"gui-probe-b{beta}")
        if beta == 8:
            seed_legacy(probe_app)
        proc = subprocess.run(
            [str(gui_dir / "CC皮肤管理器-test.exe"), "--probe", str(probe_app)],
            cwd=str(gui_dir),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        assert proc.returncode == 0, f"GUI probe rc={proc.returncode} err={proc.stderr}"
        probe_json = json.loads((gui_dir / "probe.json").read_bytes().decode("utf-8-sig"))
        assert probe_json["ok"], probe_json
        assert probe_json["gameVersion"] == f"2.8.2 beta{beta}", probe_json
        if beta == 8:
            assert probe_json["status"] == "待更新" and probe_json["installedVersion"] == "旧版", probe_json
        else:
            assert probe_json["status"] == "未安装" and probe_json["canInstall"], probe_json
    return {"case": "real_csharp_gui_probe_beta8_and_beta9", "pass": True}


def case_reextract_same_dir_reinstall(tmp: Path) -> dict:
    """Regression for v1.1.0 line-1166 UnboundLocalError: install skin (with & without voice),
    wipe & re-extract a fresh Hajimi modpack into the exact same folder, verify check & reinstall succeed."""
    for with_voice in (False, True):
        tag = "with-voice" if with_voice else "no-voice"
        case_dir = tmp / f"reextract-{tag}"
        state = tmp / f"state-reextract-{tag}"
        app = clone_host(9, case_dir)

        rc, rep = run_mgr("install", app, state, voice=with_voice)
        assert rc == 0 and rep["ok"], (tag, rep)
        rc, rep = run_mgr("check", app, state, voice=with_voice)
        assert rc == 0 and rep["ok"] and rep["status"] == "已安装", (tag, rep)

        # Simulate user re-extracting a fresh Hajimi modpack into the exact same folder while receipt remains in state
        shutil.rmtree(case_dir)
        app = clone_host(9, case_dir)

        rc, rep = run_mgr("check", app, state, voice=with_voice)
        assert rc == 0 and rep["ok"] and rep["status"] == "未安装" and rep["canInstall"], (tag, rep)
        assert rep["installedVersion"] == "未安装" and "可用第 1 格" in rep["slot"], (tag, rep)

        rc, rep = run_mgr("install", app, state, voice=with_voice)
        assert rc == 0 and rep["ok"], (tag, rep)
        rc, rep = run_mgr("check", app, state, voice=with_voice)
        assert rc == 0 and rep["ok"] and rep["status"] == "已安装" and rep["installedVersion"] == "1.1.1", (tag, rep)
    return {"case": "reextract_same_dir_reinstall_no_voice_and_with_voice", "pass": True}


def run_all() -> dict:
    t0 = time.perf_counter()
    scratch_base = LAB / "_tmp_tests"
    scratch_base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="run-", dir=scratch_base) as td:
        tmp = Path(td)
        v120_pack = make_test_v120_pack(tmp)
        jobs = [
            (case_fresh, (tmp, 8)),
            (case_fresh, (tmp, 9)),
            (case_legacy, (tmp, 8)),
            (case_legacy, (tmp, 9)),
            (case_mixed_launcher134_beta8, (tmp,)),
            (case_30slot, (tmp, "slot10_more", list(range(10)), 10)),
            (case_30slot, (tmp, "slot29_last", list(range(29)), 29)),
            (case_30slot, (tmp, "slot12_gap", [i for i in range(15) if i != 12], 12)),
            (case_30slot_full, (tmp,)),
            (case_offline_upgrade, (tmp, v120_pack)),
            (case_repair, (tmp,)),
            (case_voice, (tmp,)),
            (case_safety_guards, (tmp,)),
            (case_reextract_same_dir_reinstall, (tmp,)),
            (case_future_beta10_compat_repair, (tmp,)),
            (case_beta9_recovers_other_7_custom_skins, (tmp,)),
            (case_gui_probe, (tmp,)),
        ]
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(fn, *args) for fn, args in jobs]
            for fut in futs:
                results.append(fut.result())
    try:
        scratch_base.rmdir()
    except OSError:
        pass
    elapsed = round(time.perf_counter() - t0, 2)
    return {"passed": len(results), "elapsedSeconds": elapsed, "cases": results}


if __name__ == "__main__":
    summary = run_all()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
