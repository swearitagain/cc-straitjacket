"""Build and RSA-3072 sign offline .ccpack packages for CC皮肤.

Private key (.local/pack-signing.xml) never leaves the build machine.
Signatures are verified immediately with dist/CC皮肤/Bridge.exe.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
DIST = ROOT / "dist" / "CC皮肤"
LOCAL_KEY = ROOT / ".local" / "pack-signing.xml"
VERSIONS_FILE = ROOT / "src" / "versions.json"
TABLES_DIR = ROOT / "lab" / "tables"

PRODUCT = "CC皮肤"
PACK_ID = "cc-skin"
SCHEMA = "CCSkin.Pack.v1"
VOICE_ID = 27163
VOICE_LEGACY_LABELS = ["CC拘束服", "C.C.·日语"]
LEGACY_VOICE_SHA256S = [
    "5f37d67cb7085b1bb7c2195e3ce7b5633c59fd26c985d5450eaa67e3fcd18284",
    "e0b3069df75ba52e2be67b32814101ad37c457edccc0ba356656412f22ee4faa",
    "e26c24f5d9a85fa7fa8e0d3b7ab2b46d4757ebbf6f076a46db9abd0232d63e95",
]
LEGACY_ICON_SHA256 = "73d17780a9d705c72643939bf414ec2d4208c001427e7794646505d82f2664e8"

# DER DigestInfo prefix for SHA-256 (PKCS#1 v1.5)
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sign_rsa_sha256(data: bytes, xml_key_path: Path) -> bytes:
    """Sign raw bytes with RSA PKCS#1 v1.5 SHA-256 using .NET RSA XML private key."""
    tree = ET.fromstring(xml_key_path.read_text("utf-8-sig"))
    mod_b = base64.b64decode(tree.findtext("Modulus"))
    d_b = base64.b64decode(tree.findtext("D"))
    n = int.from_bytes(mod_b, "big")
    d = int.from_bytes(d_b, "big")
    k = len(mod_b)
    t = SHA256_DIGEST_INFO + hashlib.sha256(data).digest()
    ps_len = k - len(t) - 3
    if ps_len < 8:
        raise ValueError("RSA key too short")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    return sig_int.to_bytes(k, "big")


def parse_and_validate_nrvoice(raw: bytes) -> dict:
    if len(raw) < 256:
        raise ValueError("nrvoice file too short")
    magic, vid, kind, icon_id, count, total_size, gain, data_offset, label_len = struct.unpack_from("<8sIIIIIfII", raw)
    if magic != b"NRVOICE1":
        raise ValueError("invalid nrvoice magic")
    if vid != VOICE_ID or kind != 0 or icon_id != VOICE_ID:
        raise ValueError(f"unexpected nrvoice header ids: vid={vid}, kind={kind}, icon={icon_id}")
    if total_size != len(raw):
        raise ValueError(f"nrvoice size mismatch: header={total_size}, actual={len(raw)}")
    if label_len > 184:
        raise ValueError("nrvoice label length out of range")
    label = raw[40 : 40 + label_len].decode("utf-8")
    if label != PRODUCT:
        raise ValueError(f"nrvoice label must be {PRODUCT!r}, got {label!r}")
    if hashlib.sha256(raw[:224] + raw[256:]).digest() != raw[224:256]:
        raise ValueError("nrvoice header checksum failed")
    media_ids = []
    unique_clips = set()
    for i in range(count):
        mid, _flags, offset, size, _n, chk = struct.unpack_from("<6I", raw, 256 + 24 * i)
        if offset + size > len(raw):
            raise ValueError(f"nrvoice entry {i} out of bounds")
        chunk = raw[offset : offset + size]
        expected_chk = int.from_bytes(hashlib.sha256(chunk).digest()[:4], "little")
        if chk != expected_chk:
            raise ValueError(f"nrvoice entry {i} checksum mismatch")
        media_ids.append(mid)
        unique_clips.add((offset, size))
    return {
        "id": vid,
        "label": label,
        "legacyLabels": list(VOICE_LEGACY_LABELS),
        "legacyVoiceSha256": list(LEGACY_VOICE_SHA256S),
        "legacyIconSha256": [LEGACY_ICON_SHA256],
        "mappingCount": count,
        "clipCount": len(unique_clips),
        "mediaIds": sorted(set(media_ids)),
    }


def validate_png(raw: bytes, expected_size: tuple[int, int] | None = None) -> None:
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("invalid PNG header")
    w, h = struct.unpack_from(">II", raw, 16)
    if expected_size and (w, h) != expected_size:
        raise ValueError(f"PNG size {w}x{h} != expected {expected_size[0]}x{expected_size[1]}")


