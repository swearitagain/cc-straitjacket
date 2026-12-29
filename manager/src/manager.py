"""CC皮肤 安装管理器后端（仅依赖 Python 3.14 标准库，支持隔离模式 -I，支持多套装）。

动作：scan / check / install / repair / uninstall / undo
输出：stdout 最后一行固定为单行 JSON（供 CC皮肤管理器.exe 解析）。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import sys
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import tomllib
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
PRODUCT = "CC皮肤"
PACK_ID = "cc-skin"
PACK_SCHEMA = "CCSkin.Pack.v4"
DEFAULT_PACK = ROOT / f"{PRODUCT}.ccpack"
BRIDGE_EXE = ROOT / "Bridge.exe"

# Published skin payloads only. Installer revisions and launcher versions are independent.
# Identity is the signed .ccpack/.gmpack itself, not an outer ZIP or an EXE.
PUBLISHED_PACKS = {
    "1.0.0": "66774f5918f83e8c63be4be669e49ac2e46b271353dec53ac8f96d818f41e891",
    "1.1.1": "d9da530500f17339a8f1952f5980fb5a9f841598acdb651daf04f89222e49c60",
    "2.0.0": "690c5553c8192cb9e49795b260d0237707cd5fbb716c9d2038ddd7f787f73233",
    "2.1.0": "a01705c124fc8edafcae221641293160b20e894405f4a0fe529100fc514f846b",
    "2.1.1": "8275bff646155d52dd36f4059a6c16d2f91b73cf75ce14b15ca614a0fb94472f",
}


def published_pack(version: str, digest: str) -> bool:
    if not isinstance(version, str) or version not in PUBLISHED_PACKS or not isinstance(digest, str):
        return False
    return digest.lower() == PUBLISHED_PACKS[version]


def published_receipt(receipt):
    """The 1.1.0 release has an archived outer ZIP hash only. Recognize its original V1 receipt as a source only."""
    old = receipt.get("version")
    if old != "1.1.0":
        return published_pack(old, receipt.get("packSha256"))
    outfits = receipt.get("outfits", {})
    white = outfits.get("straitjacket", {})
    return bool(
        receipt.get("singleOutfitReceipt") and receipt.get("variant") == "glow-switch"
        and re.fullmatch(r"[0-9a-fA-F]{64}", str(receipt.get("packSha256", "")))
        and set(outfits) == {"straitjacket"} and white.get("version") == old
        and white.get("skinPrint") == "12ddfe5fcffefbfbf3fa14024a10c7f5"
        and len(white.get("skinFiles") or {}) == 8
    )


def migration_problem(receipt, version, digest):
    """A repair can use the installed package; only published packages can be upgrade baselines."""
    if not receipt:
        return ""
    old = str(receipt.get("version", ""))
    previous = receipt.get("packSha256")
    if old == version:
        if previous and previous == digest:
            return ""
        return "同一版本的安装包与原安装记录不一致。请使用原包核验，已保留现有文件。"
    if not published_receipt(receipt) or not published_pack(version, digest):
        return "仅支持已发布皮肤版本之间的升级。请使用原安装包管理现有内容。"
    return ""


IMPORT_DLL_BY_RELEASE = {
    "2.8.2-preview-8": "Import8.dll",
    "2.8.2-preview-9": "Import9.dll",
    "2.8.2-preview-11": "Import11.dll",
    "2.8.2-preview-13": "Import11.dll",
}
DISPLAY_VERSION_BY_RELEASE = {
    "2.8.2-preview-8": "2.8.2 beta8",
    "2.8.2-preview-9": "2.8.2 beta9",
    "2.8.2-preview-11": "2.8.2 beta11",
    "2.8.2-preview-13": "2.8.2 beta13",
}

# Older signed packages predate this launcher. Extend only their independently
# versioned tables. A package's explicit entry always takes precedence.
BETA11_RUNTIME = {
    "Data/Runtime/Native/WardrobePanel/WardrobePanel.dll": "77853fe709f0765195eb2cae0042da1dcaedc5423bd6598469cf6f9d384e3a29",
    "Data/Runtime/Native/SponsorPose/NR-PoseRetarget.dll": "becfd97c7cfde76a78905630836aab6d1feddc9b5adcadf3123e933199f2e175",
}
# beta13 replaced only WardrobePanel. The pose runtime still matches beta11.
BETA13_RUNTIME = {
    **BETA11_RUNTIME,
    "Data/Runtime/Native/WardrobePanel/WardrobePanel.dll": "5fe489c782f382a629ff888786ef1144b38dcb0980cdf312c7b63e31fea442ca",
}
LAUNCHER_135 = {
    "NightreignModLauncher.Core.dll": "e61d385056abe876e584420a1b56c64b6d27f3693ad26c5346059590565a9907",
    "NightreignModLauncher.Infrastructure.dll": "77700d1200297efbc2d4cead5ff74a849378764df0e1efb03fdc07795e071258",
    "coreclr.dll": "bbbcaedb369617695280caaa60cda1aba4fa3c5b557532a89d9f4a9174a5b692",
}

# Same SkinService contract, compiled against the earlier assembly.
LAUNCHER_136 = {
    **LAUNCHER_135,
    "NightreignModLauncher.Infrastructure.dll": "8bb0ef3121c8191e3f23b42d3c3bba06f0a57bda1fac8e26fadd42db842a0f23",
}
LAUNCHER_137 = {
    "NightreignModLauncher.Core.dll": "790dd387b11869b354cf693529fe0899e76db7bc369c3f4da2a5dfe6d4e396b1",
    "NightreignModLauncher.Infrastructure.dll": "a22a14717dcdfb567fd0525bc5bb14e31748d6aea2d07f9aed6f3a28a9546126",
    "coreclr.dll": "bbbcaedb369617695280caaa60cda1aba4fa3c5b557532a89d9f4a9174a5b692",
}


def import_support(manifest):
    runtimes = manifest.get("supportedRuntimes")
    launchers = manifest.get("supportedLaunchers")
    if not runtimes or not launchers:
        return runtimes, launchers
    runtimes, launchers = dict(runtimes), dict(launchers)
    if "2.8.2-preview-9" in runtimes and "1.3.4" in launchers:
        runtimes.setdefault("2.8.2-preview-11", BETA11_RUNTIME)
        runtimes.setdefault("2.8.2-preview-13", BETA13_RUNTIME)
        launchers.setdefault("1.3.5", {"importDll": "Import11.dll", "files": LAUNCHER_135})
        launchers.setdefault("1.3.6", {"importDll": "Import11.dll", "files": LAUNCHER_136})
        launchers.setdefault("1.3.7", {"importDll": "Import11.dll", "files": LAUNCHER_137})
    return runtimes, launchers


ACTION_LABEL = {
    "install": "安装 / 更新",
    "repair": "修复",
    "uninstall": "卸载",
    "undo": "撤销",
}

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
RUNNING_TARGETS = ("nightreign.exe", "nightreignmodlauncher.exe", "hajimimod.exe")
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class ManagerError(Exception):
    """Expected, user-facing failure."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def parse_semver(ver: str) -> tuple[int, int, int] | None:
    if not isinstance(ver, str):
        return None
    m = SEMVER_RE.fullmatch(ver.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def assert_no_reparse(path: Path) -> None:
    """Reject symlinks and Windows junctions / reparse points along the path."""
    for p in (path, *path.parents):
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT):
            raise ManagerError(f"检测到符号链接或目录联接，出于安全已停止：{p}")


def resolve_app_dir(raw: str) -> Path | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().strip('"').strip()
    try:
        p = Path(cleaned).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        p = Path(os.path.abspath(str(p)))
    except OSError:
        return None
    if p.is_file():
        p = p.parent
    for rel in (".", os.path.join("Launcher", "App"), "App"):
        cand = Path(os.path.abspath(str(p / rel)))
        if (cand / "NightreignModLauncher.exe").is_file() and (
            cand / "Data" / "Runtime" / "release-version.json"
        ).is_file():
            return cand
    return None


def state_root_for(app: Path, override: str | None) -> Path:
    if override:
        base = Path(os.path.abspath(override))
    else:
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local_app) / f"{PRODUCT}管理器"
    key = sha256_bytes(os.path.normcase(os.path.abspath(str(app))).encode("utf-8"))[:16]
    return base / "targets" / key


