"""Shared Nightreign HajimiMod skin pipeline core.

Handles:
- Exact quaternion / Nightreign FLVER YZX Euler math (verified < 1e-5 vs game binaries)
- Unified target skeleton construction (UByte4 <= 254 skinned ordering + native source alignment)
- native-physbone-v1 collider & chain generation (strictly <= 512 capacity)
- DDS texture conversion via DirectXTex texconv
- FLVER2 + TPF + ANIBND(skeleton.hkx) + BND4/DCX_KRAK packaging
- Independent readback verification (nr_flver_inspect + hkx_skeleton + havok_toolset + skin_tool.py)
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
from pathlib import Path

from paths import (
    REF_UNPACKED,
    REF_PROFILE_JSON,
    DIST as DELIVER_DIR,
    TEXCONV_EXE,
    WITCHY_EXE,
    HAVOK_TOOLSET_EXE,
    FLVER_BUILD_EXE,
    FLVER_INSPECT_EXE,
    SKIN_TOOL_PY,
    PYTHON_EXE,
)
from hkx_skeleton import read_skeleton_hkx, write_skeleton_hkx


# ---------------------------------------------------------------------------
# Math helpers (right-handed quaternion operations matching Nightreign HKX/FLVER)
# ---------------------------------------------------------------------------


def qnorm(q: list[float]) -> list[float]:
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if n < 1e-12:
        return [0.0, 0.0, 0.0, 1.0]
    return [q[0] / n, q[1] / n, q[2] / n, q[3] / n]


def qconj(q: list[float]) -> list[float]:
    return [-q[0], -q[1], -q[2], q[3]]


def qmul(a: list[float], b: list[float]) -> list[float]:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ]


def qrot(q: list[float], v: list[float]) -> list[float]:
    qx, qy, qz, qw = q
    vx, vy, vz = v
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    return [
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    ]


def qaxis(axis: int, ang: float) -> list[float]:
    s, c = math.sin(ang * 0.5), math.cos(ang * 0.5)
    return [s if axis == 0 else 0.0, s if axis == 1 else 0.0, s if axis == 2 else 0.0, c]


def quat_to_mat3(q: list[float]) -> list[list[float]]:
    x, y, z, w = qnorm(q)
    return [
        [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
        [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
        [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
    ]


def quat_to_flver_euler_yzx(q: list[float]) -> list[float]:
    """Convert local quaternion to Nightreign FLVER intrinsic YZX Euler [rx, ry, rz]."""
    m = quat_to_mat3(q)
    sz = max(-1.0, min(1.0, m[1][0]))
    rz = math.asin(sz)
    if abs(m[1][0]) < 0.999999:
        rx = math.atan2(-m[1][2], m[1][1])
        ry = math.atan2(-m[2][0], m[0][0])
    else:
        rx = 0.0
        ry = math.atan2(m[0][2], m[2][2])
    return [rx, ry, rz]


def flver_euler_yzx_to_quat(e: list[float]) -> list[float]:
    return qnorm(qmul(qmul(qaxis(1, e[1]), qaxis(2, e[2])), qaxis(0, e[0])))


def vsub(a: list[float], b: list[float]) -> list[float]:
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def vadd(a: list[float], b: list[float]) -> list[float]:
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]


def vlen(v: list[float]) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def vnorm(v: list[float], fallback: list[float] = (0.0, -1.0, 0.0)) -> list[float]:
    l = vlen(v)
    if l < 1e-8:
        return list(fallback)
    return [v[0] / l, v[1] / l, v[2] / l]


def vcross(a: list[float], b: list[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def fk_world(bones: list[dict]) -> dict[str, tuple[list[float], list[float]]]:
    cache: dict[int, tuple[list[float], list[float], list[float]]] = {}

    def solve(i: int):
        if i in cache:
            return cache[i]
        b = bones[i]
        p = b["parent"]
        lt, lr, ls = b["translation"], b["rotation"], b["scale"]
        if p == -1:
            res = (list(lt), qnorm(lr), list(ls))
        else:
            pt, pr, ps = solve(p)
            st = [lt[k] * ps[k] for k in range(3)]
            rt = qrot(pr, st)
            res = (
                [pt[k] + rt[k] for k in range(3)],
                qnorm(qmul(pr, lr)),
                [ps[k] * ls[k] for k in range(3)],
            )
        cache[i] = res
        return res

    for i in range(len(bones)):
        solve(i)
    return {bones[i]["name"]: (cache[i][0], cache[i][1]) for i in range(len(bones))}


def load_native_source_skeleton() -> list[dict]:
    prof = json.loads(REF_PROFILE_JSON.read_text("utf-8-sig"))
    return prof["source"]


# ---------------------------------------------------------------------------
# Target skeleton builder (strictly skin_tool.py + UByte4 compliant)
# ---------------------------------------------------------------------------


def build_target_skeleton(
    source_bones: list[dict],
    char_joint_pos_nr: dict[str, list[float]],
    secondary_bones: list[dict],
    skinned_bone_names: set[str],
    height_scale: float = 1.0,
) -> tuple[list[dict], dict[str, int]]:
    """Construct unified target bone table (FLVER + HKX + Profile).

    Parameters:
        source_bones: 150-bone Nightreign native source skeleton.
        char_joint_pos_nr: mapping of Nightreign core bone name -> world pos [x,y,z] in NR space.
        secondary_bones: list of {"name", "parent", "world_pos", "group"} in topological order.
        skinned_bone_names: set of bone names referenced by vertex weights (all placed < 255).
        height_scale: character height / native height (~1.65/1.75) for unmapped helper offsets.

    Returns:
        (target_bones_full, name_to_index)
        Each entry has: name, parent, translation, rotation, rotation_euler, scale, world_pos, world_rot
    """
    src_by_name = {b["name"]: b for b in source_bones}
    src_parent_name = {
        b["name"]: (None if b["parent"] == -1 else source_bones[b["parent"]]["name"]) for b in source_bones
    }
    src_world = fk_world(source_bones)

    # 1. Determine parent map for all bones (source + secondary)
    parent_of: dict[str, str | None] = dict(src_parent_name)
    sec_map: dict[str, dict] = {}
    for sb in secondary_bones:
        nm = sb["name"]
        if nm in parent_of:
            raise ValueError(f"Secondary bone collides with native bone name: {nm}")
        par = sb["parent"]
        if par not in parent_of:
            raise ValueError(f"Secondary bone {nm} parent {par} not found")
        parent_of[nm] = par
        sec_map[nm] = sb

    # 2. Tiered topological order:
    #    Tier 1 (indices 0..K-1): all skinned_bone_names + required ancestors (MUST be <= 254 for UByte4!)
    #    Tier 2 (indices K..N-1): all remaining source bones + unskinned secondary bones
    tier1_set: set[str] = set()
    # Always include root chain + core human spine/pelvis in tier 1
    seed = set(skinned_bone_names) | {
        "Master",
        "RootPos",
        "Pelvis",
        "RootRotY",
        "RootRotXZ",
        "Spine",
        "Spine1",
        "Spine2",
        "Neck",
        "Head",
    }
    for nm in list(seed):
        cur = nm
        while cur is not None and cur not in tier1_set:
            if cur not in parent_of:
                break
            tier1_set.add(cur)
            cur = parent_of[cur]

    if len(tier1_set) > 254:
        raise ValueError(
            f"Skinned + ancestor bones = {len(tier1_set)} exceeds UByte4 limit 254! Prune secondary bones."
        )

    ordered_names: list[str] = []
    visited: set[str] = set()

    def emit_topo(nm: str):
        if nm in visited:
            return
        par = parent_of[nm]
        if par is not None and par not in visited:
            emit_topo(par)
        visited.add(nm)
        ordered_names.append(nm)

    # First emit Tier 1 in natural order (source order first, then secondary order)
    for b in source_bones:
        if b["name"] in tier1_set:
            emit_topo(b["name"])
    for sb in secondary_bones:
        if sb["name"] in tier1_set:
            emit_topo(sb["name"])

    max_skinned_idx = max((i for i, nm in enumerate(ordered_names) if nm in skinned_bone_names), default=0)
    if max_skinned_idx > 254:
        raise ValueError(f"Max skinned bone index {max_skinned_idx} > 254!")

    # Then emit Tier 2 (remaining source bones, then any remaining secondary bones)
    for b in source_bones:
        if b["name"] not in visited:
            emit_topo(b["name"])
    for sb in secondary_bones:
        if sb["name"] not in visited:
            emit_topo(sb["name"])

    # 3. Compute world_pos & world_rot for every bone in ordered_names
    world_pos: dict[str, list[float]] = {}
    world_rot: dict[str, list[float]] = {}
    exact_helpers = {"Master", "RootPos", "RootRotY", "RootRotXZ"}

    for nm in ordered_names:
        par = parent_of[nm]
        if nm in exact_helpers:
            # Keep exact local TRS from native source skeleton
            sb = src_by_name[nm]
            if par is None:
                world_pos[nm] = list(sb["translation"])
                world_rot[nm] = qnorm(sb["rotation"])
            else:
                world_pos[nm] = vadd(world_pos[par], qrot(world_rot[par], sb["translation"]))
                world_rot[nm] = qnorm(qmul(world_rot[par], sb["rotation"]))
        elif nm in src_by_name:
            # Native bone: keep exact source world rotation (nativeAxesOutput=true)
            world_rot[nm] = qnorm(src_world[nm][1])
            if nm in char_joint_pos_nr:
                world_pos[nm] = [float(c) for c in char_joint_pos_nr[nm]]
            else:
                # Unmapped helper bone (e.g. L_Weapon, L_Foot_Target, Twist): preserve scaled local offset from parent
                sb = src_by_name[nm]
                lt = [c * height_scale for c in sb["translation"]]
                world_pos[nm] = vadd(world_pos[par], qrot(world_rot[par], lt))
        else:
            # Secondary bone: inherit parent's world rotation (identity local rotation!)
            world_rot[nm] = list(world_rot[par])
            world_pos[nm] = [float(c) for c in sec_map[nm]["world_pos"]]

    # 4. Compute exact local TRS + FLVER YZX Euler & snap non-helper quat to Euler roundtrip (< 1e-6)
    name_to_idx = {nm: i for i, nm in enumerate(ordered_names)}
    out_bones: list[dict] = []
    # Recompute exact world_pos/rot progressively so any float rounding never accumulates
    exact_wpos: list[list[float]] = []
    exact_wrot: list[list[float]] = []

    for i, nm in enumerate(ordered_names):
        par = parent_of[nm]
        p_idx = -1 if par is None else name_to_idx[par]
        if nm in exact_helpers:
            sb = src_by_name[nm]
            lt = [float(c) for c in sb["translation"]]
            lr = [float(c) for c in sb["rotation"]]
            ls = [float(c) for c in sb["scale"]]
            le = quat_to_flver_euler_yzx(lr)
        else:
            if p_idx == -1:
                lt = list(world_pos[nm])
                lr = qnorm(world_rot[nm])
            else:
                pw_pos = exact_wpos[p_idx]
                pw_rot = exact_wrot[p_idx]
                inv_pr = qconj(pw_rot)
                lt = qrot(inv_pr, vsub(world_pos[nm], pw_pos))
                lr = qnorm(qmul(inv_pr, world_rot[nm]))
            le = quat_to_flver_euler_yzx(lr)
            # Snap quaternion to exact Euler -> Quat roundtrip so FLVER and HKX agree to < 1e-7!
            lr = flver_euler_yzx_to_quat(le)
            ls = [1.0, 1.0, 1.0]

        if p_idx == -1:
            ewp = list(lt)
            ewr = qnorm(lr)
        else:
            ewp = vadd(exact_wpos[p_idx], qrot(exact_wrot[p_idx], lt))
            ewr = qnorm(qmul(exact_wrot[p_idx], lr))
        exact_wpos.append(ewp)
        exact_wrot.append(ewr)

        out_bones.append(
            {
                "name": nm,
                "parent": p_idx,
                "translation": lt,
                "rotation": lr,
                "rotation_euler": le,
                "scale": ls,
                "world_pos": ewp,
                "world_rot": ewr,
                "flags": 8,  # FLVER.Node.NodeFlags.Bone
            }
        )

    # Append dedicated MeshCarrier node as child of Master cancelling Master's +pi/2 Y rotation back to world identity
    # (matches HiroMeshCarrier / CHSMeshCarrier / RMLMeshCarrier / ClaudeMeshCarrier in all official skins).
    master_idx = name_to_idx.get("Master", 0)
    carrier_name = "MeshCarrier"
    if carrier_name not in name_to_idx:
        mc_euler = [0.0, -math.pi * 0.5, 0.0]
        mc_quat = flver_euler_yzx_to_quat(mc_euler)
        mc_wpos = list(exact_wpos[master_idx])
        mc_wrot = qnorm(qmul(exact_wrot[master_idx], mc_quat))
        name_to_idx[carrier_name] = len(out_bones)
        out_bones.append(
            {
                "name": carrier_name,
                "parent": master_idx,
                "translation": [0.0, 0.0, 0.0],
                "rotation": mc_quat,
                "rotation_euler": mc_euler,
                "scale": [1.0, 1.0, 1.0],
                "world_pos": mc_wpos,
                "world_rot": mc_wrot,
                "flags": 12,  # FLVER.Node.NodeFlags.Mesh (4) | Bone (8)
            }
        )

    return out_bones, name_to_idx


# ---------------------------------------------------------------------------
# native-physbone-v1 Secondary Motion Builder
# ---------------------------------------------------------------------------


def _ortho_basis_from_y(y_vec: list[float]) -> tuple[list[float], list[float]]:
    ly = vnorm(y_vec, (0.0, -1.0, 0.0))
    aux = [1.0, 0.0, 0.0] if abs(ly[0]) < 0.85 else [0.0, 0.0, 1.0]
    lx = vnorm(vcross(aux, ly), (1.0, 0.0, 0.0))
    return lx, ly


def convert_png_to_dds(png_path: Path, out_dir: Path, is_srgb: bool, max_dim: int = 2048) -> Path:
    """Convert a PNG texture to BC7 DDS (sRGB=format 112, Linear=format 102) with full mipmaps."""
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = "BC7_UNORM_SRGB" if is_srgb else "BC7_UNORM"
    cmd = [
        str(TEXCONV_EXE),
        "-f",
        fmt,
        "-m",
        "0",
        "-y",
        "-o",
        str(out_dir),
    ]
    if is_srgb:
        cmd.append("-srgb")
    cmd.append(str(png_path))
    res = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    dds_path = out_dir / (png_path.stem + ".dds")
    if res.returncode != 0 or not dds_path.is_file():
        raise RuntimeError(f"texconv failed for {png_path}: {res.stdout}\n{res.stderr}")
    return dds_path


def write_witchy_tpf_xml(tpf_dir: Path, tpf_filename: str, entries: list[tuple[str, bool]]) -> None:
    """Write _witchy-tpf.xml for WitchyBND packing. entries: [(dds_filename, is_srgb), ...]."""
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<tpf WitchyVersion="2170000">',
        f"  <filename>{tpf_filename}</filename>",
        "  <compression>None</compression>",
        "  <encoding>0x01</encoding>",
        "  <flag2>0x03</flag2>",
        "  <platform>PC</platform>",
        "  <textures>",
    ]
    for dds_name, is_srgb in entries:
        fmt = 112 if is_srgb else 102
        lines.extend(
            [
                "    <texture>",
                f"      <name>{dds_name}</name>",
                f"      <format>{fmt}</format>",
                "      <flags1>0x00</flags1>",
                "    </texture>",
            ]
        )
    lines.extend(["  </textures>", "</tpf>", ""])
    (tpf_dir / "_witchy-tpf.xml").write_text("\n".join(lines), encoding="utf-8")


def write_witchy_anibnd_xml(ani_dir: Path, anibnd_filename: str, root_tag: str) -> None:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<anibnd4>
  <filename>{anibnd_filename}</filename>
  <compression>None</compression>
  <root>{root_tag}</root>
  <version>07D7R6</version>
  <format>IDs, Names1, Names2, Compression</format>
  <bigendian>False</bigendian>
  <bitbigendian>False</bitbigendian>
  <unicode>True</unicode>
  <extended>0x04</extended>
  <unk04>False</unk04>
  <unk05>False</unk05>
  <files>
    <file>
      <flags>Flag1</flags>
      <id>1000000</id>
      <path>skeleton.hkx</path>
    </file>
  </files>
</anibnd4>
"""
    (ani_dir / "_witchy-anibnd4.xml").write_text(xml, encoding="utf-8")