def load_slot_table(tables_dir: Path) -> tuple[dict, dict]:
    slots: dict[str, dict] = {}
    sample_row = None
    for s in range(30):
        p8 = tables_dir / f"8-{s}.json"
        p9 = tables_dir / f"9-{s}.json"
        if not p8.is_file() or not p9.is_file():
            raise FileNotFoundError(f"Missing verified slot table for slot {s}: {p8} / {p9}")
        d8 = json.loads(p8.read_bytes())
        d9 = json.loads(p9.read_bytes())
        if d8 != d9:
            raise ValueError(f"beta8 and beta9 slot {s} tables differ")
        row = d8["row"]
        if row["slot"] != s or row["model"] != 7900 + s or row["name"] != PRODUCT:
            raise ValueError(f"unexpected slot {s} metadata")
        if sample_row is None:
            sample_row = row
        else:
            for k in ("source", "hero", "print", "parts", "materials", "partInfo", "glow"):
                if row.get(k) != sample_row.get(k):
                    raise ValueError(f"inconsistent {k} on slot {s}")
        files_map = {}
        for f in row["files"]:
            files_map[f["name"]] = {"length": f["length"], "sha256": f["sha256"]}
        if len(files_map) != 8:
            raise ValueError(f"expected 8 part files on slot {s}, got {len(files_map)}")
        slots[str(s)] = {
            "model": 7900 + s,
            "faceSha256": d8["face"],
            "files": files_map,
        }
    return slots, sample_row