def running_game_processes() -> list[str]:
    """Read only process names, without starting a separate tasklist process for each check."""
    if os.name != "nt":
        return []
    import ctypes as ct
    from ctypes import wintypes as w

    class ProcessEntry(ct.Structure):
        _fields_ = [
            ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
            ("heap", ct.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
            ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
            ("exe", w.WCHAR * 260),
        ]

    api = ct.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    snapshot = api.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = [w.DWORD, w.DWORD], w.HANDLE
    first, following = api.Process32FirstW, api.Process32NextW
    for func in (first, following):
        func.argtypes, func.restype = [w.HANDLE,ct.POINTER(ProcessEntry)], w.BOOL
    api.CloseHandle.argtypes = [w.HANDLE]
    handle = snapshot(0x2, 0)
    if handle == w.HANDLE(-1).value:
        raise ManagerError("暂时无法确认游戏是否退出，请重新检测。")
    found = set()
    try:
        row = ProcessEntry()
        row.size = ct.sizeof(row)
        valid = first(handle,ct.byref(row))
        while valid:
            name = row.exe.casefold()
            if name in RUNNING_TARGETS:
                found.add(name)
            valid = following(handle,ct.byref(row))
        if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ManagerError("未能完整检查游戏运行状态，请重新检测。")
    finally:
        api.CloseHandle(handle)
    return sorted(found)


def check_nrvoice_bytes(raw: bytes, expected_id: int, expected_label: str) -> dict[str, Any]:
    if len(raw) < 256:
        raise ManagerError("语音包文件过短或已截断。")
    magic, vid, kind, icon_id, count, total_size, _gain, _offset, label_len = struct.unpack_from("<8sIIIIIfII", raw)
    if magic != b"NRVOICE1":
        raise ManagerError("语音包文件头无效（非 NRVOICE1）。")
    if vid != expected_id or kind != 0 or icon_id != expected_id:
        raise ManagerError(f"语音包编号不符：vid={vid}, kind={kind}, icon={icon_id}。")
    if total_size != len(raw) or label_len > 184:
        raise ManagerError("语音包长度校验失败。")
    label = raw[40 : 40 + label_len].decode("utf-8", errors="strict")
    if label != expected_label:
        raise ManagerError(f"语音包名称不符：{label!r} != {expected_label!r}。")
    if hashlib.sha256(raw[:224] + raw[256:]).digest() != raw[224:256]:
        raise ManagerError("语音包头部校验和失败。")
    media_ids = set()
    for i in range(count):
        mid, _flags, offset, size, _n, chk = struct.unpack_from("<6I", raw, 256 + 24 * i)
        if offset + size > len(raw):
            raise ManagerError(f"语音包条目 {i} 越界。")
        chunk = raw[offset : offset + size]
        if chk != int.from_bytes(hashlib.sha256(chunk).digest()[:4], "little"):
            raise ManagerError(f"语音包条目 {i} 校验失败。")
        media_ids.add(mid)
    return {"id": vid, "label": label, "count": count, "mediaIds": media_ids}


SHOW_PROGRESS = False


def progress(text: str, percent: int) -> None:
    if SHOW_PROGRESS:
        print(json.dumps({"label":text, "percent":percent},ensure_ascii=True),file=sys.stderr,flush=True)


def stream_module():
    # A fixed sibling file is required even under Python's -I isolated mode.
    path = ROOT / "cc_stream.py"
    assert_no_reparse(path)
    spec = importlib.util.spec_from_file_location("cc_stream", path)
    if not path.is_file() or spec is None or spec.loader is None:
        raise ManagerError("缺少素材还原组件，请重新解压完整安装包。")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inspect_pack(pack_path: Path, full: bool = True) -> tuple[dict[str, Any], str]:
    """Verify the signed manifest. A read-only scan may skip large payload bodies."""
    if not pack_path.is_file():
        raise ManagerError(f"找不到离线包：{pack_path}")
    assert_no_reparse(pack_path)
    if not BRIDGE_EXE.is_file():
        raise ManagerError(f"缺少签名校验组件：{BRIDGE_EXE.name}，请保留完整管理器目录。")
    assert_no_reparse(BRIDGE_EXE)

    pack_sha = sha256_file(pack_path)
    try:
        z = zipfile.ZipFile(pack_path, "r")
    except zipfile.BadZipFile as exc:
        raise ManagerError("离线包不是有效的 ZIP / .ccpack 文件。") from exc

    with z:
        infos = z.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise ManagerError("离线包含有重复条目，已拒绝。")
        for info in infos:
            fn = info.filename
            if fn.startswith("/") or fn.startswith("\\") or ".." in Path(fn).parts:
                raise ManagerError(f"离线包含有非法路径：{fn}")
            if info.flag_bits & 1:
                raise ManagerError(f"离线包含有加密条目：{fn}")
            if (info.external_attr >> 28) == 10:
                raise ManagerError(f"离线包含有符号链接条目：{fn}")

        if "manifest.json" not in names or "manifest.sig" not in names:
            raise ManagerError("离线包缺少 manifest.json 或 manifest.sig，无法验证来源。")

        if z.getinfo("manifest.json").file_size>8*1024**2 or z.getinfo("manifest.sig").file_size>8192:
            raise ManagerError("签名清单长度异常。")
        manifest_bytes = z.read("manifest.json")
        sig_bytes = z.read("manifest.sig")

        with tempfile.TemporaryDirectory(prefix="cc-sig-") as td:
            mp = Path(td) / "manifest.json"
            sp = Path(td) / "manifest.sig"
            mp.write_bytes(manifest_bytes)
            sp.write_bytes(sig_bytes)
            proc = subprocess.run(
                [str(BRIDGE_EXE), "verify", str(mp), str(sp)],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                raise ManagerError("离线包数字签名校验失败，文件可能被篡改或并非本管理器签发。")

        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except Exception as exc:
            raise ManagerError("离线包清单 JSON 解析失败。") from exc

        if manifest.get("schema") != PACK_SCHEMA:
            raise ManagerError(f"不支持的离线包格式：{manifest.get('schema')}")
        if manifest.get("product") != PRODUCT or manifest.get("id") != PACK_ID:
            raise ManagerError(f"该离线包不属于 {PRODUCT}。")
        version = parse_semver(manifest.get("version", ""))
        if version is None or version < (2, 0, 0):
            raise ManagerError("请选择随新版安装器提供的 2.0 或更高版本离线包。")

        declared = manifest.get("files")
        if not isinstance(declared, dict) or not declared:
            raise ManagerError("离线包缺少载荷索引。")

        expected_members = {"manifest.json", "manifest.sig"} | set(declared.keys())
        actual_members = set(names)
        if actual_members != expected_members:
            extra = sorted(actual_members - expected_members)
            missing = sorted(expected_members - actual_members)
            raise ManagerError(f"离线包文件列表与签名清单不符（多余：{extra}，缺失：{missing}）。")

        for rel, meta in declared.items():
            if z.getinfo(rel).file_size != meta.get("size"):
                raise ManagerError(f"离线包文件长度不符（{rel}）。")
            if not full and rel == "payload/library.bin":
                continue
            raw = z.read(rel)
            if len(raw) != meta.get("size") or sha256_bytes(raw) != meta.get("sha256"):
                raise ManagerError(f"离线包内文件哈希不符，文件已损坏：{rel}")

            del raw
        outfits = manifest.get("outfits")
        if not isinstance(outfits, list) or not outfits:
            raise ManagerError("离线包缺少衣装清单。")
        seen_oids: set[str] = set()
        for outfit in outfits:
            oid = str(outfit.get("id", "")).strip()
            if not oid or oid in seen_oids:
                raise ManagerError(f"离线包套装标识无效或重复：{oid!r}")
            seen_oids.add(oid)
            skin = outfit["skin"]
            pose = outfit["pose"]
            portrait = outfit["portrait"]
            if (skin.get("encoding") != "cc-stream-v1" or skin.get("zipFile") != "payload/library.bin"
                    or not {"payload/library.bin", "payload/library.json"} <= declared.keys()):
                raise ManagerError("离线包素材格式无效。")
            if declared.get(pose["templateFile"], {}).get("sha256") != pose["templateSha256"]:
                raise ManagerError(f"离线包套装 {oid} 姿态哈希声明不一致。")
            if declared.get(portrait["file"], {}).get("sha256") != portrait["sha256"]:
                raise ManagerError(f"离线包套装 {oid} 头像哈希声明不一致。")
            if set(skin.get("slots", {}).keys()) != {str(i) for i in range(30)}:
                raise ManagerError(f"离线包套装 {oid} 缺少完整的 30 槽校验表。")

        voice = manifest["voice"]
        if voice.get("included", True):
            if declared.get(voice["nrvoiceFile"], {}).get("sha256") != voice["nrvoiceSha256"]:
                raise ManagerError("离线包语音哈希声明不一致。")
            if declared.get(voice["iconFile"], {}).get("sha256") != voice["iconSha256"]:
                raise ManagerError("离线包语音头像哈希声明不一致。")

            check_nrvoice_bytes(z.read(voice["nrvoiceFile"]), int(voice["id"]), voice["label"])
        elif (voice != {"included": False, "id": 27163}
              or any(n.lower().endswith(".nrvoice") for n in declared)):
            raise ManagerError("衣装版的语音声明或文件列表异常。")

    return manifest, pack_sha


def read_user_skins(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not path.is_file():
        return {"schema": "EldenNR.UserSkins.v1", "skins": []}, []
    assert_no_reparse(path)
    try:
        doc = json.loads(path.read_bytes().decode("utf-8-sig"))
    except Exception as exc:
        raise ManagerError(f"自制皮肤清单损坏，无法解析 user-skins.json：{exc}") from exc
    if doc.get("schema") != "EldenNR.UserSkins.v1":
        raise ManagerError(f"未识别的自制皮肤清单格式：{doc.get('schema')}")
    skins = doc.get("skins", [])
    more = doc.get("more", [])
    if not isinstance(skins, list) or not isinstance(more, list):
        raise ManagerError("user-skins.json 字段结构异常。")
    rows = [*skins, *more]
    seen_slots = set()
    seen_models = set()
    for r in rows:
        slot = r.get("slot")
        model = r.get("model")
        if type(slot) is not int or not (0 <= slot < 30) or model != 7900 + slot:
            raise ManagerError(f"user-skins.json 存在异常槽位记录：slot={slot}, model={model}")
        if slot in seen_slots or model in seen_models:
            raise ManagerError(f"user-skins.json 存在重复槽位：{slot}")
        seen_slots.add(slot)
        seen_models.add(model)
    return doc, rows


def encode_user_skins(rows: list[dict[str, Any]]) -> bytes:
    skins = sorted((r for r in rows if r["slot"] < 10), key=lambda x: x["slot"])
    more = sorted((r for r in rows if r["slot"] >= 10), key=lambda x: x["slot"])
    doc: dict[str, Any] = {"schema": "EldenNR.UserSkins.v1", "skins": skins}
    if more:
        doc["more"] = more
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def slot_skin_ids(slot: int) -> list[int]:
    return [1720001 + slot + 100 * h for h in range(10)]


def build_pose_bytes(template_bytes: bytes, slot: int) -> bytes:
    obj = json.loads(template_bytes.decode("utf-8-sig"))
    obj["skinIds"] = slot_skin_ids(slot)
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def parse_pose_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        raise ManagerError(f"缺少姿态配置文件：{config_path}")
    assert_no_reparse(config_path)
    raw_text = config_path.read_text("utf-8-sig")
    try:
        cfg = tomllib.loads(raw_text)
    except Exception as exc:
        raise ManagerError(f"config.toml 语法异常：{exc}") from exc
    if cfg.get("schema") != "EldenNR.PoseRetarget.Config.v1":
        raise ManagerError(f"未识别的姿态配置版本：{cfg.get('schema')}")
    if cfg.get("enabled") is not True:
        raise ManagerError("姿态插件当前处于禁用状态（enabled != true）。")
    profiles = cfg.get("profiles")
    if not isinstance(profiles, list):
        raise ManagerError("config.toml 缺少 profiles 列表。")
    return cfg


def update_config_toml_bytes(
    original_bytes: bytes,
    target_file: str,
    new_sha256: str | None,
) -> bytes:
    """Update, append, or remove a single [[profiles]] block while preserving formatting & comments."""
    has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
    text = original_bytes.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"

    pattern = re.compile(r"(?m)^(?=\[\[profiles\]\]\s*$)")
    starts = [m.start() for m in pattern.finditer(text)]
    if not starts:
        prefix = text
        blocks: list[str] = []
    else:
        prefix = text[: starts[0]]
        blocks = []
        for idx, st in enumerate(starts):
            en = starts[idx + 1] if idx + 1 < len(starts) else len(text)
            blocks.append(text[st:en])

    matched_indices = []
    for idx, blk in enumerate(blocks):
        try:
            parsed = tomllib.loads(blk)
            plist = parsed.get("profiles", [])
            if len(plist) == 1 and str(plist[0].get("file", "")).casefold() == target_file.casefold():
                matched_indices.append(idx)
        except Exception:
            continue

    if len(matched_indices) > 1:
        raise ManagerError(f"config.toml 中存在多条重复的 {target_file} 登记，请先手工核对。")

    if new_sha256 is None:
        if matched_indices:
            blk = blocks[matched_indices[0]]
            kept_comments = [ln for ln in blk.splitlines(keepends=True) if ln.lstrip().startswith("#")]
            if kept_comments:
                blocks[matched_indices[0]] = "".join(kept_comments)
            else:
                blocks.pop(matched_indices[0])
        out_text = prefix + "".join(blocks)
        if out_text and not out_text.endswith(newline):
            out_text += newline
    else:
        if matched_indices:
            idx = matched_indices[0]
            blk = blocks[idx]
            new_blk, count = re.subn(
                r'(?m)^(\s*sha256\s*=\s*")([0-9a-fA-F]{64})(")',
                rf"\g<1>{new_sha256}\g<3>",
                blk,
            )
            if count != 1:
                raise ManagerError(f"无法安全原地更新 config.toml 中 {target_file} 的哈希行。")
            blocks[idx] = new_blk
            out_text = prefix + "".join(blocks)
        else:
            out_text = prefix + "".join(blocks)
            if out_text and not out_text.endswith(newline):
                out_text += newline
            if out_text and not out_text.endswith(newline * 2):
                out_text += newline
            out_text += (
                f"[[profiles]]{newline}"
                f'file = "{target_file}"{newline}'
                f'sha256 = "{new_sha256}"{newline}'
            )

    encoded = out_text.encode("utf-8")
    if has_bom:
        encoded = b"\xef\xbb\xbf" + encoded

    before_profiles = [
        (p.get("file"), str(p.get("sha256", "")).lower())
        for p in tomllib.loads(text).get("profiles", [])
        if str(p.get("file", "")).casefold() != target_file.casefold()
    ]
    after_doc = tomllib.loads(encoded.decode("utf-8-sig"))
    after_profiles = [
        (p.get("file"), str(p.get("sha256", "")).lower())
        for p in after_doc.get("profiles", [])
        if str(p.get("file", "")).casefold() != target_file.casefold()
    ]
    if before_profiles != after_profiles:
        raise ManagerError("config.toml 更新复核异常：无关条目发生变化，已中止写入。")
    ours_after = [
        p for p in after_doc.get("profiles", []) if str(p.get("file", "")).casefold() == target_file.casefold()
    ]
    if new_sha256 is None:
        if ours_after:
            raise ManagerError("config.toml 移除复核失败。")
    else:
        if len(ours_after) != 1 or str(ours_after[0].get("sha256", "")).lower() != new_sha256.lower():
            raise ManagerError("config.toml 写入复核失败。")
    return encoded


def read_receipt(state_dir: Path) -> dict[str, Any] | None:
    """Read receipt.json (auto-normalizing legacy CCSkin.Receipt.v1 into v2 multi-outfit shape)."""
    p = state_dir / "receipt.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_bytes().decode("utf-8-sig"))
        if data.get("product") != PRODUCT or data.get("id") != PACK_ID:
            return None
        if data.get("schema") == "CCSkin.Receipt.v2" and isinstance(data.get("outfits"), dict):
            data.pop("singleOutfitReceipt", None)
            return data
        # The workshop release installed a single white outfit with a v1 receipt.
        if data.get("schema") != "CCSkin.Receipt.v1":
            return None
        outfits: dict[str, Any] = {}
        if isinstance(data.get("slot"), int):
            outfits["straitjacket"] = {
                "version": data.get("version", ""),
                "slot": data["slot"],
                "model": data.get("model", 7900 + data["slot"]),
                "skinPrint": data.get("skinPrint", ""),
                "skinFiles": data.get("skinFiles", {}),
                "faceFile": data.get("faceFile", {}),
                "materialFiles": data.get("materialFiles", {}),
                "poseFile": data.get("poseFile", {}),
            }
        return {
            "schema": "CCSkin.Receipt.v2",
            "singleOutfitReceipt": True,
            "product": PRODUCT,
            "id": PACK_ID,
            "app": data.get("app", ""),
            "releaseId": data.get("releaseId", ""),
            "launcherVersion": data.get("launcherVersion"),
            "version": data.get("version", ""),
            "variant": data.get("variant", "glow-switch"),
            "packSha256": data.get("packSha256", ""),
            "outfits": outfits,
            "voiceInstalled": bool(data.get("voiceInstalled")),
            "voiceFiles": data.get("voiceFiles", {}),
            "updatedAt": data.get("updatedAt", ""),
        }
    except Exception:
        return None


def inspect_undo_state(app: Path, state_dir: Path) -> tuple[bool, str, Path | None, dict[str, Any] | None]:
    ptr = state_dir / "latest-backup.txt"
    if not ptr.is_file():
        return False, "尚未执行变更，暂无可撤销记录", None, None
    bid = ptr.read_text("utf-8").strip()
    if not bid:
        return False, "暂无可撤销记录", None, None
    bdir = state_dir / "backups" / bid
    meta_path = bdir / "meta.json"
    if not meta_path.is_file():
        return False, "上次备份元数据缺失，无法撤销", None, None
    try:
        meta = json.loads(meta_path.read_bytes().decode("utf-8"))
    except Exception:
        return False, "上次备份元数据损坏，无法撤销", None, None
    if meta.get("status") != "committed":
        return False, "上次备份已撤销或未提交", None, None

    data_dir = app / "Data"
    drifted = []
    for entry in meta.get("entries", []):
        scope = entry.get("scope", "data")
        target = (state_dir / entry["rel"]) if scope == "state" else (data_dir / entry["rel"])
        post_sha = entry.get("post_sha256")
        if post_sha is None:
            if target.exists():
                drifted.append(entry["rel"])
        else:
            if not target.is_file() or sha256_file(target) != post_sha:
                drifted.append(entry["rel"])

    if drifted:
        sample = "、".join(drifted[:3]) + (" 等" if len(drifted) > 3 else "")
        return (
            False,
            f"上次变更后以下文件已被其他操作修改（{sample}），已禁用撤销以防覆盖其他模组",
            bdir,
            meta,
        )

    act = ACTION_LABEL.get(meta.get("action", ""), meta.get("action", "操作"))
    ts = meta.get("timestamp", "")
    return True, f"可撤销上次「{act}」（{ts}）", bdir, meta


def wardrobe_tips(menu_dir: Path, states: list[dict[str, Any]]) -> list[str]:
    """Find stale or incompatible single-piece selections without changing the player's preferences."""
    sel = menu_dir / "selections.txt"
    if not sel.is_file():
        return []
    ours = {7900 + st["slot"]: st for st in states
            if isinstance(st.get("slot"), int) and st.get("ourRow") and not st.get("hasConflict")}
    def current(model):
        st = ours.get(model)
        return bool(st and st.get("poseRowState") == "正常"
                    and st.get("skinRowState") == "正常"
                    and set(st["ourRow"].get("parts", [])) == set(st["meta"]["skin"]["parts"]))
    issues = []
    try:
        lines = sel.read_text("utf-8-sig", errors="replace").splitlines()
    except OSError:
        return ["未能读取衣柜搭配。游戏内请用「本套原样」恢复单件。"]
    for row in lines:
        cells = row.split()
        if len(cells) < 10 or not cells[0].isdigit():
            continue
        try:
            hero, base, suit, head, body, item, leg = map(int, cells[:7])
        except ValueError:
            continue
        if not (0 <= hero <= 10) or suit not in ours:
            continue
        bad = []
        if (head not in (-1, suit) and not (current(suit) and current(head))):
            bad.append("头部")
        if body not in (-1, suit):
            bad.append("身体")
        if item not in (-2, -1, suit) and not (current(suit) and current(item)):
            bad.append("配件")
        veil = ours[suit]["meta"]["id"] == "gothic_witch" and "lg" in ours[suit]["meta"]["skin"]["parts"]
        if leg not in (-1, suit) and not (veil and leg == -2):
            bad.append("头纱" if veil else "旧腿部")
        if bad:
            h = "共用外观" if hero == 10 else "英雄编号 " + str(hero)
            issues.append(f"{h}的{ours[suit]['displayName']}有跨版本或其他单件搭配（{'、'.join(bad)}）。")
    return list(dict.fromkeys(issues))


def explain_wardrobe(ctx: dict[str, Any], menu_dir: Path, states: list[dict[str, Any]]):
    issues = wardrobe_tips(menu_dir, states)
    if issues:
        tip = "如有缺件，用 F5 → 换装重新选整套，在「调整 → 单件替换」选「本套原样」。未改动你的搭配。"
        ctx["items"].insert(0, {"name": "单件替换", "state": "请核对", "detail": issues[0] + tip})
        ctx["logs"].extend(issues + [tip])
    else:
        ctx["items"].append({"name": "单件替换", "state": "提示",
                             "detail": "选择「调整 → 单件替换」切换配件，手和腿随衣装切换。觉醒魔女请用「魔女头纱」隐藏头纱，头部选「本套原样」。"})




def check_wardrobe_references(menu_dir: Path, models: list[int], voice_id: int) -> tuple[set[int], bool]:
    """Return (equipped_models_set, voice_in_use) from WardrobePanel selections/voice-selected."""
    used_models: set[int] = set()
    voice_used = False
    v_tokens = {str(voice_id), str(voice_id + 10)}
    model_tokens = {str(m): m for m in models}
    vsel = menu_dir / "voice-selected.txt"
    if vsel.is_file():
        if vsel.read_text("utf-8-sig", errors="replace").strip() in v_tokens:
            voice_used = True
    sel = menu_dir / "selections.txt"
    if sel.is_file():
        for line in sel.read_text("utf-8-sig", errors="replace").splitlines():
            t = line.split()
            if len(t) >= 10 and t[0].isdigit():
                for tok in t[2:7]:
                    if tok in model_tokens:
                        used_models.add(model_tokens[tok])
                if t[9] in v_tokens:
                    voice_used = True
    return used_models, voice_used


def is_legacy_pose_ours(pose_path: Path, expected_bone_names_sha: str, expected_internal_name: str) -> bool:
    if not pose_path.is_file():
        return False
    try:
        obj = json.loads(pose_path.read_bytes().decode("utf-8-sig"))
    except Exception:
        return False
    if obj.get("schema") != "EldenNR.PoseRetarget.Profile.v1":
        return False
    if str(obj.get("name", "")).casefold() != expected_internal_name.casefold():
        return False
    target = obj.get("target")
    if not isinstance(target, list) or not target:
        return False
    bones_sha = sha256_bytes("\n".join(str(b.get("name", "")) for b in target).encode("utf-8"))
    if bones_sha == expected_bone_names_sha:
        return True
    # The published 1.1.1 white outfit predates the shared target list.
    # Require the complete, normalized template and a valid 10-hero slot.
    if expected_internal_name != "CC_Straitjacket":
        return False
    ids = obj.get("skinIds")
    if not any(ids == slot_skin_ids(i) for i in range(30)):
        return False
    try:
        raw = json.dumps(dict(obj, skinIds=[]), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        return False
    return sha256_bytes(raw) == "f3f8a0926ddee5e258a27eb874b1559de2525c33181f81279058cceeb7114627"


def scan_voices(
    app_data: Path,
    pack_voice: dict[str, Any],
    receipt: dict[str, Any] | None,
) -> dict[str, Any]:
    """Inspect installed voice & voice icon and detect any conflicts with other packs."""
    if not pack_voice.get("included",True):
        return {"state":"external","managed":False,"detail":"衣装版保留现有语音。"}
    panel_dir = app_data / "Runtime" / "Native" / "WardrobePanel"
    menu_dir = panel_dir / "WardrobePanel"
    icons_dir = menu_dir / "icons"
    user_voices_dir = app_data / "Skins" / "_voices"
    builtin_voices_dir = panel_dir / "voice-packs"

    vid = int(pack_voice["id"])
    v_name = pack_voice["nrvoiceName"]
    i_name = pack_voice["iconName"]
    v_dest = user_voices_dir / v_name
    i_dest = icons_dir / i_name
    expected_v_sha = pack_voice["nrvoiceSha256"]
    expected_i_sha = pack_voice["iconSha256"]
    legacy_v_shas = set(pack_voice.get("legacyVoiceSha256", []))
    legacy_i_shas = set(pack_voice.get("legacyIconSha256", []))
    our_media_ids = set(pack_voice.get("mediaIds", []))

    vp_marker = panel_dir / "VoicePack.v1"
    voice_supported = vp_marker.is_file() and vp_marker.read_text("utf-8-sig", errors="replace").strip() == "NRVOICE1"

    result: dict[str, Any] = {
        "supported": voice_supported,
        "voiceDest": v_dest,
        "iconDest": i_dest,
        "state": "absent",
        "detail": "",
        "conflicts": [],
        "managed": False,
        "fullCount": 0,
    }
    if not voice_supported:
        result["state"] = "unsupported"
        result["detail"] = "当前衣柜目录缺少 VoicePack.v1（NRVOICE1），不支持独立语音"
        return result

    for d in (user_voices_dir, icons_dir):
        if d.exists():
            assert_no_reparse(d)

    receipt_v_sha = (receipt or {}).get("voiceFiles", {}).get(v_name)
    receipt_i_sha = (receipt or {}).get("voiceFiles", {}).get(i_name)
    v_exists = v_dest.is_file()
    i_exists = i_dest.is_file()
    v_sha = sha256_file(v_dest) if v_exists else None
    i_sha = sha256_file(i_dest) if i_exists else None

    v_is_ours = False
    i_is_ours = False
    if v_exists:
        assert_no_reparse(v_dest)
        if v_sha == expected_v_sha or v_sha in legacy_v_shas or (receipt_v_sha and v_sha == receipt_v_sha):
            v_is_ours = True
        elif receipt and receipt.get("voiceInstalled"):
            v_is_ours = True
    if i_exists:
        assert_no_reparse(i_dest)
        if i_sha == expected_i_sha or i_sha in legacy_i_shas or (receipt_i_sha and i_sha == receipt_i_sha):
            i_is_ours = True
        elif receipt and receipt.get("voiceInstalled"):
            i_is_ours = True

    conflicts: list[str] = []
    full_count = 0
    for folder in (user_voices_dir, builtin_voices_dir):
        if not folder.is_dir():
            continue
        assert_no_reparse(folder)
        for f in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
            if f == v_dest:
                continue
            if re.match(rf"^{vid}[.-]", f.name):
                conflicts.append(f"存在占用编号 {vid} 的其他语音文件：{f.name}")
                continue
            if not f.name.lower().endswith(".nrvoice") or not f.is_file():
                continue
            assert_no_reparse(f)
            try:
                with f.open("rb") as inp:
                    hdr = inp.read(256)
                    if len(hdr) != 256 or hdr[:8] != b"NRVOICE1":
                        continue
                    f_vid, f_kind, f_icon, f_n, f_size = struct.unpack_from("<5I", hdr, 8)
                    lbl_len = struct.unpack_from("<I", hdr, 36)[0]
                    f_lbl = hdr[40 : 40 + min(lbl_len, 184)].decode("utf-8", errors="replace")
                    if f_vid == vid or f_icon == vid:
                        conflicts.append(f"语音或图标编号 {vid} 与 {f.name} 冲突")
                    if f_lbl == pack_voice["label"]:
                        conflicts.append(f"存在同名语音「{f_lbl}」：{f.name}")
                    if f_kind == 0:
                        full_count += 1
                    if f_n <= 4096 and f_size == f.stat().st_size:
                        for _ in range(f_n):
                            ent = inp.read(24)
                            if len(ent) < 24:
                                break
                            mid = struct.unpack_from("<I", ent, 0)[0]
                            if mid in our_media_ids:
                                conflicts.append(f"音频条目编号 {mid} 与 {f.name} 冲突")
                                break
            except OSError:
                continue

    if icons_dir.is_dir():
        for f in icons_dir.glob(f"{vid}.*"):
            if f == i_dest and i_is_ours:
                continue
            conflicts.append(f"语音头像编号 {vid} 已被占用：{f.name}")

    if v_exists and not v_is_ours:
        conflicts.append(f"目标语音文件已存在且来源未知：{v_name}")
    if i_exists and not i_is_ours:
        conflicts.append(f"目标头像文件已存在且来源未知：{i_name}")
    if full_count >= 512 and not v_is_ours:
        conflicts.append("整合包独立语音数量已达 512 上限")

    result["conflicts"] = conflicts
    result["fullCount"] = full_count

    if conflicts:
        result["state"] = "conflict"
        result["detail"] = "；".join(conflicts[:2])
        return result

    if not v_exists and not i_exists:
        if receipt and receipt.get("voiceInstalled"):
            result["state"] = "corrupt"
            result["managed"] = True
            result["detail"] = "受管语音与头像文件已丢失，可修复或补装"
        else:
            result["state"] = "absent"
            result["detail"] = "尚未安装日语语音"
        return result

    if v_exists and i_exists and v_sha == expected_v_sha and i_sha == expected_i_sha:
        result["state"] = "ok"
        result["managed"] = True
        result["detail"] = f"{PRODUCT} · 日语（{pack_voice['clipCount']} 段，全套装共用）与渲染头像 27163.png 校验通过"
        return result

    if (v_exists and v_sha in legacy_v_shas) and (not i_exists or i_sha in legacy_i_shas or i_sha == expected_i_sha):
        result["state"] = "legacy"
        result["managed"] = bool(receipt and receipt.get("voiceInstalled"))
        result["detail"] = f"发现旧版语音，更新后将统一更名为 {PRODUCT} 并更换渲染头像"
        return result

    if (
        receipt
        and receipt.get("voiceInstalled")
        and v_exists
        and i_exists
        and v_sha == receipt_v_sha
        and i_sha == receipt_i_sha
    ):
        result["state"] = "outdated"
        result["managed"] = True
        result["detail"] = "已装语音版本与当前离线包不同，可随更新同步"
        return result

    result["state"] = "corrupt"
    result["managed"] = bool(v_is_ours or i_is_ours)
    missing_bits = []
    if not v_exists:
        missing_bits.append(f"缺少 {v_name}")
    elif v_sha != expected_v_sha:
        missing_bits.append(f"{v_name} 校验不符")
    if not i_exists:
        missing_bits.append(f"缺少 {i_name}")
    elif i_sha != expected_i_sha:
        missing_bits.append(f"{i_name} 校验不符")
    result["detail"] = "，".join(missing_bits) + "，可执行修复"
    return result


def pose_headers(directory: Path, profiles: list[dict], known: dict) -> dict:
    """Parse each registered pose at most once, using signed lookups only for byte-identical files."""
    headers = {}
    for ref in profiles:
        name = str(ref.get("file",""))
        if not name or name in headers:
            continue
        path = directory / name
        if not path.is_file():
            continue
        assert_no_reparse(path)
        try:
            raw = path.read_bytes()
            match = known.get(sha256_bytes(raw)) if known else None
            if match is not None:
                headers[name] = (match[0].casefold(), set(match[1]))
            else:
                data = json.loads(raw.decode("utf-8-sig"))
                headers[name] = (str(data.get("name","")).casefold(),
                                 {n for n in data.get("skinIds",[]) if type(n) is int})
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            continue
    return headers


def find_unregistered_custom_poses(
    pose_dir: Path,
    pose_cfg: dict[str, Any],
    user_rows: list[dict[str, Any]],
    own_slots: set[int],
    own_pose_files: set[str],
    registered: dict,
) -> list[dict[str, Any]]:
    """Detect other installed custom skins whose valid pose JSONs exist on disk but were wiped from config.toml."""
    if not pose_dir.is_dir():
        return []
    other_rows = {r["slot"]: r for r in user_rows if r["slot"] not in own_slots}
    if not other_rows:
        return []

    own_pose_cf = {fn.casefold() for fn in own_pose_files}
    reg_files = {str(p.get("file", "")).casefold() for p in pose_cfg.get("profiles", [])}
    reg_names: set[str] = set()
    reg_ids: set[int] = set()
    for reg_name, sids in registered.values():
        reg_names.add(reg_name)
        reg_ids.update(sids)

    found: list[dict[str, Any]] = []
    seen_names: set[str] = set(reg_names)
    seen_ids: set[int] = set(reg_ids)

    for f in sorted(pose_dir.glob("*.json"), key=lambda x: x.name.casefold()):
        if f.name.casefold() in reg_files or f.name.casefold() in own_pose_cf:
            continue
        if not re.fullmatch(r'[^\\/:*?"<>\x00-\x1f|\']+\.json', f.name) or f.name.startswith("."):
            continue
        try:
            assert_no_reparse(f)
            raw = f.read_bytes()
            obj = json.loads(raw.decode("utf-8-sig"))
        except Exception:
            continue
        if obj.get("schema") != "EldenNR.PoseRetarget.Profile.v1":
            continue
        pname = str(obj.get("name", "")).strip()
        if not pname or pname.casefold() in seen_names:
            continue
        src = obj.get("source")
        dst = obj.get("target")
        if not isinstance(src, list) or len(src) != 150 or not isinstance(dst, list) or not dst:
            continue
        sm = obj.get("secondaryMotion") or {}
        if sm.get("engine") == "native-physbone-v1":
            nodes = {n.get("bone") for c in sm.get("chains", []) for n in c.get("nodes", [])}
            if len(nodes) > 512:
                continue
        sids = obj.get("skinIds")
        if not isinstance(sids, list) or not sids or not all(type(k) is int and k > 0 for k in sids):
            continue
        if seen_ids.intersection(sids):
            continue
        matched_slots = [s for s in other_rows if set(slot_skin_ids(s)) == set(sids)]
        if len(matched_slots) != 1:
            continue
        mslot = matched_slots[0]
        seen_names.add(pname.casefold())
        seen_ids.update(sids)
        found.append(
            {
                "file": f.name,
                "name": pname,
                "slot": mslot,
                "model": 7900 + mslot,
                "skinName": str(other_rows[mslot].get("name", f"槽位{mslot + 1}")),
                "sha256": sha256_bytes(raw),
            }
        )
    return found


def _parse_selected_outfits(raw_arg: str | None, available_ids: list[str]) -> set[str]:
    if raw_arg is None or raw_arg.strip().lower() == "all":
        return set(available_ids)
    cleaned = raw_arg.strip()
    if not cleaned or cleaned.lower() == "none":
        return set()
    req = [x.strip() for x in cleaned.split(",") if x.strip()]
    avail_set = set(available_ids)
    return {x for x in req if x in avail_set}


def installation_state(app: Path, state: Path) -> tuple:
    """A long import must never overwrite a wardrobe or profile list changed after inspection."""
    paths = (
        app / "Data/Skins/_user/user-skins.json",
        app / "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml",
        app / "Data/Runtime/release-version.json",
        state / "receipt.json",
    )
    values = []
    for file in paths:
        assert_no_reparse(file)
        values.append(sha256_file(file) if file.is_file() else None)
    return tuple(values)


def commit_guard(ctx: dict[str, Any]) -> None:
    app = ctx["app"]
    if not (ctx["testIgnoreRunning"] and (app / "Data/.cc-test-lab").is_file()):
        if running_game_processes():
            raise ManagerError("游戏或启动器已打开，未写入。请退出后再操作。")
    if not ctx["packSha256"] or sha256_file(ctx["packPath"]) != ctx["packSha256"]:
        raise ManagerError("离线包已变更，未写入。请重新检测。")
    if installation_state(app,ctx["stateDir"]) != ctx["originalState"]:
        raise ManagerError("整合包、衣柜或姿态登记已变更，未写入。请重新检测。")


def analyze(
    app: Path,
    pack_path: Path,
    with_voice: bool,
    state_dir: Path,
    selected_outfits_arg: str | None = "all",
    test_ignore_running: bool = False,
    full: bool = True,
) -> dict[str, Any]:
    """Run full read-only inspection of pack, game runtime, all outfits, pose, voice, and backups."""
    ctx: dict[str, Any] = {
        "app": app,
        "packPath": pack_path,
        "bundled": pack_path.resolve() == DEFAULT_PACK.resolve(),
        "withVoice": with_voice,
        "stateDir": state_dir,
        "logs": [],
        "items": [],
        "manifest": None,
        "packSha256": None,
        "releaseId": None,
        "launcherVersion": None,
        "importDllName": None,
        "runtimeMode": "full",
        "gameVersion": "",
        "gameDir": None,
        "receipt": None,
        "running": [],
        "usedSlots": 0,
        "installedVersion": "未安装",
        "packageVersion": "",
        "outfitsState": [],
        "selectedOutfitIds": set(),
        "selectedOutfitsArg": selected_outfits_arg,
        "testIgnoreRunning": test_ignore_running,
        "unregisteredPeers": [],
        "needsVoiceWrite": False,
        "voiceInfo": None,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": False,
        "undoDir": None,
        "undoMeta": None,
        "userSkinsDoc": None,
        "userSkinsRows": [],
        "hasConflict": False,
        "fatalBlock": False,
        "status": "需要处理",
        "message": "",
        "ok": True,
    }

    assert_no_reparse(app)
    data_dir = app / "Data"
    assert_no_reparse(data_dir)
    receipt = read_receipt(state_dir)
    ctx["receipt"] = receipt
    ctx["originalState"] = installation_state(app,state_dir) if full else None

    # 0. Backup / undo status
    can_undo, undo_detail, undo_dir, undo_meta = inspect_undo_state(app, state_dir)
    ctx["canUndo"] = can_undo
    ctx["undoDir"] = undo_dir
    ctx["undoMeta"] = undo_meta

    # 1. Process status
    if test_ignore_running and (data_dir / ".cc-test-lab").is_file():
        running = []
    else:
        try:
            running = running_game_processes()
        except Exception as exc:
            raise ManagerError(f"未能确认游戏是否关闭。{exc}") from exc
    ctx["running"] = running

    # 2. Verify .ccpack signature and payload hashes
    try:
        manifest, pack_sha = inspect_pack(pack_path,full)
        ctx["manifest"] = manifest
        ctx["packSha256"] = pack_sha
        if not manifest["voice"].get("included",True):
            ctx["withVoice"] = with_voice = False
        ctx["packageVersion"] = manifest["version"]
        outfits_meta = manifest["outfits"]
        outfit_labels = " + ".join(o["label"] for o in outfits_meta)
        src_desc = "随附包" if ctx["bundled"] else pack_path.name
        ctx["items"].append(
            {
                "name": "离线包完整校验" if full else "离线包清单签名",
                "state": "通过",
                "detail": f"v{manifest['version']} · 含 {len(outfits_meta)} 套外观（{outfit_labels}）· RSA-3072 签名通过（{src_desc}）",
            }
        )
    except ManagerError as exc:
        ctx["fatalBlock"] = True
        ctx["items"].append({"name": "更新包校验", "state": "无效", "detail": str(exc)})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "更新包无效"
        ctx["message"] = str(exc)
        ctx["ok"] = can_undo
        return ctx

    available_ids = [o["id"] for o in outfits_meta]
    selected_ids = _parse_selected_outfits(selected_outfits_arg, available_ids)
    ctx["selectedOutfitIds"] = selected_ids

    # 3. Verify game runtime version & Launcher/Runtime DLL hashes independently
    rel_file = data_dir / "Runtime" / "release-version.json"
    rel_info = json.loads(rel_file.read_bytes().decode("utf-8-sig"))
    release_id = str(rel_info.get("releaseId", ""))
    ctx["releaseId"] = release_id
    ctx["gameVersion"] = DISPLAY_VERSION_BY_RELEASE.get(release_id, release_id or "未知版本")

    supported_runtimes, supported_launchers = import_support(manifest)
    version_errors = []
    matched_launcher = None
    matched_import_dll = None

    if supported_runtimes and supported_launchers:
        if release_id not in supported_runtimes:
            version_errors.append(f"当前基米整合包版本 {release_id or '未知'} 不在支持列表（已适配 beta8 / beta9 / beta11 / beta13）")
        else:
            for rel_dll, expected_hash in supported_runtimes[release_id].items():
                fp = app / rel_dll
                if not fp.is_file():
                    version_errors.append(f"缺少整合包运行库 {Path(rel_dll).name}")
                else:
                    assert_no_reparse(fp)
                    if sha256_file(fp) != expected_hash:
                        version_errors.append(f"整合包运行库校验不符：{Path(rel_dll).name}")

        launcher_missing = []
        launcher_hashes: dict[str, str] = {}
        for dll_name in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll", "coreclr.dll"):
            fp = app / dll_name
            if not fp.is_file():
                launcher_missing.append(dll_name)
            else:
                assert_no_reparse(fp)
                launcher_hashes[dll_name] = sha256_file(fp)
        if launcher_missing:
            version_errors.append(f"缺少启动器核心文件：{', '.join(launcher_missing)}")
        else:
            for lver, lmeta in supported_launchers.items():
                if lmeta.get("files") == launcher_hashes:
                    matched_launcher = lver
                    matched_import_dll = lmeta.get("importDll")
                    break
            if matched_launcher is None:
                version_errors.append("启动器程序集版本不在支持列表（已适配启动器 1.3.3 / 1.3.4 / 1.3.5 / 1.3.6 / 1.3.7）")
            else:
                if matched_import_dll not in IMPORT_DLL_BY_RELEASE.values():
                    raise ManagerError("离线包指定了未知导入模块。")
                import_dll = ROOT / matched_import_dll
                assert_no_reparse(import_dll)
                if not import_dll.is_file():
                    version_errors.append(f"管理器缺少对应导入模块：{import_dll.name}")
    else:
        supported = manifest.get("supportedVersions", {})
        if release_id not in supported or release_id not in IMPORT_DLL_BY_RELEASE:
            version_errors.append(f"当前基米版本 {release_id or '未知'} 不在支持列表（已适配 beta8 / beta9 / beta11 / beta13）")
        else:
            for rel_dll, expected_hash in supported[release_id].items():
                fp = app / rel_dll
                if not fp.is_file():
                    version_errors.append(f"缺少运行库 {rel_dll}")
                else:
                    assert_no_reparse(fp)
                    if sha256_file(fp) != expected_hash:
                        version_errors.append(f"运行库校验不符：{Path(rel_dll).name}")
            matched_import_dll = IMPORT_DLL_BY_RELEASE[release_id]
            import_dll = ROOT / matched_import_dll
            if not import_dll.is_file():
                version_errors.append(f"管理器缺少对应导入模块：{import_dll.name}")

    ctx["launcherVersion"] = matched_launcher
    ctx["importDllName"] = matched_import_dll

    userskins_v2 = data_dir / "Runtime" / "Native" / "WardrobePanel" / "UserSkins.v2"
    if not userskins_v2.is_file():
        version_errors.append("缺少 30 槽衣柜标记 UserSkins.v2")

    settings_path = data_dir / "settings-v1.json"
    game_dir = None
    game_dir_err = None
    if settings_path.is_file():
        try:
            gd_raw = json.loads(settings_path.read_bytes().decode("utf-8-sig")).get("gameDirectory", "")
            if gd_raw:
                cand = Path(gd_raw)
                if (cand / "nightreign.exe").is_file() and (cand / "oo2core_9_win64.dll").is_file():
                    game_dir = cand
                else:
                    game_dir_err = f"游戏本体目录缺少 nightreign.exe 或 oo2core_9_win64.dll：{gd_raw}"
            else:
                game_dir_err = "settings-v1.json 未配置 gameDirectory"
        except Exception as exc:
            game_dir_err = f"读取 settings-v1.json 失败：{exc}"
    else:
        game_dir_err = "缺少 settings-v1.json（请先启动一次基米启动器绑定游戏目录）"
    if game_dir:
        dll = game_dir / "oo2core_9_win64.dll"
        assert_no_reparse(dll)
        if sha256_file(dll) != stream_module().GAME_DLL:
            game_dir_err = "游戏压缩库版本与此离线包不匹配，请核对游戏版本及目录。"
            game_dir = None
    ctx["gameDir"] = game_dir

    if version_errors:
        pose_cfg_path_probe = data_dir / "Runtime" / "Native" / "SponsorPose" / "pose-retarget" / "config.toml"
        schema_compatible = False
        if userskins_v2.is_file() and pose_cfg_path_probe.is_file():
            try:
                parse_pose_config(pose_cfg_path_probe)
                read_user_skins(data_dir / "Skins" / "_user" / "user-skins.json")
                schema_compatible = True
            except ManagerError:
                schema_compatible = False
        if not schema_compatible:
            ctx["fatalBlock"] = True
            ctx["items"].append({"name": "游戏版本", "state": "不支持", "detail": "；".join(version_errors)})
            ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
            ctx["status"] = "版本不支持"
            ctx["message"] = version_errors[0]
            ctx["ok"] = can_undo
            return ctx
        ctx["runtimeMode"] = "compat"
        ctx["items"].append(
            {
                "name": "游戏版本",
                "state": "待检查",
                "detail": (
                    f"基米 {ctx['gameVersion']}（新版本兼容模式：支持检测与修复姿态登记/语音；"
                    "如需导入或重建外观部件请等待新版管理器适配）"
                ),
            }
        )
    else:
        ctx["runtimeMode"] = "full"
        l_note = f" / 启动器 {matched_launcher}" if matched_launcher else ""
        gd_note = " · 游戏本体目录已定位" if game_dir else f" · 注意：{game_dir_err}"
        ctx["items"].append(
            {
                "name": "游戏版本",
                "state": "正常" if game_dir else "待检查",
                "detail": f"基米 {ctx['gameVersion']}{l_note} · 核心运行库校验通过 · 支持 30 个自制槽位{gd_note}",
            }
        )

    # 4. Process status row
    if running:
        ctx["items"].append(
            {
                "name": "运行状态",
                "state": "待处理",
                "detail": f"检测到正在运行（{', '.join(running)}），执行变更前请先完全退出游戏和启动器（含托盘）",
            }
        )
    else:
        ctx["items"].append({"name": "运行状态", "state": "正常", "detail": "未检测到游戏或基米启动器运行"})

    # 5. Read user-skins.json, config.toml, and voice
    user_root = data_dir / "Skins" / "_user"
    user_manifest_path = user_root / "user-skins.json"
    pose_dir = data_dir / "Runtime" / "Native" / "SponsorPose" / "pose-retarget"
    config_toml_path = pose_dir / "config.toml"
    menu_dir = data_dir / "Runtime" / "Native" / "WardrobePanel" / "WardrobePanel"
    voice_meta = manifest["voice"]

    try:
        us_doc, rows = read_user_skins(user_manifest_path)
    except ManagerError as exc:
        ctx["fatalBlock"] = True
        ctx["items"].append({"name": "外观清单", "state": "损坏", "detail": str(exc)})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "清单异常"
        ctx["message"] = str(exc)
        ctx["ok"] = can_undo
        return ctx

    ctx["userSkinsDoc"] = us_doc
    ctx["userSkinsRows"] = rows
    occupied_slots = {r["slot"] for r in rows}
    ctx["usedSlots"] = len(occupied_slots)

    try:
        pose_cfg = parse_pose_config(config_toml_path)
    except ManagerError as exc:
        ctx["fatalBlock"] = True
        ctx["items"].append({"name": "姿态配置", "state": "异常", "detail": str(exc)})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "姿态配置异常"
        ctx["message"] = str(exc)
        ctx["ok"] = can_undo
        return ctx

    voice_info = scan_voices(data_dir, voice_meta, receipt)
    ctx["voiceInfo"] = voice_info

    # 6. Match every outfit in manifest["outfits"] against user-skins.json (2-pass to avoid cross-outfit collision)
    receipt_outfits = dict((receipt or {}).get("outfits", {}))
    pose_ours_map: dict[str, bool] = {}
    matched_rows_by_oid: dict[str, list[dict[str, Any]]] = {}
    claimed_row_slots: set[int] = set()

    for om in outfits_meta:
        oid = om["id"]
        sm = om["skin"]
        pm = om["pose"]
        p_path = pose_dir / pm["file"]
        p_ours = is_legacy_pose_ours(p_path, pm["targetBoneNamesSha256"], pm["internalName"])
        pose_ours_map[oid] = p_ours
        o_rec = receipt_outfits.get(oid)
        matches = []
        for r in rows:
            is_print = r.get("print") == sm["print"]
            is_rec_slot = bool(o_rec and r["slot"] == o_rec.get("slot") and r.get("source") == sm["sourceModel"])
            if is_print or is_rec_slot:
                matches.append(r)
                claimed_row_slots.add(r["slot"])
        matched_rows_by_oid[oid] = matches

    # Check stranger conflicts and duplicates per outfit
    stranger_conflicts_by_oid: dict[str, list[dict[str, Any]]] = {}
    for om in outfits_meta:
        oid = om["id"]
        sm = om["skin"]
        known_names = {sm["name"].casefold(), *(n.casefold() for n in sm.get("legacyNames", []))}
        strangers = [
            r for r in rows if r["slot"] not in claimed_row_slots and str(r.get("name", "")).casefold() in known_names
        ]
        stranger_conflicts_by_oid[oid] = strangers
        if strangers or len(matched_rows_by_oid[oid]) > 1:
            ctx["hasConflict"] = True

    # Prune stale per-outfit receipts if user deleted all files of that outfit externally
    parts_dir = user_root / "content" / "parts"
    faces_dir = user_root / "faces"
    mats_dir = user_root / "materials"
    effective_o_receipt: dict[str, dict[str, Any] | None] = {}
    for om in outfits_meta:
        oid = om["id"]
        o_rec = receipt_outfits.get(oid)
        our_row = matched_rows_by_oid[oid][0] if len(matched_rows_by_oid[oid]) == 1 else None
        if our_row is None and o_rec is not None:
            r_slot = o_rec.get("slot")
            r_model = 7900 + r_slot if isinstance(r_slot, int) and 0 <= r_slot < 30 else None
            has_any = False
            if r_model is not None:
                has_any = any(
                    (parts_dir / fn).exists() for fn in om["skin"]["slots"][str(r_slot)]["files"]
                ) or (faces_dir / f"{r_model}.bin").exists()
            p_path = pose_dir / om["pose"]["file"]
            if not has_any and not p_path.exists():
                o_rec = None
        effective_o_receipt[oid] = o_rec

    has_any_voice_file = (bool((receipt or {}).get("voiceInstalled")) if voice_info["state"]=="external"
                          else voice_info["voiceDest"].exists() or voice_info["iconDest"].exists())
    if receipt is not None and not any(effective_o_receipt.values()) and not has_any_voice_file:
        receipt = None
        ctx["receipt"] = None
        voice_info = scan_voices(data_dir, voice_meta, None)
        ctx["voiceInfo"] = voice_info

    # Compute pool of truly free slots (excluding occupied slots and any live receipt slots)
    reserved_slots = set(occupied_slots)
    for oid, o_rec in effective_o_receipt.items():
        if o_rec is not None and isinstance(o_rec.get("slot"), int):
            reserved_slots.add(o_rec["slot"])
    free_slots_pool = [s for s in range(30) if s not in reserved_slots]

    ctx["availableSlots"] = list(free_slots_pool)

    # Collect equipped models once
    all_candidate_models: list[int] = []
    for om in outfits_meta:
        oid = om["id"]
        our_row = matched_rows_by_oid[oid][0] if len(matched_rows_by_oid[oid]) == 1 else None
        o_rec = effective_o_receipt[oid]
        if our_row is not None:
            all_candidate_models.append(7900 + our_row["slot"])
        elif o_rec is not None and isinstance(o_rec.get("slot"), int):
            all_candidate_models.append(7900 + o_rec["slot"])
    equipped_models, voice_in_use = check_wardrobe_references(menu_dir, all_candidate_models, int(voice_meta["id"]))

    pack_ver_tuple = parse_semver(manifest["version"])
    pose_entries = pose_cfg.get("profiles", [])
    registered = pose_headers(pose_dir, pose_entries, manifest.get("poseIndex", {}))
    own_pose_files = {om["pose"]["file"] for om in outfits_meta}

    # Pre-open pack zip once to build expected pose bytes for each outfit
    with zipfile.ZipFile(pack_path, "r") as zf:
        pose_templates = {om["id"]: zf.read(om["pose"]["templateFile"]) for om in outfits_meta}

    # Evaluate each outfit in detail
    outfits_state: list[dict[str, Any]] = []
    own_active_slots: set[int] = set()

    for om in outfits_meta:
        oid = om["id"]
        label = om["label"]
        sm = om["skin"]
        pm = om["pose"]
        selected = oid in selected_ids
        matches = matched_rows_by_oid[oid]
        strangers = stranger_conflicts_by_oid[oid]
        o_rec = effective_o_receipt[oid]
        pose_json_path = pose_dir / pm["file"]
        pose_ours_on_disk = pose_ours_map[oid]

        st: dict[str, Any] = {
            "id": oid,
            "label": label,
            "displayName": sm["name"],
            "meta": om,
            "selected": selected,
            "ourRow": matches[0] if len(matches) == 1 and not strangers else None,
            "receipt": o_rec,
            "slot": None,
            "assignedFreeSlot": None,
            "installed": False,
            "managed": False,
            "isLegacy": False,
            "isUpgrade": False,
            "isDowngrade": False,
            "installedVersion": "未安装",
            "skinCorrupt": False,
            "poseCorrupt": False,
            "needsSkinStage": False,
            "needsPoseWrite": False,
            "hasConflict": False,
            "noSlot": False,
            "inUse": False,
            "summaryState": "未安装",
            "skinRowState": "未安装",
            "skinRowDetail": "",
            "poseRowState": "未安装",
            "poseRowDetail": "",
            "conflictMsg": "",
        }

        if strangers:
            st["hasConflict"] = True
            desc = "、".join(f"第 {r['slot'] + 1} 格（{r['model']} / {r['name']}）" for r in strangers)
            st["conflictMsg"] = f"检测到同名但来源不同的皮肤（{desc}），已停止自动覆盖以保护原有外观"
            st["summaryState"] = "冲突"
            st["skinRowState"] = "冲突"
            st["skinRowDetail"] = st["conflictMsg"]
            outfits_state.append(st)
            continue
        if len(matches) > 1:
            st["hasConflict"] = True
            desc = "、".join(f"第 {r['slot'] + 1} 格（{r['model']} / {r['name']}）" for r in matches)
            st["conflictMsg"] = f"同时发现多个「{sm['name']}」条目（{desc}），请先在基米启动器移除多余副本"
            st["summaryState"] = "冲突"
            st["skinRowState"] = "冲突"
            st["skinRowDetail"] = st["conflictMsg"]
            outfits_state.append(st)
            continue

        our_row = st["ourRow"]
        active_slot = (
            our_row["slot"]
            if our_row is not None
            else (o_rec.get("slot") if o_rec and o_rec.get("slot") not in occupied_slots else None)
        )
        st["slot"] = active_slot
        if active_slot is not None:
            own_active_slots.add(active_slot)

        # Assign next free slot for absent outfits (even if unchecked, peek only if selected so slots don't get wasted)
        target_slot_for_check = active_slot
        if our_row is None and o_rec is None:
            if selected:
                if free_slots_pool:
                    fs = free_slots_pool.pop(0)
                    st["assignedFreeSlot"] = fs
                    target_slot_for_check = fs
                else:
                    st["noSlot"] = True
            else:
                # Peek first free slot just for display
                if free_slots_pool:
                    st["assignedFreeSlot"] = free_slots_pool[0]
                    target_slot_for_check = free_slots_pool[0]

        # Pose conflict checks
        matching_pose_entries = [
            p for p in pose_entries if str(p.get("file", "")).casefold() == pm["file"].casefold()
        ]
        pose_conflict_msg = None
        if len(matching_pose_entries) > 1:
            pose_conflict_msg = f"config.toml 中存在多条重复的 {pm['file']} 登记"
        elif pose_json_path.is_file() and not pose_ours_on_disk:
            pose_conflict_msg = f"pose-retarget 目录中已有非本套的同名文件 {pm['file']}"
        elif target_slot_for_check is not None:
            want_ids = set(slot_skin_ids(target_slot_for_check))
            for fn, (reg_name, sids) in registered.items():
                if fn.casefold() == pm["file"].casefold():
                    continue
                if reg_name == pm["internalName"].casefold():
                    pose_conflict_msg = f"其他姿态文件 {fn} 占用了相同内部名称 {pm['internalName']}"
                    break
                overlap = want_ids.intersection(sids)
                if overlap:
                    pose_conflict_msg = f"目标槽位编号与 {fn} 冲突：{sorted(overlap)[:3]}"
                    break

        if pose_conflict_msg:
            st["hasConflict"] = True
            st["conflictMsg"] = pose_conflict_msg
            st["summaryState"] = "冲突"
            st["poseRowState"] = "冲突"
            st["poseRowDetail"] = pose_conflict_msg
            ctx["hasConflict"] = True
            outfits_state.append(st)
            continue

        # Case A: Absent (not installed yet)
        if our_row is None and o_rec is None:
            lod_desc = f"独立远景约 {sm.get('lodSizeMiB', 0):.1f} MiB"
            am_feat = str(om.get("amFeature") or ("红宝石光晕开关" if om.get("hasGlowSwitch") else "")).strip()
            glow_desc = f" · {am_feat}" if am_feat else ""
            expr_n = int(sm.get("expressionCount", 16))
            if not selected:
                st["summaryState"] = "未安装"
                st["skinRowState"] = "未安装"
                st["skinRowDetail"] = f"未勾选安装（{sm['name']} · {expr_n} 组表情 · {lod_desc}{glow_desc}；勾选即可随时补装）"
                st["poseRowState"] = "未安装"
                st["poseRowDetail"] = f"{pm['targetBoneCount']} 骨 · {pm.get('physBoneCount', 0)} 物理骨（未勾选）"
            elif st["noSlot"]:
                st["summaryState"] = "槽位不足"
                st["skinRowState"] = "不可用"
                st["skinRowDetail"] = "30 个自制槽位不足，请先在基米启动器腾出空位或取消勾选部分套装"
                st["poseRowState"] = "未安装"
                st["poseRowDetail"] = "待有空闲槽位后安装"
            else:
                fs = st["assignedFreeSlot"]
                st["summaryState"] = "未安装"
                st["skinRowState"] = "未安装"
                st["skinRowDetail"] = (
                    f"将自动安装到第 {fs + 1} 格（{7900 + fs}）并命名为「{sm['name']}」"
                    f"（{len(sm['parts'])} 近景 + {len(sm['parts'])} 独立远景 {sm.get('lodSizeMiB', 0):.1f} MiB + {expr_n} 组表情{glow_desc}）"
                )
                st["poseRowState"] = "未安装"
                st["poseRowDetail"] = f"{pm['file']}（{pm['targetBoneCount']} 骨 · {pm.get('physBoneCount', 0)} 物理骨）"
                st["needsSkinStage"] = True
                st["needsPoseWrite"] = True
            outfits_state.append(st)
            continue

        # Case B: Receipt exists but slot lost & taken by another skin
        if active_slot is None:
            st["installed"] = True
            st["managed"] = True
            st["skinCorrupt"] = True
            st["installedVersion"] = (o_rec or {}).get("version") or (receipt or {}).get("version") or "已受损"
            st["summaryState"] = "缺失"
            st["skinRowState"] = "缺失"
            st["skinRowDetail"] = "原登记槽位已丢失且被其他皮肤占用，请先卸载清理残留记录后再安装"
            st["poseRowState"] = "缺失"
            st["poseRowDetail"] = "原槽位已失效"
            outfits_state.append(st)
            continue

        # Case C: Installed (either row exists or receipt slot still free) -> full file-by-file verification
        st["installed"] = True
        slot = active_slot
        model = 7900 + slot
        st["inUse"] = model in equipped_models
        expected_slot = sm["slots"][str(slot)]
        expected_files: dict[str, dict[str, Any]] = expected_slot["files"]
        row_files_map = {f["name"]: f for f in (our_row.get("files", []) if our_row else [])}

        hq_missing, hq_mismatch = [], []
        lod_missing, lod_mismatch, lod_same_as_hq = [], [], []
        for fname, fmeta in expected_files.items():
            fp = parts_dir / fname
            is_lod = "_l." in fname
            if not fp.is_file():
                (lod_missing if is_lod else hq_missing).append(fname)
                continue
            assert_no_reparse(fp)
            disk_sha = sha256_file(fp)
            m_ent = row_files_map.get(fname)
            m_ok = m_ent is not None and m_ent.get("sha256") == fmeta["sha256"] and m_ent.get("length") == fmeta["length"]
            if disk_sha != fmeta["sha256"] or not m_ok:
                if is_lod:
                    hq_peer = parts_dir / fname.replace("_l.", ".")
                    if hq_peer.is_file() and disk_sha == sha256_file(hq_peer):
                        lod_same_as_hq.append(fname)
                    else:
                        lod_mismatch.append(fname)
                else:
                    hq_mismatch.append(fname)

        mat_problems = []
        row_mats = {m.get("key"): m for m in (our_row.get("materials", []) if our_row else [])}
        for m in sm.get("materials", []):
            mp = mats_dir / f"{m['key']}.matbin"
            if not mp.is_file():
                mat_problems.append(f"缺少材质 {m['key']}.matbin")
            else:
                assert_no_reparse(mp)
                if sha256_file(mp) != m["sha256"]:
                    mat_problems.append(f"材质 {m['key']}.matbin 校验不符")
            rm = row_mats.get(m["key"])
            if rm is None or rm.get("sha256") != m["sha256"] or rm.get("shader") != m["shader"]:
                mat_problems.append("清单材质登记不符")

        known_names = {sm["name"].casefold(), *(n.casefold() for n in sm.get("legacyNames", []))}
        row_meta_issues = []
        name_is_legacy = False
        if our_row is None:
            row_meta_issues.append("user-skins.json 缺少本套条目")
        else:
            if our_row.get("name") != sm["name"]:
                if str(our_row.get("name", "")).casefold() in known_names:
                    name_is_legacy = True
                    row_meta_issues.append(f"旧名「{our_row.get('name')}」→「{sm['name']}」")
                else:
                    row_meta_issues.append(f"名称不符「{our_row.get('name')}」")
            if bool(our_row.get("glow", False)) != bool(sm.get("glow", False)):
                row_meta_issues.append("光晕标记不符")
            if (our_row.get("partInfo") or {}) != (sm.get("partInfo") or {}):
                row_meta_issues.append("可拆开关标记不符")

        face_path = faces_dir / f"{model}.bin"
        face_state = "ok"
        if not face_path.is_file():
            face_state = "missing"
        else:
            assert_no_reparse(face_path)
            raw_face = face_path.read_bytes()
            ids_ok = len(raw_face) >= 184 and list(struct.unpack_from("<10I", raw_face, 144)) == slot_skin_ids(slot)
            if sha256_bytes(raw_face) != expected_slot["faceSha256"] or not ids_ok:
                face_state = "mismatch"

        expected_pose_bytes = build_pose_bytes(pose_templates[oid], slot)
        expected_pose_sha = sha256_bytes(expected_pose_bytes)
        pose_state = "ok"
        pose_exact_match = False
        pose_detail = f"{pm['file']} 与 config.toml 哈希通过（{pm['targetBoneCount']} 骨 · {pm.get('physBoneCount', 0)} 物理骨 · {model}）"
        if not pose_json_path.is_file():
            pose_state = "missing"
            pose_detail = f"缺少姿态配置文件 {pm['file']}"
        else:
            assert_no_reparse(pose_json_path)
            disk_pose_bytes = pose_json_path.read_bytes()
            disk_pose_sha = sha256_bytes(disk_pose_bytes)
            entry_ok = (
                len(matching_pose_entries) == 1
                and str(matching_pose_entries[0].get("sha256", "")).lower() == disk_pose_sha
            )
            try:
                disk_pose_obj = json.loads(disk_pose_bytes.decode("utf-8-sig"))
            except Exception:
                disk_pose_obj = None
            expected_pose_obj = json.loads(expected_pose_bytes.decode("utf-8"))

            if disk_pose_sha == expected_pose_sha and entry_ok:
                pose_state = "ok"
                pose_exact_match = True
            elif disk_pose_obj == expected_pose_obj and entry_ok:
                pose_state = "ok"
                pose_exact_match = True
            elif not entry_ok:
                pose_state = "corrupt"
                pose_detail = (
                    f"config.toml 未登记 {pm['file']}"
                    if not matching_pose_entries
                    else f"config.toml 登记哈希与磁盘 {pm['file']} 不符"
                )
            elif disk_pose_obj and disk_pose_obj.get("skinIds") != slot_skin_ids(slot):
                pose_state = "mismatch"
                pose_detail = f"姿态文件绑定的英雄编号与当前槽位 {model} 不一致"
            else:
                pose_state = "outdated"
                pose_detail = f"姿态配置 {pm['file']} 与当前离线包存在版本差异，可随更新同步"

        all_skin_exact = (
            not hq_missing
            and not hq_mismatch
            and not lod_missing
            and not lod_mismatch
            and not lod_same_as_hq
            and not mat_problems
            and not row_meta_issues
            and face_state == "ok"
        )
        is_legacy = o_rec is None and our_row is not None and not all_skin_exact
        is_managed = o_rec is not None or (all_skin_exact and pose_exact_match)
        st["managed"] = is_managed
        st["isLegacy"] = is_legacy

        if o_rec is not None:
            inst_ver = str(o_rec.get("version") or (receipt or {}).get("version") or "")
            inst_ver_tuple = parse_semver(inst_ver)
            st["installedVersion"] = inst_ver or "未知"
        elif all_skin_exact and pose_exact_match:
            inst_ver = manifest["version"]
            inst_ver_tuple = pack_ver_tuple
            st["installedVersion"] = inst_ver
        else:
            inst_ver = "旧版"
            inst_ver_tuple = None
            st["installedVersion"] = "旧版"

        is_upgrade = False
        is_downgrade = False
        if inst_ver_tuple is not None and pack_ver_tuple is not None:
            # A compatibility release can keep every asset byte-identical.
            # The receipt still advances; needsSkinStage controls actual reimport.
            if inst_ver_tuple < pack_ver_tuple:
                is_upgrade = True
            elif inst_ver_tuple > pack_ver_tuple:
                is_downgrade = True
        st["isUpgrade"] = is_upgrade
        st["isDowngrade"] = is_downgrade

        st["needsSkinStage"] = not all_skin_exact
        st["needsPoseWrite"] = pose_state != "ok"

        use_note = "（当前衣柜已穿戴）" if st["inUse"] else ""
        am_feat = str(om.get("amFeature") or ("红宝石光晕开关" if om.get("hasGlowSwitch") else "")).strip()
        glow_note = f" · {am_feat}" if am_feat else ""
        lod_mib_txt = f"{sm.get('lodSizeMiB', 0):.1f} MiB"
        expr_n = int(sm.get("expressionCount", 16))

        # Compose skin+LOD+face row
        if all_skin_exact:
            st["skinRowState"] = "正常"
            st["skinRowDetail"] = (
                f"「{sm['name']}」第 {slot + 1} 格（{model}）：{len(sm['parts'])} 近景 + {len(sm['parts'])} 独立远景（{lod_mib_txt}）+ {expr_n} 组表情{glow_note}校验通过{use_note}"
            )
        elif is_upgrade and all(
            missing not in (o_rec or {}).get("skinFiles", {}) and missing not in row_files_map
            for missing in hq_missing + lod_missing
        ):
            st["skinRowState"] = "待更新"
            reasons = []
            if hq_missing or lod_missing:
                reasons.append("增加魔女头纱开关" if oid == "gothic_witch" else "增加套装部件")
            if name_is_legacy:
                reasons.append(f"旧名「{our_row.get('name')}」统一为「{sm['name']}」")
            if hq_mismatch:
                reasons.append(f"近景件升级（{len(hq_mismatch)} 个）")
            if lod_same_as_hq:
                reasons.append("替换独立压缩远景")
            elif lod_mismatch:
                reasons.append("更新远景件")
            if face_state == "missing":
                reasons.append(f"补齐 {expr_n} 组动态表情")
            elif face_state == "mismatch":
                reasons.append("更新面部形变")
            if mat_problems:
                reasons.append("更新材质/开关")
            st["skinRowDetail"] = f"第 {slot + 1} 格（{model}）：" + ("；".join(reasons) or "将沿用原槽位原地升级") + use_note
        elif is_downgrade:
            st["skinRowState"] = "不兼容"
            st["skinRowDetail"] = f"已装版本 v{inst_ver} 高于所选包 v{manifest['version']}，不支持降级{use_note}"
        else:
            st["skinCorrupt"] = True
            bits = []
            if hq_missing:
                bits.append(f"缺少近景 {', '.join(hq_missing[:2])}")
            if hq_mismatch:
                bits.append(f"近景校验不符 {', '.join(hq_mismatch[:2])}")
            if lod_missing:
                bits.append(f"缺少远景 {', '.join(lod_missing[:2])}")
            if lod_mismatch or lod_same_as_hq:
                bits.append("远景件校验不符")
            if face_state == "missing":
                bits.append(f"缺少 faces/{model}.bin")
            elif face_state == "mismatch":
                bits.append(f"faces/{model}.bin 校验不符")
            bits.extend(mat_problems[:2])
            bits.extend(row_meta_issues[:2])
            only_missing = bool(hq_missing or lod_missing or face_state == "missing") and not (
                hq_mismatch or lod_mismatch or face_state == "mismatch" or mat_problems
            )
            st["skinRowState"] = "缺失" if only_missing else "损坏"
            st["skinRowDetail"] = f"第 {slot + 1} 格（{model}）：" + "；".join(bits) + use_note

        # Compose pose row
        if pose_state == "ok":
            st["poseRowState"] = "正常"
            st["poseRowDetail"] = pose_detail
        elif is_upgrade and pose_state in ("outdated", "mismatch"):
            st["poseRowState"] = "待更新"
            st["poseRowDetail"] = pose_detail
        elif is_downgrade:
            st["poseRowState"] = "差异"
            st["poseRowDetail"] = "与较低版本离线包不一致"
        else:
            st["poseCorrupt"] = True
            st["poseRowState"] = "缺失" if pose_state == "missing" else "损坏"
            st["poseRowDetail"] = pose_detail

        if is_downgrade:
            st["summaryState"] = "不兼容"
        elif st["skinCorrupt"] or st["poseCorrupt"]:
            st["summaryState"] = "需修复"
        elif is_upgrade:
            st["summaryState"] = "待更新"
        else:
            st["summaryState"] = "正常"

        outfits_state.append(st)

    ctx["outfitsState"] = outfits_state

    # Check other custom skins' wiped poses
    unregistered_peers = find_unregistered_custom_poses(
        pose_dir, pose_cfg, rows, own_active_slots, own_pose_files, registered
    )
    ctx["unregisteredPeers"] = unregistered_peers

    # Emit per-outfit table rows
    for st in outfits_state:
        lbl = st["label"]
        ctx["items"].append({"name": f"{lbl} · 外观与表情", "state": st["skinRowState"], "detail": st["skinRowDetail"]})
        if st["poseRowDetail"]:
            ctx["items"].append({"name": f"{lbl} · 姿态与物理", "state": st["poseRowState"], "detail": st["poseRowDetail"]})

    explain_wardrobe(ctx, menu_dir, outfits_state)

    # Emit peer poses row
    if unregistered_peers:
        pnames = "、".join(p["skinName"] for p in unregistered_peers[:4]) + (
            f" 等 {len(unregistered_peers)} 套" if len(unregistered_peers) > 4 else ""
        )
        ctx["items"].append(
            {
                "name": "其他自制姿态",
                "state": "缺失",
                "detail": f"检测到另外 {len(unregistered_peers)} 套已装自制皮肤丢失 config.toml 登记（{pnames}），点击「修复」可安全补登并保留备份",
            }
        )
    else:
        ctx["items"].append(
            {
                "name": "其他自制姿态",
                "state": "正常",
                "detail": "未发现其他已装自制皮肤丢失姿态登记",
            }
        )

    any_downgrade = any(st["isDowngrade"] for st in outfits_state)
    _append_voice_row(ctx, voice_info, with_voice, voice_in_use=voice_in_use, is_downgrade=any_downgrade)
    ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})

    # Compute installedVersion across installed outfits
    installed_outfits = [st for st in outfits_state if st["installed"]]
    managed_outfits = [st for st in outfits_state if st["managed"]]
    if not installed_outfits:
        ctx["installedVersion"] = "未安装"
    elif receipt is not None and receipt.get("version"):
        ctx["installedVersion"] = str(receipt["version"])
    elif any(st["isLegacy"] for st in installed_outfits):
        ctx["installedVersion"] = "旧版"
    else:
        ctx["installedVersion"] = manifest["version"]

    ctx["needsVoiceWrite"] = with_voice and voice_info["state"] != "ok"
    voice_corrupt = with_voice and voice_info["state"] == "corrupt"
    voice_needs_install = with_voice and voice_info["state"] in ("absent", "legacy", "outdated")
    prev_rel = str((receipt or {}).get("releaseId", ""))
    hajimi_updated = bool(prev_rel and release_id and prev_rel != release_id)

    # Keep an optional voice collision separate. The user can still install only clothes.
    ctx["clothesConflict"] = ctx["hasConflict"]
    if with_voice and voice_info["state"] == "conflict":
        ctx["hasConflict"] = True
    if ctx["hasConflict"]:
        first_c = next((st["conflictMsg"] for st in outfits_state if st["hasConflict"]), "")
        if not first_c and voice_info["state"] == "conflict":
            first_c = voice_info["detail"]
        ctx["status"] = "存在冲突"
        ctx["message"] = first_c or "检测到同名或编号冲突，未执行任何修改。请查看检测结果排查。"
        ctx["ok"] = True
        return ctx

    problem = migration_problem(receipt, manifest["version"], pack_sha)
    # A partial installation can retain an older outfit. Check even when its files match
    # the selected pack. Ignore separate outfits that this pack does not manage.
    receipt_version = (receipt or {}).get("version")
    if any(
        st["isLegacy"] or (
            st["receipt"] is not None and st["installedVersion"] != receipt_version
            and st["installedVersion"] not in PUBLISHED_PACKS
        )
        for st in installed_outfits
    ):
        problem = "无法确认已装衣装的正式发布版本，已保留原槽位和现有文件。"
    if problem:
        ctx.update(status="不兼容", message=problem, canInstall=False, canRepair=False,
                   canUninstall=False, fatalBlock=True)
        ctx["items"].append({"name": "安装包与收据", "state": "不兼容", "detail": problem})
        return ctx

    # Uninstall availability: at least one selected outfit is installed & managed, OR (no managed outfits & voice is managed)
    selected_managed = [st for st in outfits_state if st["selected"] and st["managed"]]
    ctx["canUninstall"] = bool(selected_managed) or (not managed_outfits and bool(voice_info["managed"]))

    # Determine install / repair eligibility
    selected_states = [st for st in outfits_state if st["selected"]]
    selected_needs_install = [
        st for st in selected_states if (not st["installed"] and not st["noSlot"]) or st["isUpgrade"]
    ]
    selected_no_slot = [st for st in selected_states if st["noSlot"]]
    selected_install_needs_stage = any(st["needsSkinStage"] for st in selected_needs_install)

    installed_corrupt = [st for st in installed_outfits if st["skinCorrupt"] or st["poseCorrupt"]]
    repair_needs_stage = any(st["needsSkinStage"] for st in installed_corrupt)
    any_repair_needed = bool(installed_corrupt) or bool(unregistered_peers) or voice_corrupt

    if any_downgrade:
        ctx["canInstall"] = False
        ctx["canRepair"] = False
        ctx["status"] = "不兼容"
        ctx["message"] = (
            f"当前已安装 v{ctx['installedVersion']}，高于所选离线包 v{manifest['version']}，不支持直接降级。"
            "如需回退请点击「撤销上次变更」或先卸载。"
        )
    elif selected_no_slot:
        ctx["canInstall"] = False
        ctx["canRepair"] = False
        ctx["status"] = "槽位已满"
        need_n = sum(1 for st in selected_states if not st["installed"])
        rem_n = 30 - len(reserved_slots)
        ctx["message"] = f"可用自制槽位不足（所选新套装需要 {need_n} 格，当前仅剩 {max(0, rem_n)} 格），请先腾出空位或取消勾选部分套装。"
    elif any_repair_needed and not selected_needs_install:
        if repair_needs_stage and ctx["runtimeMode"] != "full":
            ctx["canRepair"] = False
            ctx["status"] = "版本不支持"
            ctx["message"] = f"外观部件受损且当前基米 {ctx['gameVersion']} 尚未收录导入模块，请等待新版管理器适配后再重建外观。"
        elif repair_needs_stage and game_dir is None:
            ctx["canRepair"] = False
            ctx["status"] = "缺少游戏本体"
            ctx["message"] = game_dir_err or "未定位到游戏本体目录，无法重建损坏的外观文件。"
        else:
            ctx["canRepair"] = True
            ctx["status"] = "需修复"
            only_pose_wipe = not any(st["skinCorrupt"] for st in installed_corrupt) and (
                any(st["poseCorrupt"] for st in installed_corrupt) or bool(unregistered_peers)
            )
            if only_pose_wipe:
                upd_prefix = (
                    f"检测到基米已从 {DISPLAY_VERSION_BY_RELEASE.get(prev_rel, prev_rel)} 更新至 {ctx['gameVersion']} 并重置了姿态登记表 config.toml，"
                    if hajimi_updated
                    else "检测到基米更新重置了姿态登记表 config.toml，"
                )
                extra_peers = (
                    f"（含另外 {len(unregistered_peers)} 套已装自制皮肤的姿态登记）"
                    if unregistered_peers
                    else ""
                )
                ctx["message"] = (
                    f"{upd_prefix}外观、表情与语音文件完好。点击「修复」即可恢复姿态登记{extra_peers}，无需重新导入外观。"
                )
            else:
                ctx["message"] = "检测到部分受管文件缺失或校验不符，点击「修复」即可按签名包校验并还原。"
    elif selected_needs_install or voice_needs_install:
        need_stage = selected_install_needs_stage or (any_repair_needed and repair_needs_stage)
        if need_stage and ctx["runtimeMode"] != "full":
            ctx["canInstall"] = False
            ctx["canRepair"] = False
            ctx["status"] = "版本不支持"
            ctx["message"] = f"当前基米 {ctx['gameVersion']} 处于兼容模式，无法重新导入模型。"
        elif need_stage and game_dir is None:
            ctx["canInstall"] = False
            ctx["canRepair"] = False
            ctx["status"] = "缺少游戏本体"
            ctx["message"] = game_dir_err or "未定位到游戏本体目录，无法执行外观导入。"
        else:
            ctx["canInstall"] = True
            ctx["canRepair"] = bool(any_repair_needed and (not repair_needs_stage or (ctx["runtimeMode"] == "full" and game_dir is not None)))
            if not installed_outfits:
                ctx["status"] = "未安装"
                plan = "、".join(
                    f"{st['label']}→第{st['assignedFreeSlot'] + 1}格"
                    for st in selected_needs_install
                    if st["assignedFreeSlot"] is not None
                )
                ctx["message"] = f"环境校验通过，可一键安装「{PRODUCT}」v{manifest['version']}（{plan}）。"
            else:
                ctx["status"] = "待更新"
                parts_msg = []
                for st in selected_needs_install:
                    if not st["installed"]:
                        parts_msg.append(f"新增「{st['label']}」到第 {st['assignedFreeSlot'] + 1} 格")
                    else:
                        parts_msg.append(f"原地升级「{st['label']}」（第 {st['slot'] + 1} 格）")
                if voice_needs_install:
                    parts_msg.append("同步日语语音与头像")
                ctx["message"] = "点击「更新 / 补装」将" + "，并".join(parts_msg) + "；保留其他已装皮肤与完整备份。"
    else:
        ctx["canInstall"] = False
        ctx["canRepair"] = False
        if not installed_outfits:
            ctx["status"] = "未安装"
            ctx["message"] = "请勾选要安装的内容。"
        else:
            ctx["status"] = "已安装"
            compat_tail = "（新版本兼容模式核验通过）" if ctx["runtimeMode"] != "full" else ""
            done_desc = "、".join(f"{st['label']}(第{st['slot'] + 1}格·{7900 + st['slot']})" for st in installed_outfits)
            ctx["message"] = (
                f"「{PRODUCT}」v{ctx['installedVersion']} 已完整安装：{done_desc}，全部受管文件校验通过{compat_tail}。"
            )

    if not any_downgrade and any(s["isUpgrade"] for s in installed_outfits):
        # Upgrading and recovering existing registrations are distinct operations.
        owned = {s["slot"]: (s["meta"]["pose"]["file"], s["receipt"]) for s in installed_outfits}
        candidates = find_unregistered_custom_poses(pose_dir, pose_cfg, rows, set(), set(), registered)
        plan_registration_repair(ctx, rows, candidates, owned)
    return ctx


def plan_registration_repair(ctx, rows, candidates, owned):
    """An update pack must never supply a different version's pose or receipt."""
    root = ctx["app"] / "Data"
    user = root / "Skins/_user"
    pose = root / "Runtime/Native/SponsorPose/pose-retarget"
    rows_by_slot = {row["slot"]: row for row in rows}
    checks = {}
    for path in (user / "user-skins.json", pose / "config.toml", ctx["stateDir"] / "receipt.json"):
        assert_no_reparse(path)
        checks[path] = sha256_file(path) if path.is_file() else None
    ready = []
    for entry in candidates:
        slot = entry["slot"]
        row = rows_by_slot[slot]
        extra = {}
        if slot in owned:
            filename, old = owned[slot]
            if (not old or old.get("slot") != slot or old.get("model") != 7900 + slot
                    or entry["file"] != filename or old.get("poseFile", {}).get(filename) != entry["sha256"]
                    or not old.get("skinPrint") or old["skinPrint"] != row.get("print")):
                continue
            recorded = old.get("skinFiles") or {}
            if not recorded or recorded != {r["name"]: r["sha256"] for r in row["files"]}:
                continue
            for name, expected in recorded.items():
                if not re.fullmatch(r"(hd|bd|am|lg)_m_" + str(7900 + slot) + r"(_l)?\.partsbnd\.dcx", name):
                    break
                part = user / "content/parts" / name
                assert_no_reparse(part)
                if not part.is_file() or sha256_file(part) != expected:
                    break
                extra[part] = expected
            if len(extra) != len(recorded):
                continue
        checks.update(extra)
        checks[pose / entry["file"]] = entry["sha256"]
        ready.append(entry)
    ctx["registrationOnly"] = True
    ctx["registrationChecks"] = checks
    ctx["registrationPlan"] = ready
    ctx["canRepair"] = bool(ready)
    if ready:
        if not ctx["canInstall"]:
            ctx["status"] = "需修复"
        ctx["message"] += f" “修复”仅补回 {len(ready)} 套现有姿态登记，保留已装模型、语音和版本。"
    elif not ctx["canInstall"]:
        ctx["message"] += " 没有能安全补登的现有姿态，请使用匹配的安装包。"


def repair_registrations(ctx):
    """Only config.toml may change. No reads of the selected pack's asset payloads."""
    app, state = ctx["app"], ctx["stateDir"]
    checks, entries = ctx["registrationChecks"], ctx["registrationPlan"]
    if not entries or not ctx.get("canRepair"):
        raise ManagerError("没有可安全补登的姿态。")
    if sha256_file(ctx["packPath"]) != ctx["packSha256"]:
        raise ManagerError("离线包在检测后发生变化，请重新检测。")
    for path, digest in checks.items():
        assert_no_reparse(path)
        if (sha256_file(path) if path.is_file() else None) != digest:
            raise ManagerError(f"{path.name} 在检测后发生变化，请重新检测。")
    rel = "Runtime/Native/SponsorPose/pose-retarget/config.toml"
    path = app / "Data" / rel
    raw = path.read_bytes()
    if sha256_bytes(raw) != checks[path]:
        raise ManagerError("姿态登记表已变化，请重新检测。")
    original = tomllib.loads(raw.decode("utf-8-sig")).get("profiles", [])
    for entry in entries:
        raw = update_config_toml_bytes(raw, entry["file"], entry["sha256"])
    final = tomllib.loads(raw.decode("utf-8-sig"))["profiles"]
    if len(final) != len(original) + len(entries) or any(item not in final for item in original):
        raise ManagerError("补登计划与现有登记冲突，请重新检测。")
    if running_game_processes():
        raise ManagerError("请先完全退出游戏和启动器。")
    backup = apply_transaction(app, state, "repair", {rel: raw}, ctx["receipt"])
    msg = f"已补回 {len(entries)} 套现有姿态登记。模型、语音和安装版本保持原样。"
    return {
        "ok": True, "status": "完成", "message": msg, "app": str(app),
        "gameVersion": ctx["gameVersion"], "installedVersion": ctx["installedVersion"],
        "packageVersion": ctx["packageVersion"], "canInstall": ctx["canInstall"],
        "canRepair": False, "canUndo": True, "canUninstall": ctx["canUninstall"],
        "items": [], "logs": [msg, "、".join(e["file"] for e in entries), f"备份保存在 {backup}"],
    }


def _append_voice_row(
    ctx: dict[str, Any],
    voice_info: dict[str, Any],
    with_voice: bool,
    voice_in_use: bool = False,
    is_downgrade: bool = False,
) -> None:
    st = voice_info["state"]
    if st=="external":
        ctx["items"].append({"name":"语音","state":"保留","detail":voice_info["detail"]})
        return
    suffix = "（当前衣柜已选用）" if voice_in_use else ""
    if st == "ok":
        ctx["items"].append({"name": "日语语音与头像", "state": "正常", "detail": voice_info["detail"] + suffix})
    elif st == "legacy":
        if with_voice and not is_downgrade:
            ctx["items"].append({"name": "日语语音与头像", "state": "待更新", "detail": voice_info["detail"] + suffix})
        else:
            ctx["items"].append(
                {
                    "name": "日语语音与头像",
                    "state": "正常",
                    "detail": f"保留现有旧版语音（勾选「日语语音」可统一更名为 {PRODUCT} 并更换渲染头像）" + suffix,
                }
            )
    elif st == "outdated":
        if with_voice and not is_downgrade:
            ctx["items"].append({"name": "日语语音与头像", "state": "待更新", "detail": voice_info["detail"] + suffix})
        else:
            ctx["items"].append({"name": "日语语音与头像", "state": "正常", "detail": "保留现有语音" + suffix})
    elif st == "absent":
        n_clips = (ctx["manifest"] or {}).get("voice", {}).get("clipCount", 64)
        detail = (
            f"已勾选同时安装日语语音（{n_clips} 段，全套装共用）与渲染头像，安装后在衣柜语音列表手选「{PRODUCT}」"
            if with_voice
            else "未安装（当前未勾选语音安装，可随时勾选补装）"
        )
        ctx["items"].append({"name": "日语语音与头像", "state": "未安装", "detail": detail})
    elif st == "corrupt":
        ctx["items"].append(
            {
                "name": "日语语音与头像",
                "state": "损坏" if with_voice else "缺失",
                "detail": voice_info["detail"] + ("" if with_voice else "（未勾选语音，修复时将跳过）") + suffix,
            }
        )
    elif st == "unsupported":
        ctx["items"].append({"name": "日语语音与头像", "state": "不支持", "detail": voice_info["detail"]})
    else:
        ctx["items"].append({"name": "日语语音与头像", "state": "冲突", "detail": voice_info["detail"]})


def stage_skin_import(
    app: Path,
    import_dll_name: str,
    game_dir: Path,
    outfit_meta: dict[str, Any],
    target_slot: int,
    library,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Run native SkinService.UserImport in an isolated CC-stage-* temp dir and verify every hash."""
    import_dll = ROOT / import_dll_name
    assert_no_reparse(import_dll)
    assert_no_reparse(BRIDGE_EXE)

    skin_meta = outfit_meta["skin"]
    expected_slot = skin_meta["slots"][str(target_slot)]
    expected_name = skin_meta["name"]
    model = 7900 + target_slot

    def seed_fixture(s: int) -> dict[str, Any]:
        h = sha256_bytes(str(s).encode("ascii"))
        return {
            "slot": s,
            "model": 7900 + s,
            "name": f"Fixture{s:02d}",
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

    with tempfile.TemporaryDirectory(prefix="CC-stage-") as td:
        stage_root = Path(td)
        stage_data = stage_root / "Data"
        stage_data.mkdir(parents=True, exist_ok=True)
        (stage_data / ".cc-stage").write_text("stage\n", encoding="ascii")

        for rel in (
            Path("Runtime/Native/WardrobePanel/UserSkins.v2"),
            Path("Runtime/release-version.json"),
        ):
            dst = stage_data / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(app / "Data" / rel, dst)

        if target_slot > 0:
            us_path = stage_data / "Skins" / "_user" / "user-skins.json"
            us_path.parent.mkdir(parents=True, exist_ok=True)
            seed_rows = [seed_fixture(s) for s in range(target_slot)]
            us_path.write_bytes(encode_user_skins(seed_rows))

        tmp_zip = stage_root / "skin.zip"
        tmp_zip.write_bytes(library.skin(outfit_meta))

        cmd = [
            str(BRIDGE_EXE),
            str(app),
            str(import_dll),
            str(stage_data),
            str(tmp_zip),
            str(game_dir),
            str(target_slot),
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8-sig",
            errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            raise ManagerError(f"「{expected_name}」原生外观导入校验失败：{err_msg}")

        staged_us_path = stage_data / "Skins" / "_user" / "user-skins.json"
        _, staged_rows = read_user_skins(staged_us_path)
        matches = [r for r in staged_rows if r["slot"] == target_slot]
        if len(matches) != 1:
            raise ManagerError(f"「{expected_name}」隔离导入结果缺少目标槽位记录。")
        row = matches[0]
        if (
            row["model"] != model
            or row["name"] != expected_name
            or row.get("print") != skin_meta["print"]
            or bool(row.get("glow", False)) != bool(skin_meta.get("glow", False))
            or (row.get("partInfo") or {}) != (skin_meta.get("partInfo") or {})
        ):
            raise ManagerError(f"「{expected_name}」隔离导入生成的清单元数据与签名包不符。")

        outputs: dict[str, bytes] = {}
        own = stage_data / "Skins" / "_user"
        for fname, fmeta in expected_slot["files"].items():
            fp = own / "content" / "parts" / fname
            if not fp.is_file():
                raise ManagerError(f"隔离导入缺少部件：{fname}")
            raw = fp.read_bytes()
            if len(raw) != fmeta["length"] or sha256_bytes(raw) != fmeta["sha256"]:
                raise ManagerError(f"隔离导入部件哈希与签名表不符：{fname}")
            outputs[f"Skins/_user/content/parts/{fname}"] = raw

        face_fp = own / "faces" / f"{model}.bin"
        if not face_fp.is_file():
            raise ManagerError(f"隔离导入缺少表情文件 faces/{model}.bin。")
        face_raw = face_fp.read_bytes()
        if sha256_bytes(face_raw) != expected_slot["faceSha256"]:
            raise ManagerError("隔离导入表情文件哈希与签名表不符。")
        if list(struct.unpack_from("<10I", face_raw, 144)) != slot_skin_ids(target_slot):
            raise ManagerError("隔离导入表情英雄编号不符。")
        outputs[f"Skins/_user/faces/{model}.bin"] = face_raw

        for m in skin_meta.get("materials", []):
            mfp = own / "materials" / f"{m['key']}.matbin"
            if not mfp.is_file():
                raise ManagerError(f"隔离导入缺少材质文件：{m['key']}.matbin")
            mraw = mfp.read_bytes()
            if sha256_bytes(mraw) != m["sha256"]:
                raise ManagerError(f"隔离导入材质哈希与签名表不符：{m['key']}.matbin")
            outputs[f"Skins/_user/materials/{m['key']}.matbin"] = mraw

        return outputs, row


def atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def apply_transaction(
    app: Path,
    state_dir: Path,
    action: str,
    data_ops: dict[str, bytes | None],
    new_receipt: dict[str, Any] | None,
) -> Path:
    """Back up all affected files, apply atomically, verify post-hashes, and commit (or rollback on error)."""
    data_dir = app / "Data"
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bid = f"{ts}-{action}-{uuid.uuid4().hex[:6]}"
    bdir = state_dir / "backups" / bid
    bfiles = bdir / "files"
    bfiles.mkdir(parents=True, exist_ok=True)

    effective: list[tuple[str, str, Path, bytes | None]] = []
    for rel, new_bytes in sorted(data_ops.items()):
        target = data_dir / rel
        assert_no_reparse(target)
        if new_bytes is None:
            if target.exists():
                effective.append(("data", rel, target, None))
        else:
            if target.is_file() and sha256_file(target) == sha256_bytes(new_bytes):
                continue
            effective.append(("data", rel, target, new_bytes))

    receipt_path = state_dir / "receipt.json"
    receipt_bytes = (
        (json.dumps(new_receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if new_receipt is not None
        else None
    )
    if (action == "repair" and set(data_ops) == {"Runtime/Native/SponsorPose/pose-retarget/config.toml"}
            and new_receipt == read_receipt(state_dir)):
        # A registration-only transaction must preserve even legacy receipt formatting.
        receipt_bytes = receipt_path.read_bytes() if receipt_path.is_file() else None
    if receipt_bytes is None:
        if receipt_path.exists():
            effective.append(("state", "receipt.json", receipt_path, None))
    else:
        if not receipt_path.is_file() or sha256_file(receipt_path) != sha256_bytes(receipt_bytes):
            effective.append(("state", "receipt.json", receipt_path, receipt_bytes))

    entries: list[dict[str, Any]] = []
    for idx, (scope, rel, target, new_bytes) in enumerate(effective):
        existed = target.is_file()
        pre_sha = None
        backup_rel = None
        if existed:
            raw_old = target.read_bytes()
            pre_sha = sha256_bytes(raw_old)
            backup_rel = f"files/{idx:03d}.bak"
            (bdir / backup_rel).write_bytes(raw_old)
        entries.append(
            {
                "scope": scope,
                "rel": rel,
                "existed": existed,
                "pre_sha256": pre_sha,
                "backup_file": backup_rel,
                "post_sha256": sha256_bytes(new_bytes) if new_bytes is not None else None,
            }
        )

    meta: dict[str, Any] = {
        "schema": "CCSkin.Backup.v1",
        "id": bid,
        "action": action,
        "app": str(app),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "in_progress",
        "entries": entries,
    }
    meta_path = bdir / "meta.json"
    atomic_write_bytes(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    applied: list[tuple[dict[str, Any], Path]] = []
    try:
        for entry, (_scope, _rel, target, new_bytes) in zip(entries, effective):
            if new_bytes is None:
                if target.exists():
                    target.unlink()
            else:
                atomic_write_bytes(target, new_bytes)
            applied.append((entry, target))

        for entry, (_scope, _rel, target, _new_bytes) in zip(entries, effective):
            want = entry["post_sha256"]
            if want is None:
                if target.exists():
                    raise ManagerError(f"写后复核失败，文件未删除：{entry['rel']}")
            else:
                if not target.is_file() or sha256_file(target) != want:
                    raise ManagerError(f"写后复核失败，哈希不一致：{entry['rel']}")

        touched_rels = {e["rel"] for e in entries if e["scope"] == "data"}
        if "Skins/_user/user-skins.json" in touched_rels:
            read_user_skins(data_dir / "Skins/_user/user-skins.json")
        if "Runtime/Native/SponsorPose/pose-retarget/config.toml" in touched_rels:
            parse_pose_config(data_dir / "Runtime/Native/SponsorPose/pose-retarget/config.toml")

        meta["status"] = "committed"
        atomic_write_bytes(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        atomic_write_bytes(state_dir / "latest-backup.txt", (bid + "\n").encode("utf-8"))
        return bdir
    except Exception:
        for entry, target in reversed(applied):
            try:
                if entry["existed"] and entry["backup_file"]:
                    bak_bytes = (bdir / entry["backup_file"]).read_bytes()
                    atomic_write_bytes(target, bak_bytes)
                elif not entry["existed"]:
                    if target.is_file() and (
                        entry["post_sha256"] is None or sha256_file(target) == entry["post_sha256"]
                    ):
                        target.unlink()
            except OSError:
                pass
        meta["status"] = "rolled_back"
        try:
            atomic_write_bytes(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        except OSError:
            pass
        raise


def _slot_summary_text(outfits_state: list[dict[str, Any]]) -> str:
    installed = [st for st in outfits_state if st["installed"] and st["slot"] is not None]
    if len(installed) == 1:
        s = installed[0]["slot"]
        return f"第 {s + 1} 格 · {7900 + s}"
    if len(installed) == 2:
        return " · ".join(f"{st['label']} #{st['slot'] + 1}({7900 + st['slot']})" for st in installed)
    if len(installed) > 2:
        slots_s = "/".join(f"#{st['slot'] + 1}" for st in installed)
        return f"已装 {len(installed)}/{len(outfits_state)} 套（{slots_s}）"
    planned = [st for st in outfits_state if st["selected"] and st["assignedFreeSlot"] is not None]
    if len(planned) == 1:
        s = planned[0]["assignedFreeSlot"]
        return f"可用第 {s + 1} 格 · {7900 + s}"
    if 1 < len(planned) <= 3:
        slots_s = "/".join(str(st["assignedFreeSlot"] + 1) for st in planned)
        return f"可用第 {slots_s} 格"
    if len(planned) > 3:
        return f"将装 {len(planned)} 套（第 {planned[0]['assignedFreeSlot'] + 1} 格起）"
    return ""


def _serialize_outfits_summary(outfits_state: list[dict[str, Any]]) -> list[dict[str, Any]]:
    res = []
    for st in outfits_state:
        slot = st["slot"]
        fs = st["assignedFreeSlot"]
        if slot is not None:
            stext = f"第 {slot + 1} 格 · {7900 + slot}"
        elif fs is not None:
            stext = f"可用第 {fs + 1} 格 · {7900 + fs}"
        else:
            stext = "无空位"
        res.append(
            {
                "id": st["id"],
                "label": st["label"],
                "displayName": st["displayName"],
                "selected": bool(st["selected"]),
                "installed": bool(st["installed"]),
                "managed": bool(st["managed"]),
                "slot": slot if slot is not None else -1,
                "slotText": stext,
                "state": st["summaryState"],
                "upgrade": bool(st["isUpgrade"]),
                "damaged": bool(st["skinCorrupt"] or st["poseCorrupt"]),
                "feature": st["meta"].get("amFeature", ""),
            }
        )
    return res


def do_install_or_repair(ctx: dict[str, Any], action: str) -> dict[str, Any]:
    if ctx["running"]:
        raise ManagerError(
            f"检测到游戏或基米启动器正在运行（{', '.join(ctx['running'])}），请先完全退出（含托盘）后再执行。"
        )
    if action == "install" and not ctx["canInstall"]:
        raise ManagerError(ctx["message"] or "当前状态不可执行安装或更新。")
    if action == "repair" and not ctx["canRepair"]:
        raise ManagerError(ctx["message"] or "当前状态无需修复或不可执行修复。")
    if action == "repair" and ctx.get("registrationOnly"):
        return repair_registrations(ctx)

    app: Path = ctx["app"]
    data_dir = app / "Data"
    state_dir: Path = ctx["stateDir"]
    pack_path: Path = ctx["packPath"]
    manifest: dict[str, Any] = ctx["manifest"]
    with_voice: bool = ctx["withVoice"]
    voice_meta = manifest["voice"]

    data_ops: dict[str, bytes | None] = {}
    logs: list[str] = []

    rows_by_slot: dict[int, dict[str, Any]] = {r["slot"]: r for r in ctx["userSkinsRows"]}
    user_skins_changed = False

    cfg_rel = "Runtime/Native/SponsorPose/pose-retarget/config.toml"
    cur_cfg_bytes = (data_dir / cfg_rel).read_bytes()
    cfg_changed = False

    # Preserve existing receipt entries for outfits untouched in this operation
    prev_receipt = ctx["receipt"] or {}
    new_receipt_outfits: dict[str, Any] = dict(prev_receipt.get("outfits", {}))
    processed_labels: list[str] = []

    library = None
    def participates(st):
        if action == "repair":
            return st["installed"] and (st["skinCorrupt"] or st["poseCorrupt"])
        return st["selected"]
    chosen = [s for s in ctx["outfitsState"] if participates(s)]
    def on_part(label, part, count):
        phase = 7 + int(80 * (index + (part/(count+1))) / len(chosen))
        progress(f"正在还原 {label}  ·  {part} / {count}" if part<count else f"正在导入 {label}", phase)

    with zipfile.ZipFile(pack_path, "r") as zf:
        for index, st in enumerate(chosen):
            oid = st["id"]
            om = st["meta"]
            sm = om["skin"]
            pm = om["pose"]

            target_slot = st["slot"] if st["slot"] is not None else st["assignedFreeSlot"]
            if target_slot is None:
                raise ManagerError(f"套装「{st['label']}」没有可用自制槽位（30 格已满）。")
            model = 7900 + target_slot

            if st["needsSkinStage"]:
                if ctx["runtimeMode"] != "full":
                    raise ManagerError(f"当前基米 {ctx['gameVersion']} 尚未收录导入模块，无法导入「{st['label']}」。")
                if ctx["gameDir"] is None:
                    raise ManagerError("缺少有效的游戏本体目录（nightreign.exe / oo2core_9_win64.dll），无法执行导入。")
                logs.append(f"正在隔离导入「{st['label']}」（{sm['name']}）到第 {target_slot + 1} 格（{model}）…")
                if library is None:
                    library = stream_module().Library(zf, manifest, ctx["gameDir"], ROOT/"runtime", on_part)
                staged_files, new_row = stage_skin_import(
                    library=library,
                    app=app,
                    import_dll_name=ctx["importDllName"],
                    game_dir=ctx["gameDir"],
                    outfit_meta=om,
                    target_slot=target_slot,
                )
                other_rows = [r for s, r in rows_by_slot.items() if s != target_slot]
                for m in sm.get("materials", []):
                    rel = f"Skins/_user/materials/{m['key']}.matbin"
                    mp = data_dir / rel
                    if mp.is_file() and sha256_file(mp) != m["sha256"]:
                        used_by_other = any(
                            om2.get("key") == m["key"] for r in other_rows for om2 in r.get("materials", [])
                        )
                        if used_by_other:
                            raise ManagerError(f"材质 {m['key']}.matbin 已被其他皮肤以不同内容占用，停止写入。")

                # Five outfits have their legs on BD. Retire only the two
                # verified leg pieces belonging to the previously managed outfit.
                prev = rows_by_slot.get(target_slot)
                proof = st.get("receipt") or {}
                if prev and "lg" in prev.get("parts",[]) and "lg" not in new_row["parts"]:
                    if prev.get("model") != model or prev.get("source") != sm["sourceModel"]:
                        raise ManagerError("旧腿部文件归属不明，已停止更新。")
                    known = {v["name"]: v["sha256"] for v in prev["files"]}
                    for suffix in ("","_l"):
                        leaf = f"lg_m_{model}{suffix}.partsbnd.dcx"
                        rel = "Skins/_user/content/parts/" + leaf
                        fp = data_dir / rel
                        if not fp.exists():
                            continue
                        assert_no_reparse(fp)
                        if (not fp.is_file() or sha256_file(fp) != known.get(leaf)
                                or any(x.get("name")==leaf for r in other_rows for x in r.get("files",[]))
                                or (proof and proof.get("skinFiles",{}).get(leaf) != known.get(leaf))):
                            raise ManagerError(f"旧腿部文件已被修改或占用，已保留原文件并停止更新（{leaf}）。")
                        data_ops[rel] = None
                    logs.append(f"「{st['label']}」腿和鞋已合入主体，旧部件纳入撤销备份。")
                data_ops.update(staged_files)
                rows_by_slot[target_slot] = new_row
                user_skins_changed = True
                logs.append(f"「{st['label']}」第 {target_slot + 1} 格（{model}）{len(new_row['files'])} 个部件与表情文件全部通过签名校验。")
            else:
                logs.append(f"「{st['label']}」第 {target_slot + 1} 格（{model}）外观与表情文件均已完整，跳过重复写入。")

            pose_rel = f"Runtime/Native/SponsorPose/pose-retarget/{pm['file']}"
            pose_bytes = build_pose_bytes(zf.read(pm["templateFile"]), target_slot)
            pose_sha = sha256_bytes(pose_bytes)
            if st["needsPoseWrite"]:
                data_ops[pose_rel] = pose_bytes
                cur_cfg_bytes = update_config_toml_bytes(cur_cfg_bytes, pm["file"], pose_sha)
                cfg_changed = True
                logs.append(f"已准备「{st['label']}」姿态配置 {pm['file']}（绑定 {model} 全部 10 名英雄）。")
            else:
                pose_sha = sha256_file(data_dir / pose_rel)
                logs.append(f"「{st['label']}」姿态配置与 config.toml 已一致，保持原样。")

            expected_slot = sm["slots"][str(target_slot)]
            new_receipt_outfits[oid] = {
                "version": manifest["version"],
                "slot": target_slot,
                "model": model,
                "skinPrint": sm["print"],
                "skinFiles": {k: v["sha256"] for k, v in expected_slot["files"].items()},
                "faceFile": {f"{model}.bin": expected_slot["faceSha256"]},
                "materialFiles": {f"{m['key']}.matbin": m["sha256"] for m in sm.get("materials", [])},
                "poseFile": {pm["file"]: pose_sha},
            }
            processed_labels.append(f"{st['label']}(第{target_slot + 1}格·{model})")

    if user_skins_changed:
        data_ops["Skins/_user/user-skins.json"] = encode_user_skins(list(rows_by_slot.values()))

    # Recover any other custom skins' wiped poses
    peers = ctx.get("unregisteredPeers") or []
    if peers:
        for peer in peers:
            cur_cfg_bytes = update_config_toml_bytes(cur_cfg_bytes, peer["file"], peer["sha256"])
            cfg_changed = True
        logs.append(
            f"已同步补登另外 {len(peers)} 套已装自制皮肤的姿态配置："
            + "、".join(f"{p['skinName']}({p['file']})" for p in peers)
        )
    if cfg_changed:
        data_ops[cfg_rel] = cur_cfg_bytes

    # Shared voice + icon
    voice_installed_after = bool(ctx["voiceInfo"]["state"] == "ok")
    voice_files_receipt: dict[str, str] = {}
    if voice_installed_after:
        voice_files_receipt = {
            voice_meta["nrvoiceName"]: voice_meta["nrvoiceSha256"],
            voice_meta["iconName"]: voice_meta["iconSha256"],
        }
    elif prev_receipt.get("voiceInstalled") and not with_voice:
        voice_installed_after = True
        voice_files_receipt = dict(prev_receipt.get("voiceFiles", {}))

    if ctx["needsVoiceWrite"] and (action == "install" or ctx["voiceInfo"]["state"] == "corrupt"):
        if ctx["voiceInfo"]["state"] == "conflict":
            raise ManagerError("检测到语音或图标冲突：" + ctx["voiceInfo"]["detail"])
        if ctx["voiceInfo"]["state"] == "unsupported":
            raise ManagerError(ctx["voiceInfo"]["detail"])
        with zipfile.ZipFile(pack_path, "r") as z:
            v_bytes = z.read(voice_meta["nrvoiceFile"])
            i_bytes = z.read(voice_meta["iconFile"])
        voice_rel = f"Skins/_voices/{voice_meta['nrvoiceName']}"
        icon_rel = f"Runtime/Native/WardrobePanel/WardrobePanel/icons/{voice_meta['iconName']}"
        data_ops[voice_rel] = v_bytes
        data_ops[icon_rel] = i_bytes
        voice_installed_after = True
        voice_files_receipt = {
            voice_meta["nrvoiceName"]: sha256_bytes(v_bytes),
            voice_meta["iconName"]: sha256_bytes(i_bytes),
        }
        logs.append(f"已准备日语语音 {voice_meta['nrvoiceName']}（名称：{PRODUCT}，全套装共用）与渲染头像 {voice_meta['iconName']}。")

    # Keep overall receipt version consistent
    any_full_version = any(v.get("version") == manifest["version"] for v in new_receipt_outfits.values())
    receipt_version = manifest["version"] if (any_full_version or not new_receipt_outfits) else str(prev_receipt.get("version", manifest["version"]))

    receipt = {
        "schema": "CCSkin.Receipt.v2",
        "product": PRODUCT,
        "id": PACK_ID,
        "app": str(app),
        "releaseId": ctx["releaseId"],
        "launcherVersion": ctx["launcherVersion"],
        "version": receipt_version,
        "variant": manifest.get("variant", "multi-outfit"),
        "packSha256": ctx["packSha256"],
        "outfits": new_receipt_outfits,
        "voiceInstalled": voice_installed_after,
        "voiceFiles": voice_files_receipt,
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    library = None
    progress("正在备份并写入已校验的文件", 90)
    commit_guard(ctx)
    bdir = apply_transaction(app, state_dir, action, data_ops, receipt)
    progress("正在复核游戏内的文件与槽位", 96)
    logs.append(f"变更已提交并通过写后复核，备份保存于：{bdir}")

    post_ctx = analyze(
        app=app,
        pack_path=pack_path,
        with_voice=with_voice,
        state_dir=state_dir,
        selected_outfits_arg=ctx.get("selectedOutfitsArg", "all"),
        test_ignore_running=bool(ctx.get("testIgnoreRunning", False)),
        full=False,
    )

    summary_txt = "、".join(processed_labels) if processed_labels else PRODUCT
    msg = (
        f"已完成「{PRODUCT}」v{receipt_version} 的修复（{summary_txt}）。"
        if action == "repair"
        else f"已完成「{PRODUCT}」v{receipt_version} 的安装 / 更新（{summary_txt}）。"
    )
    if peers:
        msg += f"同时已恢复另外 {len(peers)} 套自制皮肤的姿态登记。"
    if ctx["needsVoiceWrite"] and voice_installed_after:
        msg += f"如需启用日语语音，请进游戏衣柜手选「{PRODUCT}」。"
    return action_report(post_ctx, "完成", msg, logs)


def do_uninstall(ctx: dict[str, Any]) -> dict[str, Any]:
    if ctx["running"]:
        raise ManagerError(
            f"检测到游戏或基米启动器正在运行（{', '.join(ctx['running'])}），请先完全退出（含托盘）后再卸载。"
        )
    if not ctx["canUninstall"]:
        raise ManagerError("当前没有可安全卸载的受管安装记录。")

    app: Path = ctx["app"]
    data_dir = app / "Data"
    state_dir: Path = ctx["stateDir"]
    manifest: dict[str, Any] = ctx["manifest"]
    voice_meta = manifest["voice"]

    to_remove = [st for st in ctx["outfitsState"] if st["selected"] and st["managed"]]
    remaining_managed = [st for st in ctx["outfitsState"] if st["managed"] and st not in to_remove]
    remove_voice = (not remaining_managed) and bool(ctx["voiceInfo"] and ctx["voiceInfo"]["managed"])

    menu_dir = data_dir / "Runtime" / "Native" / "WardrobePanel" / "WardrobePanel"
    rem_models = [7900 + st["slot"] for st in to_remove if st["slot"] is not None]
    used_models, voice_used = check_wardrobe_references(menu_dir, rem_models, int(voice_meta["id"]))
    guard_parts = []
    if used_models:
        guard_parts.append("外观槽位 " + "、".join(str(m) for m in sorted(used_models)))
    if remove_voice and voice_used:
        guard_parts.append(f"语音 {voice_meta['id']}")
    if guard_parts:
        raise ManagerError(
            f"衣柜搭配中仍引用着 {' 与 '.join(guard_parts)}。请先在游戏内换回原装和英雄原声、退出游戏后再卸载。"
        )

    data_ops: dict[str, bytes | None] = {}
    logs: list[str] = []

    remove_slots = {st["slot"] for st in to_remove if st["slot"] is not None}
    other_rows = [r for r in ctx["userSkinsRows"] if r["slot"] not in remove_slots]
    if len(other_rows) != len(ctx["userSkinsRows"]):
        data_ops["Skins/_user/user-skins.json"] = encode_user_skins(other_rows)

    cfg_rel = "Runtime/Native/SponsorPose/pose-retarget/config.toml"
    cur_cfg_bytes = (data_dir / cfg_rel).read_bytes()
    cfg_changed = False
    cfg_profiles_now = parse_pose_config(data_dir / cfg_rel).get("profiles", [])

    prev_receipt = ctx["receipt"] or {}
    kept_receipt_outfits = dict(prev_receipt.get("outfits", {}))
    removed_labels: list[str] = []

    for st in to_remove:
        oid = st["id"]
        om = st["meta"]
        sm = om["skin"]
        pm = om["pose"]
        slot = st["slot"]
        kept_receipt_outfits.pop(oid, None)
        removed_labels.append(st["label"])

        if slot is not None:
            model = 7900 + slot
            expected_slot = sm["slots"][str(slot)]
            for fname in expected_slot["files"]:
                rel = f"Skins/_user/content/parts/{fname}"
                if (data_dir / rel).exists():
                    data_ops[rel] = None
            face_rel = f"Skins/_user/faces/{model}.bin"
            if (data_dir / face_rel).exists():
                data_ops[face_rel] = None
            for m in sm.get("materials", []):
                still_used = any(om2.get("key") == m["key"] for r in other_rows for om2 in r.get("materials", []))
                mat_rel = f"Skins/_user/materials/{m['key']}.matbin"
                if not still_used and (data_dir / mat_rel).exists():
                    data_ops[mat_rel] = None
            logs.append(f"已规划移除「{st['label']}」第 {slot + 1} 格（{model}）部件、表情与未共享材质。")

        pose_rel = f"Runtime/Native/SponsorPose/pose-retarget/{pm['file']}"
        pose_path = data_dir / pose_rel
        cfg_has_ours = any(str(p.get("file", "")).casefold() == pm["file"].casefold() for p in cfg_profiles_now)
        if pose_path.is_file() and is_legacy_pose_ours(pose_path, pm["targetBoneNamesSha256"], pm["internalName"]):
            data_ops[pose_rel] = None
            if cfg_has_ours:
                cur_cfg_bytes = update_config_toml_bytes(cur_cfg_bytes, pm["file"], None)
                cfg_changed = True
            logs.append(f"已规划移除姿态配置 {pm['file']} 及对应 config.toml 登记。")
        elif not pose_path.exists() and cfg_has_ours and st["receipt"] is not None:
            cur_cfg_bytes = update_config_toml_bytes(cur_cfg_bytes, pm["file"], None)
            cfg_changed = True
            logs.append(f"已规划清理 config.toml 中残留的 {pm['file']} 登记。")

    if cfg_changed:
        data_ops[cfg_rel] = cur_cfg_bytes

    if remove_voice:
        v_rel = f"Skins/_voices/{voice_meta['nrvoiceName']}"
        i_rel = f"Runtime/Native/WardrobePanel/WardrobePanel/icons/{voice_meta['iconName']}"
        if (data_dir / v_rel).exists():
            data_ops[v_rel] = None
        if (data_dir / i_rel).exists():
            data_ops[i_rel] = None
        logs.append(f"已规划移除受管日语语音与头像图标（{voice_meta['id']}）。")

    if remaining_managed or (prev_receipt.get("voiceInstalled") and not remove_voice):
        new_receipt: dict[str, Any] | None = {
            "schema": "CCSkin.Receipt.v2",
            "product": PRODUCT,
            "id": PACK_ID,
            "app": str(app),
            "releaseId": ctx["releaseId"],
            "launcherVersion": ctx["launcherVersion"],
            "version": prev_receipt.get("version", manifest["version"]),
            "variant": prev_receipt.get("variant", manifest.get("variant", "multi-outfit")),
            "packSha256": prev_receipt.get("packSha256", ctx["packSha256"]),
            "outfits": kept_receipt_outfits,
            "voiceInstalled": bool(prev_receipt.get("voiceInstalled") or (ctx["voiceInfo"]["state"] == "ok")),
            "voiceFiles": dict(prev_receipt.get("voiceFiles", {})),
            "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    else:
        new_receipt = None

    commit_guard(ctx)
    bdir = apply_transaction(app, state_dir, "uninstall", data_ops, new_receipt)
    logs.append(f"卸载完成，完整备份已保存（可点击「撤销上次变更」恢复）：{bdir}")
    post_ctx = analyze(
        app=app,
        pack_path=ctx["packPath"],
        with_voice=ctx["withVoice"],
        state_dir=state_dir,
        selected_outfits_arg=ctx.get("selectedOutfitsArg", "all"),
        test_ignore_running=bool(ctx.get("testIgnoreRunning", False)),
        full=False,
    )
    rem_desc = "、".join(removed_labels) if removed_labels else "受管语音"
    kept_desc = (
        "，保留" + "、".join(st["label"] for st in remaining_managed)
        if remaining_managed
        else "，其他皮肤及配置保持原样"
    )
    return action_report(post_ctx, "已卸载", f"已卸载「{rem_desc}」{kept_desc}。", logs)


def do_undo(app: Path, state_dir: Path, test_ignore_running: bool = False) -> dict[str, Any]:
    data_dir = app / "Data"
    if not (test_ignore_running and (data_dir / ".cc-test-lab").is_file()):
        running = running_game_processes()
        if running:
            raise ManagerError(
                f"检测到游戏或基米启动器正在运行（{', '.join(running)}），请先完全退出（含托盘）后再撤销。"
            )

    can_undo, detail, bdir, meta = inspect_undo_state(app, state_dir)
    if not can_undo or bdir is None or meta is None:
        raise ManagerError(detail or "没有可安全撤销的备份记录。")

    entries = meta.get("entries", [])
    for entry in entries:
        if entry["existed"]:
            bf = bdir / entry["backup_file"]
            if not bf.is_file() or sha256_file(bf) != entry["pre_sha256"]:
                raise ManagerError(f"备份文件损坏，已停止撤销：{entry['rel']}")

    restored: list[tuple[dict[str, Any], Path]] = []
    for entry in entries:
        target = (state_dir / entry["rel"]) if entry.get("scope") == "state" else (data_dir / entry["rel"])
        assert_no_reparse(target)
        if entry["existed"]:
            atomic_write_bytes(target, (bdir / entry["backup_file"]).read_bytes())
        else:
            if target.exists():
                target.unlink()
        restored.append((entry, target))

    for entry, target in restored:
        if entry["existed"]:
            if not target.is_file() or sha256_file(target) != entry["pre_sha256"]:
                raise ManagerError(f"撤销复核失败：{entry['rel']}")
        else:
            if target.exists():
                raise ManagerError(f"撤销复核失败（文件未移除）：{entry['rel']}")

    meta["status"] = "undone"
    meta["undoneAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    atomic_write_bytes(bdir / "meta.json", (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    ptr = state_dir / "latest-backup.txt"
    if ptr.exists():
        ptr.unlink()

    act = ACTION_LABEL.get(meta.get("action", ""), meta.get("action", "操作"))
    return {
        "ok": True,
        "message": f"已撤销上次「{act}」（{meta.get('timestamp', '')}），所有受影响文件已按原字节恢复。",
        "app": str(app),
        "gameVersion": "",
        "installedVersion": "",
        "packageVersion": "",
        "status": "已撤销",
        "slot": "",
        "installedCount": 0,
        "voice": False,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": False,
        "outfits": [],
        "items": [],
        "logs": [f"已从备份 {bdir} 恢复 {len(entries)} 项文件状态。"],
    }


def action_report(ctx: dict[str, Any], status: str, message: str, logs: list[str]) -> dict[str, Any]:
    result = format_check_report(ctx)
    if not result["ok"] or ctx["fatalBlock"]:
        result["ok"] = False
        result["message"] = message + " 写后复查需要处理。" + result["message"]
    else:
        result.update(status=status, message=message)
    result["logs"] = logs + result["logs"]
    return result


def format_check_report(ctx: dict[str, Any]) -> dict[str, Any]:
    outfits_state = ctx.get("outfitsState") or []
    voice_ok = bool(ctx["voiceInfo"] and ctx["voiceInfo"]["state"] == "ok")
    installed_count = sum(1 for st in outfits_state if st["installed"])
    return {
        "ok": bool(ctx["ok"]),
        "message": ctx["message"],
        "app": str(ctx["app"]),
        "gameVersion": ctx["gameVersion"],
        "installedVersion": ctx["installedVersion"],
        "packageVersion": ctx["packageVersion"],
        "localTrial": bool(ctx.get("packageVersion")) and not published_pack(ctx["packageVersion"], ctx.get("packSha256")),
        "status": ctx["status"],
        "slot": _slot_summary_text(outfits_state),
        "availableSlots": ctx.get("availableSlots", []),
        "blocked": bool(ctx["running"] or ctx.get("clothesConflict",ctx["hasConflict"]) or ctx["fatalBlock"] or any(r.get("isDowngrade") for r in outfits_state)),
        "canStage": bool(ctx.get("gameDir") and ctx["runtimeMode"]=="full" and not ctx["fatalBlock"]),
        "voiceState": (ctx.get("voiceInfo") or {}).get("state","unknown"),
        "running": ctx["running"],
        "installedCount": installed_count,
        "voice": voice_ok,
        "canInstall": bool(ctx["canInstall"]),
        "canRepair": bool(ctx["canRepair"]),
        "registrationOnly": bool(ctx.get("registrationOnly") and ctx["canRepair"]),
        "canUninstall": bool(ctx["canUninstall"]),
        "canUndo": bool(ctx["canUndo"]),
        "outfits": _serialize_outfits_summary(outfits_state),
        "items": ctx["items"],
        "logs": ctx["logs"],
    }


def error_report(message: str, app_str: str = "", logs: list[str] | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "message": message,
        "app": app_str,
        "gameVersion": "",
        "installedVersion": "",
        "packageVersion": "",
        "status": "需要处理",
        "slot": "",
        "installedCount": 0,
        "voice": False,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": False,
        "outfits": [],
        "items": [{"name": "检测中断", "state": "错误", "detail": message}],
        "logs": logs or [],
    }


def main(argv: list[str] | None = None) -> int:
    global SHOW_PROGRESS
    ap = argparse.ArgumentParser(description=f"{PRODUCT} 安装管理器后端")
    ap.add_argument("action", choices=["scan", "check", "install", "repair", "uninstall", "undo"])
    ap.add_argument("--app", required=True)
    ap.add_argument("--voice", default="1", choices=["0", "1"])
    ap.add_argument("--outfits", default="all", help="all / none / comma-separated outfit IDs")
    ap.add_argument("--pack", default="")
    ap.add_argument("--state-dir", default="")
    ap.add_argument("--test-ignore-running", action="store_true")
    ap.add_argument("--progress",action="store_true")
    args = ap.parse_args(argv)
    SHOW_PROGRESS = args.progress
    progress("正在读取衣柜和验证签名" if args.action=="scan" else "正在校验离线包与游戏文件", 2)

    try:
        app = resolve_app_dir(args.app)
        if app is None:
            rep = error_report("未找到有效的基米安装目录（需包含 NightreignModLauncher.exe 与 release-version.json）。", args.app)
            print(json.dumps(rep, ensure_ascii=False))
            return 1

        state_dir = state_root_for(app, args.state_dir or None)
        if args.action == "undo":
            rep = do_undo(app, state_dir, test_ignore_running=args.test_ignore_running)
            print(json.dumps(rep, ensure_ascii=False))
            return 0 if rep["ok"] else 1

        pack_path = Path(args.pack) if args.pack else DEFAULT_PACK
        with_voice = args.voice == "1"
        ctx = analyze(
            app=app,
            pack_path=pack_path,
            with_voice=with_voice,
            state_dir=state_dir,
            selected_outfits_arg=args.outfits,
            test_ignore_running=args.test_ignore_running,
            full=args.action != "scan",
        )
        if args.action in ("scan","check"):
            rep = format_check_report(ctx)
        elif args.action in ("install", "repair"):
            rep = do_install_or_repair(ctx, args.action)
        elif args.action == "uninstall":
            rep = do_uninstall(ctx)
        else:
            raise ManagerError(f"未知操作：{args.action}")

        print(json.dumps(rep, ensure_ascii=False))
        return 0 if rep["ok"] else 1
    except (ManagerError,ValueError,zipfile.BadZipFile) as exc:
        rep = error_report(str(exc), args.app)
        print(json.dumps(rep, ensure_ascii=False))
        return 1
    except Exception as exc:
        rep = error_report(f"运行异常：{exc}", args.app, logs=[repr(exc)])
        print(json.dumps(rep, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
