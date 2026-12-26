"""Shared Blender 4.2.23 extraction, retargeting, 4-part splitting, texture packing, and preview rendering."""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from mathutils import Matrix


# ---------------------------------------------------------------------------
# Coordinate conversion: Blender (+X=Left, -Y=Fwd, +Z=Up) -> Nightreign (+X=Left, +Y=Up, -Z=Fwd)
# ---------------------------------------------------------------------------


def bl_to_nr_pos(v) -> list[float]:
    return [float(v[0]), float(v[2]), float(v[1])]


def bl_to_nr_dir(v) -> list[float]:
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if l < 1e-8:
        return [0.0, 1.0, 0.0]
    return [float(v[0] / l), float(v[2] / l), float(v[1] / l)]


# ---------------------------------------------------------------------------
# Core Nightreign humanoid bone part classification (for automatic 4-part split)
# ---------------------------------------------------------------------------

HD_BONES = {"Neck", "Head", "Jaw", "Lips_Lower", "L_eyeA", "L_eyeB", "R_eyeA", "R_eyeB"}
AM_BONES = {
    "L_UpperArm",
    "L_Forearm",
    "L_Hand",
    "L_Elbow",
    "L_UpArmTwist",
    "L_UpArmTwist1",
    "L_ForeArmTwist",
    "L_ForeArmTwist1",
    "R_UpperArm",
    "R_Forearm",
    "R_Hand",
    "R_Elbow",
    "R_UpArmTwist",
    "R_UpArmTwist1",
    "R_ForeArmTwist",
    "R_ForeArmTwist1",
    "L_Finger0",
    "L_Finger01",
    "L_Finger02",
    "L_Finger1",
    "L_Finger11",
    "L_Finger12",
    "L_Finger2",
    "L_Finger21",
    "L_Finger22",
    "L_Finger3",
    "L_Finger31",
    "L_Finger32",
    "L_Finger4",
    "L_Finger41",
    "L_Finger42",
    "R_Finger0",
    "R_Finger01",
    "R_Finger02",
    "R_Finger1",
    "R_Finger11",
    "R_Finger12",
    "R_Finger2",
    "R_Finger21",
    "R_Finger22",
    "R_Finger3",
    "R_Finger31",
    "R_Finger32",
    "R_Finger4",
    "R_Finger41",
    "R_Finger42",
}
LG_BONES = {
    "L_Thigh",
    "L_Calf",
    "L_Foot",
    "L_Toe0",
    "L_Knee",
    "L_ThighTwist",
    "L_ThighTwist1",
    "L_CalfTwist",
    "L_CalfTwist1",
    "R_Thigh",
    "R_Calf",
    "R_Foot",
    "R_Toe0",
    "R_Knee",
    "R_ThighTwist",
    "R_ThighTwist1",
    "R_CalfTwist",
    "R_CalfTwist1",
}


# ---------------------------------------------------------------------------
# Material templates (verified present in user's allmaterial.matbinbnd.dcx!)
# ---------------------------------------------------------------------------


def make_wuwa_material_spec(
    mat_name: str,
    role: str,
    albedo_stem: str,
    normal_stem: str,
    metal_stem: str,
    mask_stem: str,
    white_lin_stem: str,
    white_srgb_stem: str,
) -> dict:
    """Create a FLVER material referencing HajimiMod's loaded NRHIRO_WW_* Wuwa toon shaders."""
    role_to_mtd = {
        "face": "NRHIRO_WW_Face.matxml",
        "eye": "NRHIRO_WW_Detail.matxml",
        "detail": "NRHIRO_WW_Detail.matxml",
        "skin": "NRHIRO_WW_Skin.matxml",
        "bangs": "NRHIRO_WW_Bangs.matxml",
        "hair": "NRHIRO_WW_Back.matxml",
        "skirt": "NRHIRO_WW_Skirt.matxml",
        "coat": "NRHIRO_WW_Coat.matxml",
        "ornament": "NRHIRO_WW_Ornament.matxml",
        "shoe": "NRHIRO_WW_Shoe.matxml",
    }
    mtd = role_to_mtd.get(role, "NRHIRO_WW_Skirt.matxml")
    return {
        "name": mat_name,
        "mtd": mtd,
        "textures": [
            {
                "type": "C_AMSN__Glow_snp_Texture2D_2_AlbedoMap_0",
                "path": f"{albedo_stem}.tif",
                "unk10": 0,
                "unk11": False,
            },
            {
                "type": "C_AMSN__Glow_snp_Texture2D_0_MetallicMap_0",
                "path": f"{metal_stem}.tif",
                "unk10": 0,
                "unk11": False,
            },
            {
                "type": "C_AMSN__Glow_snp_Texture2D_7_NormalMap_4",
                "path": f"{normal_stem}.tif",
                "unk10": 0,
                "unk11": False,
            },
            {
                "type": "C_AMSN__Glow_snp_Texture2D_1_EmissiveMap",
                "path": f"{albedo_stem}.tif",
                "unk10": 0,
                "unk11": False,
            },
            {"type": "WuwaColor", "path": f"{albedo_stem}.tif", "unk10": 1, "unk11": True},
            {"type": "WuwaMask", "path": f"{mask_stem}.tif", "unk10": 1, "unk11": True},
            {"type": "WuwaHair", "path": f"{white_lin_stem}.tif", "unk10": 1, "unk11": True},
            {"type": "WuwaRamp", "path": f"{white_srgb_stem}.tif", "unk10": 1, "unk11": True},
        ],
    }