def build_pack(
    out_path: Path,
    version: str,
    variant: str,
    notes: str,
    skin_zip: Path,
    pose_json: Path,
    voice_file: Path,
    voice_icon: Path,
    portrait_file: Path,
    tables_dir: Path,
    versions_file: Path,
    key_file: Path,
    bridge_exe: Path,
) -> dict:
    if not SEMVER_RE.fullmatch(version):
        raise ValueError(f"version must be X.Y.Z, got {version!r}")
    if not key_file.is_file():
        raise FileNotFoundError(f"Missing private signing key: {key_file}")
    if not bridge_exe.is_file():
        raise FileNotFoundError(f"Missing Bridge.exe for signature self-check: {bridge_exe}")

    versions = json.loads(versions_file.read_bytes())
    slots, sample_row = load_slot_table(tables_dir)

    skin_bytes = skin_zip.read_bytes()
    with zipfile.ZipFile(skin_zip) as z:
        skin_meta = json.loads(z.read("skin.json").decode("utf-8-sig"))
        if skin_meta.get("name") != PRODUCT:
            raise ValueError(f"skin.json name must be {PRODUCT!r}, got {skin_meta.get('name')!r}")
        if "face.glb" not in z.namelist():
            raise ValueError("skin zip missing face.glb")

    pose_bytes = pose_json.read_bytes()
    pose_obj = json.loads(pose_bytes.decode("utf-8-sig"))
    if pose_obj.get("schema") != "EldenNR.PoseRetarget.Profile.v1":
        raise ValueError("invalid pose.json schema")
    if pose_obj.get("skinIds"):
        raise ValueError("pose template must have empty skinIds")

    voice_bytes = voice_file.read_bytes()
    voice_info = parse_and_validate_nrvoice(voice_bytes)

    icon_bytes = voice_icon.read_bytes()
    validate_png(icon_bytes, (256, 256))

    portrait_bytes = portrait_file.read_bytes()
    validate_png(portrait_bytes, (256, 256))

    payloads = {
        "payload/skin.zip": skin_bytes,
        "payload/pose.json": pose_bytes,
        f"payload/{voice_file.name}": voice_bytes,
        f"payload/{voice_icon.name}": icon_bytes,
        "payload/portrait.png": portrait_bytes,
    }
    files_index = {
        rel: {"size": len(raw), "sha256": sha256_bytes(raw)}
        for rel, raw in sorted(payloads.items())
    }

    launcher_map = {
        "1.3.3": {
            "importDll": "Import8.dll",
            "files": {
                k: versions["2.8.2-preview-8"][k]
                for k in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll", "coreclr.dll")
            },
        },
        "1.3.4": {
            "importDll": "Import9.dll",
            "files": {
                k: versions["2.8.2-preview-9"][k]
                for k in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll", "coreclr.dll")
            },
        },
    }
    runtime_map = {
        rel_id: {
            k: v
            for k, v in dlls.items()
            if k.startswith("Data/")
        }
        for rel_id, dlls in versions.items()
    }

    manifest = {
        "schema": SCHEMA,
        "product": PRODUCT,
        "id": PACK_ID,
        "version": version,
        "variant": variant,
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes": notes,
        "supportedVersions": versions,
        "supportedLaunchers": launcher_map,
        "supportedRuntimes": runtime_map,
        "skin": {
            "name": PRODUCT,
            "legacyNames": ["CC拘束服", "CC_Straitjacket"],
            "sourceModel": sample_row["source"],
            "hero": sample_row["hero"],
            "print": sample_row["print"],
            "parts": sample_row["parts"],
            "glow": sample_row["glow"],
            "partInfo": sample_row.get("partInfo", {}),
            "materials": sample_row.get("materials", []),
            "hasFace": True,
            "expressionCount": 16,
            "zipFile": "payload/skin.zip",
            "zipSha256": sha256_bytes(skin_bytes),
            "zipSize": len(skin_bytes),
            "slots": slots,
        },
        "pose": {
            "file": "CC_Straitjacket.json",
            "internalName": pose_obj["name"],
            "templateFile": "payload/pose.json",
            "templateSha256": sha256_bytes(pose_bytes),
            "targetBoneCount": len(pose_obj.get("target", [])),
            "targetBoneNamesSha256": sha256_bytes(
                "\n".join(b["name"] for b in pose_obj.get("target", [])).encode("utf-8")
            ),
        },
        "voice": {
            **voice_info,
            "nrvoiceName": voice_file.name,
            "nrvoiceFile": f"payload/{voice_file.name}",
            "nrvoiceSha256": sha256_bytes(voice_bytes),
            "nrvoiceSize": len(voice_bytes),
            "iconName": voice_icon.name,
            "iconFile": f"payload/{voice_icon.name}",
            "iconSha256": sha256_bytes(icon_bytes),
            "iconSize": len(icon_bytes),
        },
        "portrait": {
            "file": "payload/portrait.png",
            "sha256": sha256_bytes(portrait_bytes),
            "size": len(portrait_bytes),
        },
        "files": files_index,
    }

    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    sig_bytes = sign_rsa_sha256(manifest_bytes, key_file)

    # Immediately verify with Bridge.exe (the exact verifier shipped to users)
    with tempfile.TemporaryDirectory(prefix="cc-pack-verify-") as td:
        mp = Path(td) / "manifest.json"
        sp = Path(td) / "manifest.sig"
        mp.write_bytes(manifest_bytes)
        sp.write_bytes(sig_bytes)
        proc = subprocess.run(
            [str(bridge_exe), "verify", str(mp), str(sp)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Bridge.exe signature verification failed: rc={proc.returncode} {proc.stderr}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix(out_path.suffix + ".tmp")
    fixed_dt = (2026, 12, 26, 0, 0, 0)
    with zipfile.ZipFile(tmp_out, "w", compression=zipfile.ZIP_STORED) as z:
        zi = zipfile.ZipInfo("manifest.json", fixed_dt)
        z.writestr(zi, manifest_bytes, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
        zi_sig = zipfile.ZipInfo("manifest.sig", fixed_dt)
        z.writestr(zi_sig, sig_bytes, compress_type=zipfile.ZIP_STORED)
        for rel, raw in sorted(payloads.items()):
            # skin.zip and png are already compressed; store for instant read/hash.
            comp = zipfile.ZIP_DEFLATED if rel.endswith(".json") else zipfile.ZIP_STORED
            zi_p = zipfile.ZipInfo(rel, fixed_dt)
            z.writestr(zi_p, raw, compress_type=comp)
    tmp_out.replace(out_path)
    pack_sha = sha256_bytes(out_path.read_bytes())
    return {
        "out": str(out_path),
        "version": version,
        "size": out_path.stat().st_size,
        "sha256": pack_sha,
        "manifestSha256": sha256_bytes(manifest_bytes),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build signed .ccpack package")
    ap.add_argument("--version", default="1.0.0")
    ap.add_argument("--variant", default="glow-switch")
    ap.add_argument(
        "--notes",
        default="CC皮肤 增强版：统一名称与头像、16 组动态表情（含实机闭眼修正）、独立远景优化、红宝石光晕开关、64 段实机验证日语语音，适配基米 2.8.2 beta8 与 beta9 全部 30 槽。",
    )
    ap.add_argument("--out", type=Path, default=DIST / f"{PRODUCT}.ccpack")
    ap.add_argument("--skin-zip", type=Path, default=ASSETS / "glow-switch.zip")
    ap.add_argument("--pose-json", type=Path, default=ASSETS / "pose.json")
    ap.add_argument("--voice-file", type=Path, default=ASSETS / "27163-1.0.0-full.nrvoice")
    ap.add_argument("--voice-icon", type=Path, default=ASSETS / "27163.png")
    ap.add_argument("--portrait", type=Path, default=ASSETS / "portrait.png")
    ap.add_argument("--tables-dir", type=Path, default=TABLES_DIR)
    ap.add_argument("--versions-file", type=Path, default=VERSIONS_FILE)
    ap.add_argument("--key-file", type=Path, default=LOCAL_KEY)
    ap.add_argument("--bridge-exe", type=Path, default=DIST / "Bridge.exe")
    a = ap.parse_args(argv)
    info = build_pack(
        out_path=a.out,
        version=a.version,
        variant=a.variant,
        notes=a.notes,
        skin_zip=a.skin_zip,
        pose_json=a.pose_json,
        voice_file=a.voice_file,
        voice_icon=a.voice_icon,
        portrait_file=a.portrait,
        tables_dir=a.tables_dir,
        versions_file=a.versions_file,
        key_file=a.key_file,
        bridge_exe=a.bridge_exe,
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