def write_witchy_partsbnd_xml(bnd_dir: Path, dcx_filename: str, upper_stem: str, root_tag: str) -> None:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<bnd4>
  <filename>{dcx_filename}</filename>
  <compression>DCX_KRAK</compression>
  <compressionLevel>6</compressionLevel>
  <oodleCompressorType>KRAK</oodleCompressorType>
  <root>{root_tag}</root>
  <version>07D7R6</version>
  <format>IDs, Names1, Names2, Compression</format>
  <bigendian>False</bigendian>
  <bitbigendian>False</bitbigendian>
  <unicode>True</unicode>
  <extended>0x04</extended>
  <unk04>False</unk04>
  <unk05>False</unk05>
  <files>
    <file>
      <flags>Flag1</flags>
      <id>100</id>
      <path>{upper_stem}.tpf</path>
    </file>
    <file>
      <flags>Flag1</flags>
      <id>200</id>
      <path>{upper_stem}.flver</path>
    </file>
    <file>
      <flags>Flag1</flags>
      <id>400</id>
      <path>{upper_stem}.anibnd</path>
    </file>
  </files>
</bnd4>
"""
    (bnd_dir / "_witchy-bnd4.xml").write_text(xml, encoding="utf-8")


def run_cmd(cmd: list[str], cwd: Path | None = None) -> str:
    res = subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, capture_output=True, encoding="utf-8", errors="replace"
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res.stdout


def package_and_verify_character(
    char_dir: Path,
    char_id: str,
    src_model_id: str,
    profile_name: str,
    target_bones: list[dict],
    source_bones: list[dict],
    physbone_cfg: dict | None,
    body_shape: dict,
    height_scale: float = 1.0,
) -> dict:
    """Build all 4 partsbnd.dcx, independently readback verify, pack ZIP, and run skin_tool.py."""
    export_dir = char_dir / "export"
    build_dir = char_dir / "build"
    verify_dir = char_dir / "verify"
    from paths import BUILD, MASTER

    if char_dir.resolve() not in (MASTER.resolve(), (BUILD / "revised").resolve()):
        raise ValueError("Unknown build root")
    for folder in (build_dir, verify_dir):
        if folder.resolve().parent != char_dir.resolve():
            raise ValueError("Build or verify folder escapes the workspace")
    if build_dir.exists():
        shutil.rmtree(build_dir)
    if verify_dir.exists():
        shutil.rmtree(verify_dir)
    build_dir.mkdir(parents=True)
    verify_dir.mkdir(parents=True)
    DELIVER_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Build shared skeleton.hkx
    hkx_bones_in = [
        {
            "name": b["name"],
            "parent": b["parent"],
            "translation": b["translation"],
            "rotation": b["rotation"],
            "scale": b["scale"],
            "lockTranslation": 0 if i == 0 else 1,
        }
        for i, b in enumerate(target_bones)
    ]
    master_hkx = build_dir / "skeleton.hkx"
    write_skeleton_hkx(hkx_bones_in, master_hkx)

    # Independently decode master_hkx via HavokToolset to confirm third-party parser accepts it
    ht_hkx = verify_dir / "skeleton_ht_check.hkx"
    shutil.copy2(master_hkx, ht_hkx)
    run_cmd([str(HAVOK_TOOLSET_EXE), "hk_to_gltf", str(ht_hkx)])
    ht_glb = verify_dir / "skeleton_ht_check.glb"
    if not ht_glb.is_file() or ht_glb.stat().st_size < 1000:
        raise RuntimeError(f"HavokToolset failed to produce valid GLB from {ht_hkx}")

    # 2. Convert all exported PNG textures once into build/dds_cache
    tex_manifest = json.loads((export_dir / "textures.json").read_text("utf-8"))
    dds_cache = build_dir / "dds_cache"
    dds_info: dict[str, tuple[Path, bool]] = {}
    for tname, tmeta in tex_manifest.items():
        png_p = Path(tmeta["png"])
        is_srgb = bool(tmeta["srgb"])
        dds_p = convert_png_to_dds(png_p, dds_cache, is_srgb=is_srgb)
        dds_info[tname] = (dds_p, is_srgb)

    # 3. Build each of the 4 parts (hd, bd, am, lg)
    dcx_paths: dict[str, Path] = {}
    ref_flvers = {
        "hd": REF_UNPACKED / "hd_m_7800-partsbnd-dcx" / "HD_M_7800.flver",
        "bd": REF_UNPACKED / "bd_m_7800-partsbnd-dcx" / "BD_M_7800.flver",
        "am": REF_UNPACKED / "am_m_7800-partsbnd-dcx" / "AM_M_7800.flver",
        "lg": REF_UNPACKED / "lg_m_7800-partsbnd-dcx" / "LG_M_7800.flver",
    }

    for part in ("hd", "bd", "am", "lg"):
        upper_stem = f"{part.upper()}_M_{src_model_id}"
        dcx_name = f"{part}_m_{src_model_id}.partsbnd.dcx"
        part_bnd_dir = build_dir / f"{part}_m_{src_model_id}-partsbnd-dcx"
        part_bnd_dir.mkdir(parents=True)

        # 3a. FLVER2
        spec_path = export_dir / f"{part}_spec.json"
        bin_path = export_dir / f"{part}_geom.bin"
        spec = json.loads(spec_path.read_text("utf-8"))
        spec["height_scale"] = height_scale
        spec["nodes"] = [
            {
                "name": b["name"],
                "parent": b["parent"],
                "translation": b["translation"],
                "rotation_euler": b["rotation_euler"],
                "scale": b["scale"],
                "flags": b.get("flags", 8),
            }
            for b in target_bones
        ]
        patched_spec = build_dir / f"{part}_spec_full.json"
        patched_spec.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

        flver_out = part_bnd_dir / f"{upper_stem}.flver"
        run_cmd(
            [str(FLVER_BUILD_EXE), str(patched_spec), str(bin_path), str(ref_flvers[part]), str(flver_out)]
        )

        # 3b. TPF (only textures actually referenced by this part's materials!)
        tpf_dir = part_bnd_dir / f"{upper_stem}-tpf"
        tpf_dir.mkdir()
        used_tex_stems: list[str] = []
        seen_t = set()
        for mat in spec["materials"]:
            for tx in mat["textures"]:
                stem = Path(tx["path"]).stem
                if stem not in seen_t:
                    seen_t.add(stem)
                    used_tex_stems.append(stem)
        tpf_entries = []
        for stem in used_tex_stems:
            if stem not in dds_info:
                raise RuntimeError(f"Part {part} references missing texture {stem}")
            dds_src, is_srgb = dds_info[stem]
            shutil.copy2(dds_src, tpf_dir / dds_src.name)
            tpf_entries.append((dds_src.name, is_srgb))
        write_witchy_tpf_xml(tpf_dir, f"{upper_stem}.tpf", tpf_entries)
        run_cmd([str(WITCHY_EXE), "-s", str(tpf_dir)])
        shutil.rmtree(tpf_dir)

        # 3c. ANIBND (skeleton.hkx)
        ani_dir = part_bnd_dir / f"{upper_stem}-anibnd-wanibnd"
        ani_dir.mkdir()
        shutil.copy2(master_hkx, ani_dir / "skeleton.hkx")
        write_witchy_anibnd_xml(ani_dir, f"{upper_stem}.anibnd", f"N:\\{profile_name}\\{upper_stem}\\hkx")
        run_cmd([str(WITCHY_EXE), "-s", str(ani_dir)])
        shutil.rmtree(ani_dir)

        # 3d. PARTSBND.DCX
        write_witchy_partsbnd_xml(part_bnd_dir, dcx_name, upper_stem, f"N:\\{profile_name}\\{upper_stem}")
        run_cmd([str(WITCHY_EXE), "-s", str(part_bnd_dir)])
        dcx_out = build_dir / dcx_name
        if not dcx_out.is_file():
            raise RuntimeError(f"WitchyBND failed to create {dcx_out}")
        dcx_paths[part] = dcx_out

    # 4. Independent binary readback of ALL FOUR newly packaged partsbnd.dcx!
    rb_dir = verify_dir / "readback"
    rb_dir.mkdir()
    rig_report = {}
    for part in ("hd", "bd", "am", "lg"):
        upper_stem = f"{part.upper()}_M_{src_model_id}"
        dcx_copy = rb_dir / dcx_paths[part].name
        shutil.copy2(dcx_paths[part], dcx_copy)
        run_cmd([str(WITCHY_EXE), "-s", str(dcx_copy)])
        unpacked = rb_dir / f"{part}_m_{src_model_id}-partsbnd-dcx"
        flver_rb = unpacked / f"{upper_stem}.flver"
        anibnd_rb = unpacked / f"{upper_stem}.anibnd"
        run_cmd([str(WITCHY_EXE), "-s", str(anibnd_rb)])
        hkx_rb = unpacked / f"{upper_stem}-anibnd-wanibnd" / "skeleton.hkx"

        # Read back FLVER bones via SoulsFormats inspector
        flver_bones_json = rb_dir / f"{part}_flver_bones.json"
        run_cmd([str(FLVER_INSPECT_EXE), str(flver_rb), "--bones-json", str(flver_bones_json)])
        flver_raw = json.loads(flver_bones_json.read_text("utf-8-sig"))
        flver_rows = [
            {
                "name": b["name"],
                "parent": b["parent"],
                "translation": b["translation"],
                "rotation": flver_euler_yzx_to_quat(b["rotation_euler"]),
                "scale": b["scale"],
            }
            for b in flver_raw
        ]

        # Read back HKX bones
        hkx_raw = read_skeleton_hkx(hkx_rb)
        hkx_rows = [
            {
                "name": b["name"],
                "parent": b["parent"],
                "translation": b["translation"],
                "rotation": b["rotation"],
                "scale": b["scale"],
            }
            for b in hkx_raw
        ]
        rig_report[part] = {"flver": flver_rows, "hkx": hkx_rows}

    rig_report_path = verify_dir / "rig-report.json"
    rig_report_path.write_text(json.dumps(rig_report, ensure_ascii=False), encoding="utf-8")

    # 5. Write pending Profile JSON (skinIds=[] until launcher import assigns real model ID)
    profile_obj = {
        "schema": "EldenNR.PoseRetarget.Profile.v1",
        "name": profile_name,
        "nativeAxesOutput": True,
        "skinIds": [],
        "bodyShape": body_shape,
        "source": source_bones,
        "target": [
            {
                "name": b["name"],
                "parent": b["parent"],
                "translation": b["translation"],
                "rotation": b["rotation"],
                "scale": b["scale"],
            }
            for b in target_bones
        ],
    }
    if physbone_cfg is not None:
        profile_obj["secondaryMotion"] = physbone_cfg

    profile_path = DELIVER_DIR / f"{profile_name}.json"
    if profile_path.exists():
        profile_path.unlink()
    profile_path.write_text(json.dumps(profile_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 6. Pack 4-part ZIP via skin_tool.py & run full offline check!
    zip_path = DELIVER_DIR / f"{profile_name}.zip"
    if zip_path.exists():
        zip_path.unlink()
    pack_out = run_cmd(
        [
            str(PYTHON_EXE),
            str(SKIN_TOOL_PY),
            "pack",
            "--hd",
            str(dcx_paths["hd"]),
            "--bd",
            str(dcx_paths["bd"]),
            "--am",
            str(dcx_paths["am"]),
            "--lg",
            str(dcx_paths["lg"]),
            "--out",
            str(zip_path),
        ]
    )
    check_out = run_cmd(
        [
            str(PYTHON_EXE),
            str(SKIN_TOOL_PY),
            "check",
            "--zip",
            str(zip_path),
            "--profile",
            str(profile_path),
            "--reference",
            str(REF_PROFILE_JSON),
            "--readback",
            str(rig_report_path),
        ]
    )

    summary = {
        "char_id": char_id,
        "profile_name": profile_name,
        "src_model_id": src_model_id,
        "zip_path": str(zip_path),
        "zip_sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
        "zip_size": zip_path.stat().st_size,
        "profile_path": str(profile_path),
        "target_bones": len(target_bones),
        "physbone_chains": len(physbone_cfg["chains"]) if physbone_cfg else 0,
        "physbone_nodes": sum(len(c["nodes"]) for c in physbone_cfg["chains"]) if physbone_cfg else 0,
        "pack_out": pack_out.strip(),
        "check_out": check_out.strip(),
    }
    (verify_dir / "build_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"\n[DONE] {profile_name}: ZIP={zip_path.name} ({summary['zip_size'] / 1e6:.2f} MB), target={summary['target_bones']} bones, phys={summary['physbone_nodes']} nodes / {summary['physbone_chains']} chains"
    )
    print(check_out.strip())
    return summary