def remap_and_prune_bones(
    mesh_objs: list[bpy.types.Object],
    arm_obj: bpy.types.Object,
    src_to_nr: dict[str, str],
    keep_secondary_fn,
    max_secondary_bones: int = 165,
    extra_bone_world_pos: dict[str, list[float]] | None = None,
    z_rotate_deg: float = 0.0,
    z_shift: float = 0.0,
    global_scale: float = 1.0,
) -> tuple[dict[str, str], list[dict], set[str]]:
    """Resolve every vertex group -> final Nightreign bone name (core or kept secondary).

    - Core bones map via src_to_nr.
    - Secondary bones passing keep_secondary_fn(bname, parent_nr) and having actual mesh weight
      are preserved as chains (capped to max_secondary_bones by weight importance so total
      skinned + ancestor bones stays <= 245, safely inside UByte4 0..255).
    - All other bones (twist/dummy/IK/pruned tips) fold cleanly up to their nearest kept ancestor!
    """
    arm = arm_obj.data
    pre_xform = (
        Matrix.Translation((0.0, 0.0, z_shift))
        @ Matrix.Scale(global_scale, 4)
        @ Matrix.Rotation(math.radians(z_rotate_deg), 4, "Z")
    )
    mw = pre_xform @ arm_obj.matrix_world
    b_by_name = {b.name: b for b in arm.bones}

    # Measure total vertex weight per source bone across all active meshes
    weight_mass: dict[str, float] = {}
    for obj in mesh_objs:
        vg_names = [vg.name for vg in obj.vertex_groups]
        for v in obj.data.vertices:
            for g in v.groups:
                if g.weight > 1e-4 and g.group < len(vg_names):
                    nm = vg_names[g.group]
                    weight_mass[nm] = weight_mass.get(nm, 0.0) + g.weight

    # Helper to find nearest mapped core ancestor of any source bone
    def nearest_core_ancestor(bname: str) -> str:
        cur = b_by_name.get(bname)
        while cur is not None:
            if cur.name in src_to_nr:
                return src_to_nr[cur.name]
            cur = cur.parent
        return "Pelvis"

    # Candidate secondary bones: not in src_to_nr, classified by keep_secondary_fn -> group string or None
    candidates: dict[str, str] = {}
    for b in arm.bones:
        if b.name in src_to_nr:
            continue
        anc = nearest_core_ancestor(b.name)
        grp = keep_secondary_fn(b.name, anc)
        if grp is not None:
            candidates[b.name] = grp

    # Filter candidates to those with actual weight OR needed as parent of a weighted candidate
    weighted_cands = {nm for nm in candidates if weight_mass.get(nm, 0.0) > 0.05}
    # Add required candidate ancestors
    needed_cands: set[str] = set()
    for nm in list(weighted_cands):
        cur = b_by_name[nm]
        while cur is not None and cur.name in candidates:
            needed_cands.add(cur.name)
            cur = cur.parent

    # If > max_secondary_bones, prune lowest-weight chains/leaves until <= max_secondary_bones
    if len(needed_cands) > max_secondary_bones:
        # Group into root subtrees under core bones
        subtrees: dict[str, list[str]] = {}
        for nm in needed_cands:
            cur = b_by_name[nm]
            root = nm
            while cur.parent is not None and cur.parent.name in needed_cands:
                cur = cur.parent
                root = cur.name
            subtrees.setdefault(root, []).append(nm)

        # Keep whole chains ordered by total weight mass (prioritizing hair/skirt/ponytail)
        prio = {
            "ponytail": 3.0,
            "hair": 2.5,
            "skirt": 2.2,
            "bangs": 2.0,
            "ribbon": 1.8,
            "sleeve": 1.5,
            "breast": 1.3,
            "accessory": 1.0,
        }
        scored = []
        for root, members in subtrees.items():
            grp = candidates[root]
            mass = sum(weight_mass.get(m, 0.0) for m in members) * prio.get(grp, 1.0)
            scored.append((mass, root, members))
        scored.sort(reverse=True)

        kept_set: set[str] = set()
        for mass, root, members in scored:
            if len(kept_set) + len(members) <= max_secondary_bones:
                kept_set.update(members)
            else:
                # Try taking top of chain (depth-ordered prefix) if room >= 2
                rem = max_secondary_bones - len(kept_set)
                if rem >= 2:
                    # BFS from root
                    order = []
                    q = [root]
                    mset = set(members)
                    while q and len(order) < rem:
                        u = q.pop(0)
                        order.append(u)
                        for ch in b_by_name[u].children:
                            if ch.name in mset:
                                q.append(ch.name)
                    kept_set.update(order)
        needed_cands = kept_set

    # Sanitize secondary bone names to clean ASCII (important for HKX/FLVER stability!)
    sec_orig_to_clean: dict[str, str] = {}
    used_clean: set[str] = set(src_to_nr.values())
    sec_list: list[dict] = []

    def emit_sec_topo(orig_nm: str):
        if orig_nm in sec_orig_to_clean:
            return
        b = b_by_name[orig_nm]
        par = b.parent
        # Ensure parent emitted first if it's also a kept secondary bone
        if par is not None and par.name in needed_cands:
            emit_sec_topo(par.name)
            par_clean = sec_orig_to_clean[par.name]
        else:
            par_clean = nearest_core_ancestor(orig_nm)

        # Create clean ASCII name
        safe = "".join(c if (c.isascii() and (c.isalnum() or c in "_-")) else "_" for c in orig_nm).strip(
            "_"
        )
        if not safe or not safe[0].isalpha():
            safe = f"Sec_{len(sec_list):03d}"
        base = f"PB_{safe}"[:44]
        cand = base
        suffix = 1
        while cand in used_clean:
            cand = f"{base[:39]}_{suffix}"
            suffix += 1
        used_clean.add(cand)
        sec_orig_to_clean[orig_nm] = cand

        wpos = (
            extra_bone_world_pos[orig_nm]
            if (extra_bone_world_pos and orig_nm in extra_bone_world_pos)
            else bl_to_nr_pos(mw @ b.head_local)
        )
        sec_list.append(
            {
                "name": cand,
                "orig_name": orig_nm,
                "parent": par_clean,
                "world_pos": wpos,
                "group": candidates[orig_nm],
            }
        )

    for nm in sorted(needed_cands):
        emit_sec_topo(nm)

    # Final mapping for EVERY source bone -> Nightreign bone name (core or kept secondary)
    final_map: dict[str, str] = {}
    for b in arm.bones:
        if b.name in src_to_nr:
            final_map[b.name] = src_to_nr[b.name]
        elif b.name in sec_orig_to_clean:
            final_map[b.name] = sec_orig_to_clean[b.name]
        else:
            # Walk up parent chain to nearest kept secondary or mapped core bone
            cur = b.parent
            resolved = None
            while cur is not None:
                if cur.name in sec_orig_to_clean:
                    resolved = sec_orig_to_clean[cur.name]
                    break
                if cur.name in src_to_nr:
                    resolved = src_to_nr[cur.name]
                    break
                cur = cur.parent
            final_map[b.name] = resolved if resolved else "Pelvis"

    # Compute which final bones actually have vertex weight
    skinned_final: set[str] = set()
    for orig_nm, m in weight_mass.items():
        if m > 1e-4 and orig_nm in final_map:
            skinned_final.add(final_map[orig_nm])

    return final_map, sec_list, skinned_final


# ---------------------------------------------------------------------------
# 4-Part Split & Geometry Binary Export
# ---------------------------------------------------------------------------


def infer_bone_part(bone_name: str, bone_parent_map: dict[str, str | None]) -> str:
    """Classify a Nightreign bone (including secondary bones) into hd / bd / am / lg."""
    cur: str | None = bone_name
    while cur is not None:
        if cur in HD_BONES:
            return "hd"
        if cur in AM_BONES:
            return "am"
        if cur in LG_BONES:
            return "lg"
        if cur in (
            "Pelvis",
            "Spine",
            "Spine1",
            "Spine2",
            "L_Clavicle",
            "R_Clavicle",
            "L_Pectoral",
            "R_Pectoral",
        ):
            return "bd"
        cur = bone_parent_map.get(cur)
    return "bd"


def save_solid_png(path: Path, rgba: tuple[float, float, float, float], size: int = 16) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = bpy.data.images.new(name=path.stem, width=size, height=size, alpha=True)
    img.colorspace_settings.name = "Non-Color"
    img.pixels.foreach_set([c for _ in range(size * size) for c in rgba])
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return path
