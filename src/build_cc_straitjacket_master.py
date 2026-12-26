"""Build the Blender master mesh, original rig, texture set and private intermediate export."""

from __future__ import annotations

import json
import math
import shutil
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

MW_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MW_DIR))

import blender_export_common as bec
import nr_skin_core as core
import cc_master_common as cm

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
CHAR_ID = "cc_straitjacket_master"
PROFILE_NAME = "CC_Straitjacket"
SRC_MODEL_ID = "7163"
TARGET_HEAD_Y = 1.525
BODY_SHAPE = {"shoulder": 0.0, "arm": 0.36}

from paths import MASTER as CHAR_DIR, SEED as DELIVER_DIR, MODEL

DAE_PATH = MODEL / "player_354_3_c.dae"

EXPORT_DIR = CHAR_DIR / "export"
TEX_DIR = EXPORT_DIR / "textures"
AO_DIR = CHAR_DIR / "ao_bakes"
VERIFY_DIR = CHAR_DIR / "verify"
core.DELIVER_DIR = DELIVER_DIR

# Core Bip001 -> Nightreign 150-Bone Mapping (+ Twists!)
# ---------------------------------------------------------------------------
SRC_JOINT_POS_MAP: dict[str, str] = {
    "Bip001_Pelvis": "Pelvis",
    "Bip001_Spine": "Spine",
    "Bip001_Spine1": "Spine2",
    "Bip001_Neck": "Neck",
    "Bip001_Head": "Head",
    "Bip001_L_Clavicle": "L_Clavicle",
    "Bip001_L_UpperArm": "L_UpperArm",
    "Bip001_LUpArmTwist1": "L_UpArmTwist1",
    "Bip001_L_Forearm": "L_Forearm",
    "Bip001_L_ForeTwist1": "L_ForeArmTwist1",
    "Bip001_L_Hand": "L_Hand",
    "Bip001_R_Clavicle": "R_Clavicle",
    "Bip001_R_UpperArm": "R_UpperArm",
    "Bip001_RUpArmTwist1": "R_UpArmTwist1",
    "Bip001_R_Forearm": "R_Forearm",
    "Bip001_R_ForeTwist1": "R_ForeArmTwist1",
    "Bip001_R_Hand": "R_Hand",
    "Bip001_L_Thigh": "L_Thigh",
    "Bip001_L_Calf": "L_Calf",
    "Bip001_L_Foot": "L_Foot",
    "Bip001_L_Toe0": "L_Toe0",
    "Bip001_R_Thigh": "R_Thigh",
    "Bip001_R_Calf": "R_Calf",
    "Bip001_R_Foot": "R_Foot",
    "Bip001_R_Toe0": "R_Toe0",
}
for _side in ("L", "R"):
    for _fi in range(5):
        for _seg in ("", "1", "2"):
            SRC_JOINT_POS_MAP[f"Bip001_{_side}_Finger{_fi}{_seg}"] = f"{_side}_Finger{_fi}{_seg}"

SRC_TO_NR: dict[str, str] = dict(SRC_JOINT_POS_MAP)
SRC_TO_NR["Bip001_LUpArmTwist"] = "L_UpperArm"
SRC_TO_NR["Bip001_RUpArmTwist"] = "R_UpperArm"
SRC_TO_NR["Bip001_L_ForeTwist"] = "L_Forearm"
SRC_TO_NR["Bip001_R_ForeTwist"] = "R_Forearm"
# Rigidly fold collar/torso/pelvis decorative helper bones cleanly to core bones so collar & harness stay rock-solid!
for _bn in ("bone81", "bone82", "bone83", "bone84", "bone85", "bone86", "bone87", "bone88"):
    SRC_TO_NR[_bn] = "Spine2"
SRC_TO_NR["bone58"] = "L_UpperArm"
for _bn in ("bone77", "bone78", "bone79", "bone80"):
    SRC_TO_NR[_bn] = "R_UpperArm"
SRC_TO_NR["bone111"] = "Pelvis"
SRC_TO_NR["bone22"] = "Head"  # Crown hair anchor stays locked on Head!

TWIST_DRIVERS = [
    {"helper": "L_UpArmTwist1", "start": "L_UpperArm", "end": "L_Forearm", "ratio": 0.50},
    {"helper": "L_ForeArmTwist1", "start": "L_Forearm", "end": "L_Hand", "ratio": 0.50},
    {"helper": "R_UpArmTwist1", "start": "R_UpperArm", "end": "R_Forearm", "ratio": 0.50},
    {"helper": "R_ForeArmTwist1", "start": "R_Forearm", "end": "R_Hand", "ratio": 0.50},
]

# Secondary PhysBone group classification for player_354_3_c.dae:
#   bone00..11: Front bangs (6x2=12)
#   bone12..21: Front side hair locks (2x5=10)
#   bone23..39: Back hair curtains (6x2..3=17)
#   bone40..57 & bone59..76: Bell sleeve cuffs (4 chains x 2 arms = 36)
#   bone89..97 & bone100..108: Split flared trouser cuffs (3 chains x 2 legs = 18)
#   bone98..99 & bone109..110: Loose dangling thigh restraint strap ends (4)
# Total: 97 physics nodes (< 512 limit, max_skinned_idx <= 245!)


def classify_354_3_secondary(bname: str, parent_nr: str) -> str | None:
    if not bname.startswith("bone"):
        return None
    try:
        idx = int(bname[4:])
    except ValueError:
        return None
    if 0 <= idx <= 11:
        return "bangs"
    if 12 <= idx <= 21:
        return "side_hair"
    if 23 <= idx <= 39:
        return "hair"
    if (40 <= idx <= 57) or (59 <= idx <= 76):
        return "sleeve"
    if (89 <= idx <= 97) or (100 <= idx <= 108):
        return "pant_cuff"
    if idx in (98, 99, 109, 110):
        return "strap"
    return None


# ---------------------------------------------------------------------------
# Surgical Arm-to-Torso Restraint Bridge Cleanup (armhole correction)
# ---------------------------------------------------------------------------


def clean_arm_chest_bridge_straps(body_obj: bpy.types.Object) -> None:
    """Quantum Maki 354_3 has a horizontal navy belt bridging empty space from the chest (Spine1)
    to the upper arms (bone58 / bone77..80). In Nightreign combat (raising/swinging arms), any
    bridge triangles spanning Spine1 <-> UpperArm stretch like taffy across the armpits!
    Solution: cleanly trim the empty-air bridge faces beyond |X| > 0.195 on those specific strap
    islands, keeping the crisp torso chest belt tightly rigged to Spine1, while modeling clean
    independent 3D leather + metallic upper-arm cuffs on L/R_UpArmTwist1!
    """
    me = body_obj.data
    mw = body_obj.matrix_world
    vgn = [vg.name for vg in body_obj.vertex_groups]

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # Find connected islands mixing torso (bone81..84/Spine1) and arm bridge (bone58/bone77..80)
    visited = set()
    bridge_vert_ids = set()
    for v in bm.verts:
        if v.index in visited:
            continue
        comp = []
        st = [v]
        visited.add(v.index)
        while st:
            cur = st.pop()
            comp.append(cur.index)
            for e in cur.link_edges:
                ov = e.other_vert(cur)
                if ov.index not in visited:
                    visited.add(ov.index)
                    st.append(ov)
        if len(comp) > 100:
            continue  # Never touch torso/sleeve main shells!
        bones = set()
        for vi in comp:
            for g in me.vertices[vi].groups:
                if g.weight > 0.05 and g.group < len(vgn):
                    bones.add(vgn[g.group])
        if any(b in bones for b in ("bone58", "bone77", "bone78", "bone79", "bone80")) and any(
            b in bones for b in ("Bip001_Spine1", "bone81", "bone82", "bone83", "bone84")
        ):
            bridge_vert_ids.update(comp)

    # Delete ONLY faces on those bridge islands whose center extends outside the ribcage (|X| > 0.165)
    # so the torso chest harness wraps cleanly around the ribcage with zero floating tails!
    del_faces = []
    torso_strap_verts = set()
    for f in bm.faces:
        if all(v.index in bridge_vert_ids for v in f.verts):
            fc = mw @ f.calc_center_median()
            if abs(fc.x) > 0.165:
                del_faces.append(f)
            else:
                for v in f.verts:
                    torso_strap_verts.add(v.index)

    if del_faces:
        bmesh.ops.delete(bm, geom=del_faces, context="FACES")
        # Purge orphan vertices left behind
        orphans = [v for v in bm.verts if not v.link_faces]
        if orphans:
            bmesh.ops.delete(bm, geom=orphans, context="VERTS")
        bm.to_mesh(me)
    bm.free()

    # Ensure remaining torso chest harness vertices (in Z=[1.54, 1.75], |X|<=0.20 with any bone58/77..80 weight)
    # are 100% cleanly locked to Bip001_Spine1 (independent of the arm!)
    arm_bridge_gids = {
        i for i, nm in enumerate(vgn) if nm in ("bone58", "bone77", "bone78", "bone79", "bone80")
    }
    sp1_gid = body_obj.vertex_groups["Bip001_Spine1"].index
    rebound = 0
    for v in me.vertices:
        has_ab = any(g.group in arm_bridge_gids and g.weight > 1e-4 for g in v.groups)
        if has_ab:
            wp = mw @ v.co
            if abs(wp.x) < 0.215:
                for gid in arm_bridge_gids:
                    body_obj.vertex_groups[gid].remove([v.index])
                body_obj.vertex_groups[sp1_gid].add([v.index], 1.0, "REPLACE")
                rebound += 1

    me.update()
    print(
        f"[BRIDGE FIX] Trimmed {len(del_faces)} armpit air-bridge faces; rebound {rebound} torso belt verts cleanly to Spine1"
    )


# ---------------------------------------------------------------------------
# Build Custom 3D Couture Hardware & Ornaments for C.C. Straitjacket
# ---------------------------------------------------------------------------


def build_straitjacket_ornaments(
    arm_obj: bpy.types.Object,
    body_obj: bpy.types.Object,
    hair_obj: bpy.types.Object,
) -> bpy.types.Object:
    ob = cm.OrnamentBuilder("CCS_MasterOrnaments", arm_obj, [body_obj, hair_obj])

    def snap_ray(
        origin: tuple[float, float, float], direction: tuple[float, float, float], host_idx: int = 0
    ):
        res = ob.raycast_surface(Vector(origin), Vector(direction), host_idx=host_idx)
        if res is not None:
            return res
        return ob.snap_to_surface(Vector(origin), host_idx=host_idx)

    # 1. Royal Collar Clasp & Crimson Code Geass Bird-Wing Medallion on front center of navy high collar!
    loc, nrm = snap_ray((0.0, -0.35, 1.935), (0.0, 1.0, 0.0))
    ob.add_geass_medallion(
        loc,
        nrm,
        Vector((0, 0, 1)),
        rx=0.020,
        ry=0.022,
        depth=0.0055,
        rim_uv=cm.UV_SILVER,
        emblem_uv=cm.UV_GEASS,
        override_bone="Bip001_Spine1",
    )
    # Delicate silver collar upper-rim trim piping!
    collar_pts = []
    for k in range(28):
        ang = (k / 28.0) * 2.0 * math.pi
        orig = Vector((math.sin(ang) * 0.25, -0.075 - math.cos(ang) * 0.25, 1.968))
        d = Vector((-math.sin(ang), math.cos(ang), 0.0))
        res = ob.raycast_surface(orig, d, host_idx=0, max_dist=0.35)
        if res is not None:
            collar_pts.append(res[0] + res[1] * 0.0025)
    if len(collar_pts) >= 16:
        ob.add_contour_tube(
            collar_pts,
            radius=0.0026,
            segments=8,
            closed=True,
            uv_region=cm.UV_SILVER,
            override_bone="Bip001_Spine1",
        )

    # 2. 3D Sculpted Metallic Buckles & Rivet Keepers on Front & Back of Chest Harness Belt!
    c_loc, c_nrm = snap_ray((0.0, -0.45, 1.662), (0.0, 1.0, 0.0))
    ob.add_beveled_buckle(
        c_loc,
        c_nrm,
        Vector((0, 0, 1)),
        width=0.046,
        height=0.036,
        depth=0.0075,
        bar=0.0052,
        frame_uv=cm.UV_SILVER,
        accent_uv=cm.UV_GOLD,
        with_rivets=True,
        override_bone="Bip001_Spine1",
    )
    for sgn in (-1.0, 1.0):
        sl, sn = snap_ray((sgn * 0.088, -0.42, 1.662), (-sgn * 0.28, 1.0, 0.0))
        ob.add_beveled_box(
            Matrix.Translation(sl + sn * 0.0035) @ ob._frame_from_normal(sn, Vector((0, 0, 1))),
            0.015,
            0.040,
            0.007,
            0.0018,
            cm.UV_SILVER,
            override_bone="Bip001_Spine1",
        )
        for ry in (-0.012, 0.012):
            ob.add_rivet(
                sl + sn * 0.007 + Vector((0, 0, ry)),
                sn,
                radius=0.0028,
                height=0.0022,
                uv_region=cm.UV_GOLD,
                override_bone="Bip001_Spine1",
            )
    # Back chest harness buckle (so back-view gameplay camera looks rich & metallic too!)
    bc_loc, bc_nrm = snap_ray((0.0, 0.25, 1.662), (0.0, -1.0, 0.0))
    ob.add_beveled_buckle(
        bc_loc,
        bc_nrm,
        Vector((0, 0, 1)),
        width=0.044,
        height=0.034,
        depth=0.007,
        bar=0.005,
        frame_uv=cm.UV_SILVER,
        accent_uv=cm.UV_GOLD,
        with_rivets=True,
        override_bone="Bip001_Spine1",
    )

    # 3. Clean Independent 3D Sculpted Upper-Arm Leather Restraint Cuffs + Silver Buckles (NO armpit stretching!)
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        b_ua = arm_obj.matrix_world @ arm_obj.data.bones[f"Bip001_{side}_UpperArm"].head_local
        b_fa = arm_obj.matrix_world @ arm_obj.data.bones[f"Bip001_{side}_Forearm"].head_local
        arm_ax = (b_fa - b_ua).normalized()
        cuff_ctr = b_ua.lerp(b_fa, 0.62)
        bn_arm = f"Bip001_{side}UpArmTwist1"
        # Sample exact arm circumference via radial raycasts to fit cuff skin-tight!
        up = Vector((0, 0, 1))
        u_dir = arm_ax.cross(up).normalized()
        v_dir = arm_ax.cross(u_dir).normalized()
        cuff_pts = []
        for k in range(24):
            ang = (k / 24.0) * 2.0 * math.pi
            rdir = (u_dir * math.cos(ang) + v_dir * math.sin(ang)).normalized()
            res = ob.raycast_surface(cuff_ctr + rdir * 0.22, -rdir, host_idx=0, max_dist=0.25)
            if res is not None:
                cuff_pts.append(res[0] + res[1] * 0.003)
        if len(cuff_pts) >= 14:
            # Sculpted stitched navy leather band + silver metallic edge piping!
            ob.add_contour_tube(
                cuff_pts,
                radius=0.0095,
                segments=10,
                closed=True,
                uv_region=cm.UV_LEATHER,
                override_bone=bn_arm,
            )
            for off_ax in (-0.011, 0.011):
                pipe_pts = [p + arm_ax * off_ax for p in cuff_pts]
                ob.add_contour_tube(
                    pipe_pts,
                    radius=0.0022,
                    segments=6,
                    closed=True,
                    uv_region=cm.UV_SILVER,
                    override_bone=bn_arm,
                )
            # Outer-facing beveled metallic buckle on each upper-arm cuff!
            out_dir = Vector((sgn * 0.6, -0.5, 0.6)).normalized()
            res_b = ob.raycast_surface(cuff_ctr + out_dir * 0.22, -out_dir, host_idx=0, max_dist=0.25)
            if res_b is not None:
                ob.add_beveled_buckle(
                    res_b[0] + res_b[1] * 0.009,
                    res_b[1],
                    arm_ax,
                    width=0.032,
                    height=0.028,
                    depth=0.0065,
                    bar=0.0042,
                    frame_uv=cm.UV_SILVER,
                    accent_uv=cm.UV_GOLD,
                    with_rivets=True,
                    override_bone=bn_arm,
                )

    # 4. 3D Sculpted Bell-Sleeve Cuff Buckles positioned flush onto the navy cuff straps!
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        for y_orig, y_dir in ((-0.45, 1.0), (0.35, -1.0)):
            res = ob.raycast_surface(
                Vector((sgn * 0.635, y_orig, 1.185)), Vector((-sgn * 0.15, y_dir, 0.12)), host_idx=0
            )
            if res is not None:
                ob.add_beveled_buckle(
                    res[0],
                    res[1],
                    Vector((sgn * 0.65, 0.0, -0.75)),
                    width=0.036,
                    height=0.028,
                    depth=0.0065,
                    bar=0.0045,
                    frame_uv=cm.UV_SILVER,
                    accent_uv=cm.UV_GOLD,
                    with_rivets=True,
                )

    # 5. 3D Sculpted Thigh Harness Buckles & Rivets (front & outer side of both thighs!)
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        tl, tn = snap_ray((sgn * 0.115, -0.40, 1.125), (0.0, 1.0, 0.0))
        ob.add_beveled_buckle(
            tl,
            tn,
            Vector((0, 0, 1)),
            width=0.038,
            height=0.030,
            depth=0.0065,
            bar=0.0045,
            frame_uv=cm.UV_SILVER,
            accent_uv=cm.UV_GOLD,
            with_rivets=True,
        )
        # Outer-side silver strap keeper + gold rivet
        ol, on = snap_ray((sgn * 0.35, -0.10, 1.125), (-sgn, 0.0, 0.0))
        ob.add_beveled_box(
            Matrix.Translation(ol + on * 0.003) @ ob._frame_from_normal(on, Vector((0, 0, 1))),
            0.014,
            0.032,
            0.006,
            0.0015,
            cm.UV_SILVER,
        )
        ob.add_rivet(ol + on * 0.006, on, radius=0.0028, height=0.0022, uv_region=cm.UV_GOLD)

    # 6. 3D Machined Metallic Zipper Sliders & Teardrop Pulls at Apex of Both Split Trouser Legs!
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        zl, zn = snap_ray((sgn * 0.102, -0.35, 0.725), (0.0, 1.0, 0.0))
        ob.add_zipper_pull(zl, zn, Vector((0, 0, -1)), scale=1.15, body_uv=cm.UV_SILVER, pull_uv=cm.UV_GOLD)
        # Sculpted silver heel accent plate on back of each tailored white heeled boot!
        hl, hn = snap_ray((sgn * 0.082, 0.25, 0.145), (0.0, -1.0, 0.0))
        ob.add_diamond_crest(
            hl,
            hn,
            Vector((0, 0, 1)),
            w=0.018,
            h=0.034,
            depth=0.0045,
            uv_outer=cm.UV_SILVER,
            uv_inner=cm.UV_GOLD,
            override_bone=f"Bip001_{side}_Foot",
        )

    # 7. Delicate Code Geass Twin-Bar Gold & Crimson Enamel Hairpin on Left Temple Hair Lock!
    hres = ob.raycast_surface(Vector((0.26, -0.28, 2.092)), Vector((-0.72, 0.65, -0.05)), host_idx=1)
    if hres is not None:
        ob.add_geass_hairpin(
            hres[0], hres[1], Vector((-0.18, -0.15, 0.96)), scale=1.05, override_bone="Bip001_Head"
        )

    return ob.finalize_object("CCS_OrnamentMat")


# ---------------------------------------------------------------------------
# Couture 2K Texture Synthesis for C.C. Straitjacket (qm3 + Cycles AO + Micro-Weave!)
# ---------------------------------------------------------------------------


def prepare_straitjacket_textures(ao_maps: dict[str, np.ndarray]) -> dict[str, dict]:
    if TEX_DIR.exists():
        shutil.rmtree(TEX_DIR)
    TEX_DIR.mkdir(parents=True, exist_ok=True)
    raw_manifest: dict[str, tuple[Path, bool]] = {}

    # 1. Shared Masterwork Head / Face / Eyes / Hair / Skin
    raw_manifest.update(
        cm.author_shared_cc_head_textures(
            TEX_DIR,
            prefix="CCS3",
            ao_face=ao_maps.get("face"),
            ao_hair=ao_maps.get("hair"),
            ao_skin=ao_maps.get("skin"),
        )
    )

    # 2. Shared 3D Ornament Atlas (with deep navy-blue stitched leather for Zone 3)
    raw_manifest.update(
        cm.generate_ornament_atlas(
            TEX_DIR,
            prefix="CCS3",
            leather_rgb=(0.09, 0.12, 0.24),
        )
    )

    # 3. Couture 2K White Straitjacket Suit (qm3_body_* + satin-twill weave + pebbled leather + Cycles AO!)
    S = 2048
    bd = cm.load_rgba_np(cm.UPSCALE_DIR / "qm3_body_d_2x.png", size=(S, S))
    bn = cm.load_rgba_np(cm.UPSCALE_DIR / "qm3_body_n_2x.png", size=(S, S))
    bm = cm.load_rgba_np(cm.UPSCALE_DIR / "qm3_body_m_2x.png", size=(S, S))[:, :, 0]
    bna = cm.load_rgba_np(cm.UPSCALE_DIR / "qm3_body_na_2x.png", size=(S, S))[:, :, 0]
    bns = cm.load_rgba_np(cm.UPSCALE_DIR / "qm3_body_ns_2x.png", size=(S, S))[:, :, 0]

    rgb = bd[:, :, :3].copy()
    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    chroma = np.max(rgb, axis=2) - np.min(rgb, axis=2)

    # Classify surface materials from Quantum Maki's real masks & color!
    is_metal = (bm > 0.45) | ((bna > 0.5) & (luma > 0.35) & (luma < 0.72) & (chroma < 0.08))
    is_navy_leather = (rgb[:, :, 2] > rgb[:, :, 0] + 0.08) & (luma < 0.32) & (~is_metal)
    is_white_cloth = (luma > 0.52) & (chroma < 0.14) & (~is_metal) & (~is_navy_leather)

    # Synthesize high-frequency couture micro-textures (satin twill weave + pebbled leather + subtle silver seam contrast)
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / float(S)
    # Fine diagonal haute-couture twill weave (~340 threads across UV)
    twill = (np.sin((xx + yy) * 1950.0) * 0.65 + np.sin((xx - yy) * 1950.0) * 0.35) * 0.5
    # Fine pebbled leather grain for navy restraint straps
    pebble = (
        np.sin(xx * 1400.0 + np.cos(yy * 1100.0) * 1.4) * np.cos(yy * 1400.0 + np.sin(xx * 1050.0) * 1.4)
    ) * 0.5
    # Subtle brushed steel streaks for metallic zippers & buckles
    brushed = np.sin(yy * 1600.0) * 0.5

    # Refine Albedo:
    # - Crisp cool-pearl couture white (prevents HDR blowout while making folds & seams pop!)
    rgb[is_white_cloth, 0] *= 0.87
    rgb[is_white_cloth, 1] *= 0.88
    rgb[is_white_cloth, 2] *= 0.92
    # - Rich midnight-sapphire leather straps with subtle micro-grain depth
    rgb[is_navy_leather, 0] = np.clip(
        rgb[is_navy_leather, 0] * 0.92 + 0.015 * pebble[is_navy_leather], 0.02, 0.35
    )
    rgb[is_navy_leather, 1] = np.clip(
        rgb[is_navy_leather, 1] * 0.96 + 0.015 * pebble[is_navy_leather], 0.04, 0.42
    )
    rgb[is_navy_leather, 2] = np.clip(
        rgb[is_navy_leather, 2] * 1.12 + 0.020 * pebble[is_navy_leather], 0.08, 0.55
    )
    # - Gleaming platinum-silver sheen on metallic buckles & zippers
    rgb[is_metal, 0] = np.clip(rgb[is_metal, 0] * 1.06 + 0.03 * brushed[is_metal], 0.45, 0.88)
    rgb[is_metal, 1] = np.clip(rgb[is_metal, 1] * 1.08 + 0.03 * brushed[is_metal], 0.48, 0.90)
    rgb[is_metal, 2] = np.clip(rgb[is_metal, 2] * 1.14 + 0.03 * brushed[is_metal], 0.52, 0.94)

    # Multiply Cycles-baked real High-Poly + 3D-Ornament Ambient Occlusion (cool slate-blue anime shadow!)
    if "body" in ao_maps:
        ao_b = np.sqrt(
            np.clip(cm.box_blur_2d(cm.resize_gray_np(ao_maps["body"], (S, S)), radius=2), 0.0, 1.0)
        )
        # Airy sculptural cool-slate shadow in sleeve interiors, under-collar, strap crevices & leg slits!
        rgb[:, :, 0] *= 0.80 + 0.20 * ao_b
        rgb[:, :, 1] *= 0.82 + 0.18 * ao_b
        rgb[:, :, 2] *= 0.87 + 0.13 * ao_b

    rgb = np.clip(rgb, 0.0, 0.88)
    body_d_arr = np.ones((S, S, 4), dtype=np.float32)
    body_d_arr[:, :, :3] = rgb

    # Balanced EmissiveMap: 0.45x on white cloth (crisp, controlled emission), 0.55x on straps/metal
    em_scale = np.where(is_white_cloth, 0.44, np.where(is_metal, 0.56, 0.50)).astype(np.float32)
    body_e_arr = np.ones((S, S, 4), dtype=np.float32)
    body_e_arr[:, :, :3] = rgb * em_scale[:, :, None]

    # Pack Studio Normal Map (boost base fold normal 1.25x + inject twill weave + leather pebble + brushed steel!)
    nrm_arr = np.ones((S, S, 4), dtype=np.float32)
    nx_b = (bn[:, :, 0] * 2.0 - 1.0) * 1.25
    ny_b = (bn[:, :, 1] * 2.0 - 1.0) * 1.25
    nrm_arr[:, :, 0] = np.clip(nx_b * 0.5 + 0.5, 0.04, 0.96)
    nrm_arr[:, :, 1] = np.clip(ny_b * 0.5 + 0.5, 0.04, 0.96)

    micro_h = (
        np.where(is_white_cloth, twill * 0.14, 0.0)
        + np.where(is_navy_leather, pebble * 0.32, 0.0)
        + np.where(is_metal, brushed * 0.12, 0.0)
    ).astype(np.float32)
    dnx, dny = cm.height_to_normal_xy(micro_h, strength=1.15)
    nrm_arr = cm.blend_normal_xy(nrm_arr, dnx, dny, 1.0)

    # Pack Smoothness in B channel: cloth satin (0.24..0.38), leather (0.48), metal buckles/zippers (0.78)!
    smooth_base = np.clip(0.22 + 0.24 * bns, 0.20, 0.42)
    smooth_b = np.where(is_metal, 0.78, np.where(is_navy_leather, 0.48, smooth_base)).astype(np.float32)
    nrm_arr[:, :, 2] = smooth_b

    # Pack Real Metallic Map (0.85 on buckles/zippers/rivets, 0.05 on leather, 0.0 on white cloth)
    met_val = np.where(is_metal, 0.85, np.where(is_navy_leather, 0.05, 0.0)).astype(np.float32)
    met_arr = np.ones((S, S, 4), dtype=np.float32)
    met_arr[:, :, 0] = met_val
    met_arr[:, :, 1] = met_val
    met_arr[:, :, 2] = met_val

    raw_manifest["CCS3_Body_D"] = (cm.save_rgba_np(body_d_arr, TEX_DIR / "CCS3_Body_D.png"), True)
    raw_manifest["CCS3_Body_E"] = (cm.save_rgba_np(body_e_arr, TEX_DIR / "CCS3_Body_E.png"), True)
    raw_manifest["CCS3_Body_N"] = (cm.save_rgba_np(nrm_arr, TEX_DIR / "CCS3_Body_N.png"), False)
    raw_manifest["CCS3_Body_M"] = (cm.save_rgba_np(met_arr, TEX_DIR / "CCS3_Body_M.png"), False)

    manifest = {k: {"png": str(p), "srgb": srgb} for k, (p, srgb) in raw_manifest.items()}
    (EXPORT_DIR / "textures.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[TEXTURES CCS3] Prepared {len(manifest)} 2K masterwork textures")
    return manifest


def make_wuwa_mat(name: str, role: str, alb: str, em: str, nrm: str, met: str, mask: str) -> dict:
    spec = bec.make_wuwa_material_spec(name, role, alb, nrm, met, mask, "CCS3_White_Lin", "CCS3_White_sRGB")
    for tx in spec["textures"]:
        if tx["type"] == "C_AMSN__Glow_snp_Texture2D_1_EmissiveMap":
            tx["path"] = f"{em}.tif"
    return spec


def resolve_material(obj_name: str, mat_name: str) -> tuple[dict, bool]:
    nl = obj_name.lower()
    if "face01" in nl:
        return make_wuwa_mat(
            "CCS3_Face",
            "face",
            "CCS3_Face_D",
            "CCS3_Face_E",
            "CCS3_FlatSkin_N",
            "CCS3_Zero_M",
            "CCS3_Face_SDF_Lin",
        ), True
    if "eye00" in nl:
        return make_wuwa_mat(
            "CCS3_Eye",
            "eye",
            "CCS3_Eye_D",
            "CCS3_Eye_E",
            "CCS3_FlatSkin_N",
            "CCS3_Zero_M",
            "CCS3_White_Lin",
        ), True
    if "hair01" in nl:
        return make_wuwa_mat(
            "CCS3_Hair",
            "hair",
            "CCS3_Hair_D",
            "CCS3_Hair_E",
            "CCS3_Hair_N",
            "CCS3_Zero_M",
            "CCS3_HairMask_Lin",
        ), False
    if "body00" in nl:
        return make_wuwa_mat(
            "CCS3_Skin",
            "skin",
            "CCS3_Skin_D",
            "CCS3_Skin_E",
            "CCS3_FlatSkin_N",
            "CCS3_Zero_M",
            "CCS3_White_Lin",
        ), True
    if "ornament" in nl:
        return make_wuwa_mat(
            "CCS3_Ornament",
            "ornament",
            "CCS3_Orn_D",
            "CCS3_Orn_E",
            "CCS3_Orn_N",
            "CCS3_Orn_M",
            "CCS3_White_Lin",
        ), False
    if "body01" in nl:
        return make_wuwa_mat(
            "CCS3_Suit",
            "coat",
            "CCS3_Body_D",
            "CCS3_Body_E",
            "CCS3_Body_N",
            "CCS3_Body_M",
            "CCS3_White_Lin",
        ), False
    raise ValueError(f"Unexpected mesh: {obj_name} / {mat_name}")


def part_override(obj_name: str, mat_name: str) -> str | None:
    nl = obj_name.lower()
    if any(k in nl for k in ("face01", "eye00", "hair01")):
        return "hd"
    return None


# ---------------------------------------------------------------------------
# Custom Slender-Fitted PhysBone Physics for C.C. Straitjacket (97 nodes!)
# ---------------------------------------------------------------------------


def _quat_from_y_to(vec: list[float]) -> list[float]:
    d = core.vnorm(vec, (0.0, 1.0, 0.0))
    dot = d[1]
    if dot > 0.999999:
        return [0.0, 0.0, 0.0, 1.0]
    if dot < -0.999999:
        return [1.0, 0.0, 0.0, 0.0]
    return core.qnorm([d[2], 0.0, -d[0], 1.0 + dot])


def build_ccs3_physbone(target_bones: list[dict], secondary_bones: list[dict]) -> dict:
    by_name = {b["name"]: b for b in target_bones}
    idx_to_name = [b["name"] for b in target_bones]

    def wp(nm: str) -> list[float]:
        return by_name[nm]["world_pos"]

    def to_local(bone_name: str, world_pt: list[float]) -> list[float]:
        b = by_name[bone_name]
        return core.qrot(core.qconj(b["world_rot"]), core.vsub(world_pt, b["world_pos"]))

    def make_capsule(cname: str, bone_name: str, wp_a: list[float], wp_b: list[float], rad: float) -> dict:
        la = to_local(bone_name, wp_a)
        lb = to_local(bone_name, wp_b)
        center = [0.5 * (la[k] + lb[k]) for k in range(3)]
        axis = core.vsub(lb, la)
        seg_len = core.vlen(axis)
        rot = _quat_from_y_to(axis) if seg_len > 1e-5 else [0.0, 0.0, 0.0, 1.0]
        return {
            "name": cname,
            "bone": bone_name,
            "shapeType": 1,
            "position": center,
            "rotation": rot,
            "radius": round(rad, 5),
            "height": round(seg_len + 2.0 * rad, 5),
            "insideBounds": False,
            "bonesAsSpheres": False,
        }

    colliders: list[dict] = []
    h = wp("Head")
    colliders.append(
        make_capsule(
            "PB_Head", "Head", [h[0], h[1] + 0.045, h[2] - 0.010], [h[0], h[1] + 0.105, h[2] + 0.002], 0.070
        )
    )
    colliders.append(make_capsule("PB_Neck", "Neck", wp("Neck"), wp("Head"), 0.036))

    s2, s1 = wp("Spine2"), wp("Spine1")
    la, ra = wp("L_UpperArm"), wp("R_UpperArm")
    cy = 0.5 * (s2[1] + la[1])
    cz_chest = 0.5 * (s2[2] + la[2]) - 0.022
    half_w = max(0.04, min(0.085, abs(la[0] - ra[0]) * 0.30))
    colliders.append(
        make_capsule("PB_Chest", "Spine2", [half_w, cy, cz_chest], [-half_w, cy, cz_chest], 0.062)
    )
    colliders.append(
        make_capsule(
            "PB_Spine", "Spine1", [s1[0], s1[1], s1[2] - 0.014], [s2[0], s2[1], s2[2] - 0.014], 0.054
        )
    )

    pv, lt, rt = wp("Pelvis"), wp("L_Thigh"), wp("R_Thigh")
    colliders.append(
        make_capsule(
            "PB_Pelvis",
            "Pelvis",
            [lt[0] * 0.55, pv[1] - 0.020, pv[2] - 0.010],
            [rt[0] * 0.55, pv[1] - 0.020, pv[2] - 0.010],
            0.056,
        )
    )

    for side in ("L", "R"):
        ua, fa, ha = wp(f"{side}_UpperArm"), wp(f"{side}_Forearm"), wp(f"{side}_Hand")
        colliders.append(make_capsule(f"PB_{side}_UpperArm", f"{side}_UpperArm", ua, fa, 0.034))
        colliders.append(make_capsule(f"PB_{side}_Forearm", f"{side}_Forearm", fa, ha, 0.034))
        h_dir = core.vnorm(core.vsub(ha, fa), (0.0, -1.0, 0.0))
        h_tip = [ha[k] + h_dir[k] * 0.07 for k in range(3)]
        colliders.append(make_capsule(f"PB_{side}_Hand", f"{side}_Hand", ha, h_tip, 0.030))

        th, ca, fo, to = wp(f"{side}_Thigh"), wp(f"{side}_Calf"), wp(f"{side}_Foot"), wp(f"{side}_Toe0")
        th_mid = [0.5 * (th[k] + ca[k]) for k in range(3)]
        colliders.append(make_capsule(f"PB_{side}_Thigh0", f"{side}_Thigh", th, th_mid, 0.058))
        colliders.append(make_capsule(f"PB_{side}_Thigh1", f"{side}_Thigh", th_mid, ca, 0.048))
        colliders.append(make_capsule(f"PB_{side}_Calf", f"{side}_Calf", ca, fo, 0.040))
        colliders.append(make_capsule(f"PB_{side}_Foot", f"{side}_Foot", fo, to, 0.036))

    valid_c = {c["name"] for c in colliders}

    sec_names = [sb["name"] for sb in secondary_bones if sb["name"] in by_name]
    sec_set = set(sec_names)
    sec_group = {sb["name"]: sb["group"] for sb in secondary_bones}
    sec_children: dict[str, list[str]] = {nm: [] for nm in sec_names}
    roots: list[str] = []
    for nm in sec_names:
        p_idx = by_name[nm]["parent"]
        p_nm = idx_to_name[p_idx] if p_idx >= 0 else None
        if p_nm in sec_set:
            sec_children[p_nm].append(nm)
        else:
            roots.append(nm)

    raw_chains: list[tuple[str, list[str]]] = []

    def decompose(start_nm: str):
        cur = start_nm
        chain = [cur]
        while True:
            ch = sec_children[cur]
            if not ch:
                break
            nxt = ch[0]
            for extra in ch[1:]:
                decompose(extra)
            chain.append(nxt)
            cur = nxt
        raw_chains.append((sec_group.get(start_nm, "hair"), chain))

    for r in roots:
        decompose(r)

    def lerp(a: float, b: float, t: float) -> float:
        return a + (b - a) * t

    chains_out = []
    for ci, (grp, chain) in enumerate(raw_chains):
        n_len = len(chain)
        r0 = chain[0]
        # Determine side by root bone world X (+X = Left in NR!)
        rx = by_name[r0]["world_pos"][0]
        side = "L" if rx >= 0.0 else "R"

        if grp == "hair":
            c_colls = ["PB_Head", "PB_Neck", "PB_Chest", "PB_Spine", "PB_L_UpperArm", "PB_R_UpperArm"]
            iters, imm_v = 4, 0.95
        elif grp == "side_hair":
            c_colls = ["PB_Head", "PB_Neck", "PB_Chest", "PB_Spine", "PB_L_UpperArm", "PB_R_UpperArm"]
            iters, imm_v = 4, 0.94
        elif grp == "bangs":
            c_colls = ["PB_Head", "PB_Neck"]
            iters, imm_v = 3, 0.78
        elif grp == "sleeve":
            c_colls = [f"PB_{side}_Forearm", f"PB_{side}_Hand"]
            iters, imm_v = 4, 0.88
        elif grp == "pant_cuff":
            c_colls = [f"PB_{side}_Calf", f"PB_{side}_Foot"]
            iters, imm_v = 4, 0.90
        else:  # strap
            c_colls = [f"PB_{side}_Thigh0", f"PB_{side}_Thigh1", "PB_Pelvis"]
            iters, imm_v = 3, 0.86

        c_colls = [c for c in c_colls if c in valid_c]
        nodes_out = []
        for j, bname in enumerate(chain):
            child_nm = chain[j + 1] if (j + 1 < n_len) else None
            b = by_name[bname]
            if child_nm is not None:
                vec_world = core.vsub(by_name[child_nm]["world_pos"], b["world_pos"])
            else:
                p_idx = b["parent"]
                d_w = (
                    core.vsub(b["world_pos"], target_bones[p_idx]["world_pos"])
                    if p_idx >= 0
                    else [0.0, -0.04, 0.0]
                )
                vec_world = [c * 0.055 for c in core.vnorm(d_w, (0.0, -1.0, 0.0))]
            vec_local = core.qrot(core.qconj(b["world_rot"]), vec_world)
            if core.vlen(vec_local) < 1e-5:
                vec_local = core.qrot(core.qconj(b["world_rot"]), [0.0, -0.04, 0.0])

            frac = j / max(1, n_len - 1) if n_len > 1 else 0.0
            down_bias = 0.0
            if grp == "hair":
                pull, spring, stiff, grav, imm, rad = (
                    lerp(0.22, 0.09, frac),
                    0.36,
                    lerp(0.08, 0.03, frac),
                    lerp(0.14, 0.28, frac),
                    0.82,
                    lerp(0.009, 0.011, frac),
                )
                ma = [lerp(24.0, 42.0, frac), lerp(30.0, 50.0, frac)]
                down_bias = 0.25
            elif grp == "side_hair":
                pull, spring, stiff, grav, imm, rad = (
                    lerp(0.42, 0.22, frac),
                    0.34,
                    lerp(0.16, 0.07, frac),
                    lerp(0.10, 0.18, frac),
                    0.90,
                    0.009,
                )
                ma = [lerp(10.0, 18.0, frac), lerp(14.0, 22.0, frac)]
                down_bias = 0.12
            elif grp == "bangs":
                pull, spring, stiff, grav, imm, rad = (
                    lerp(0.46, 0.32, frac),
                    0.32,
                    lerp(0.14, 0.08, frac),
                    lerp(0.02, 0.05, frac),
                    0.88,
                    0.006,
                )
                ma = [lerp(7.0, 13.0, frac), lerp(9.0, 16.0, frac)]
            elif grp == "sleeve":
                # Tailored firm bell-sleeve cuffs: hold crisp couture trumpet form with subtle arm-swing flow!
                pull, spring, stiff, grav, imm, rad = (
                    lerp(0.56, 0.34, frac),
                    0.32,
                    lerp(0.24, 0.12, frac),
                    lerp(0.04, 0.10, frac),
                    0.88,
                    0.008,
                )
                ma = [lerp(10.0, 18.0, frac), lerp(14.0, 24.0, frac)]
            elif grp == "pant_cuff":
                pull, spring, stiff, grav, imm, rad = (
                    lerp(0.52, 0.30, frac),
                    0.30,
                    lerp(0.22, 0.10, frac),
                    lerp(0.08, 0.16, frac),
                    0.86,
                    0.008,
                )
                ma = [lerp(12.0, 22.0, frac), lerp(16.0, 26.0, frac)]
            else:  # strap
                pull, spring, stiff, grav, imm, rad = (
                    lerp(0.36, 0.20, frac),
                    0.34,
                    lerp(0.14, 0.06, frac),
                    lerp(0.16, 0.26, frac),
                    0.84,
                    0.007,
                )
                ma = [lerp(18.0, 28.0, frac), lerp(22.0, 34.0, frac)]

            if down_bias > 0.0 and core.vlen(vec_world) > 1e-5:
                vw_n = core.vnorm(vec_world, (0.0, -1.0, 0.0))
                blended = core.vnorm(
                    [
                        vw_n[0] * (1 - down_bias),
                        vw_n[1] * (1 - down_bias) - down_bias,
                        vw_n[2] * (1 - down_bias),
                    ],
                    (0.0, -1.0, 0.0),
                )
                lx, ly = core._ortho_basis_from_y(core.qrot(core.qconj(b["world_rot"]), blended))
            else:
                lx, ly = core._ortho_basis_from_y(vec_local)

            nodes_out.append(
                {
                    "bone": bname,
                    "child": child_nm,
                    "vector": vec_local,
                    "pull": round(pull, 4),
                    "spring": round(spring, 4),
                    "stiffness": round(stiff, 4),
                    "gravity": round(grav, 4),
                    "gravityFalloff": 0.0,
                    "immobile": round(imm, 4),
                    "radiusBegin": round(rad, 4),
                    "radiusEnd": round(rad, 4),
                    "maxAngle": [round(ma[0], 2), round(ma[1], 2)],
                    "limitAxisX": lx,
                    "limitAxisY": ly,
                    "maxStretch": 0.0,
                    "maxSquish": 0.0,
                    "stretchMotion": 0.0,
                    "boneRatio": round(frac, 4),
                    "transformRatio": round(frac, 4),
                }
            )

        chains_out.append(
            {
                "name": f"{grp}_{ci:02d}_{chain[0]}",
                "version": 1,
                "integrationType": 1,
                "immobileType": 1,
                "isAnimated": False,
                "limitType": 1,
                "collisionIterations": iters,
                "immobileVertical": imm_v,
                "colliders": c_colls,
                "nodes": nodes_out,
            }
        )

    return {
        "engine": "native-physbone-v1",
        "schema": "EldenNR.NativePhysBone.v1",
        "sourceScale": 1.0,
        "originJumpContinuity": 10.0,
        "chains": chains_out,
        "colliders": colliders,
        "constraints": [],
    }


# ---------------------------------------------------------------------------
# Main Masterwork Pipeline
# ---------------------------------------------------------------------------


def main():
    print(f"=== MASTER BUILD: {PROFILE_NAME} (Quantum Maki 354_3 + High-Poly 3D Hardware + Cycles AO) ===")
    bpy.ops.wm.read_homefile(use_empty=True)
    bpy.ops.wm.collada_import(filepath=str(DAE_PATH))

    arm_obj = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    # Active meshes: skip eye01Mesh (dark overlay in Collada; eye00Mesh carries eye01_d_o golden irises!)
    raw_meshes = [o for o in bpy.data.objects if o.type == "MESH" and "eye01mesh" not in o.name.lower()]
    cm.fix_negative_v_uvs(raw_meshes)

    body_obj = next(o for o in raw_meshes if "body01" in o.name.lower())
    skin_obj = next(o for o in raw_meshes if "body00" in o.name.lower())
    face_obj = next(o for o in raw_meshes if "face01" in o.name.lower())
    eye_obj = next(o for o in raw_meshes if "eye00" in o.name.lower())
    hair_obj = next(o for o in raw_meshes if "hair01" in o.name.lower())

    # 1. Surgical Arm-to-Torso Air-Bridge Strap Cleanup (zero armpit stretching in combat!)
    clean_arm_chest_bridge_straps(body_obj)

    # 2. High-Poly Catmull-Clark Remodeling across ALL character meshes + Sculpted Waist-Length Hair!
    print("[SUBSURF] Applying crease-protected Catmull-Clark Level 1 across body/face/skin/eyes/hair...")
    for o, c_ang, c_val in [
        (body_obj, 42.0, 0.78),
        (skin_obj, 52.0, 0.60),
        (face_obj, 58.0, 0.55),
        (eye_obj, 65.0, 0.40),
    ]:
        nv, nt = cm.subdivide_smooth_mesh(
            o, levels=1, crease_angle_deg=c_ang, protect_boundary=True, crease_val=c_val
        )
        print(f"  {o.name:28s} -> v={nv:6d}, t={nt:6d}")

    cm.sculpt_graceful_hair(hair_obj, extra_length_qm=0.105)

    # Smooth joint-transition skin weights on shoulders, elbows, hips, and knees for organic motion!
    cm.smooth_joint_weights(
        body_obj,
        {
            "Bip001_L_Clavicle",
            "Bip001_R_Clavicle",
            "Bip001_LUpArmTwist",
            "Bip001_LUpArmTwist1",
            "Bip001_RUpArmTwist",
            "Bip001_RUpArmTwist1",
            "Bip001_L_ForeTwist",
            "Bip001_R_ForeTwist",
            "Bip001_L_Thigh",
            "Bip001_R_Thigh",
            "Bip001_L_Calf",
            "Bip001_R_Calf",
        },
        iterations=2,
        factor=0.25,
    )

    # 3. Build Real Sculpted 3D Metallic Hardware & Couture Ornaments!
    orn_obj = build_straitjacket_ornaments(arm_obj, body_obj, hair_obj)
    mesh_objs = [body_obj, skin_obj, face_obj, eye_obj, hair_obj, orn_obj]

    # 4. Bake Real Blender Cycles Raytraced Ambient Occlusion (re-bake body AO for updated ornaments; reuse hair/face/skin!)
    AO_DIR.mkdir(parents=True, exist_ok=True)
    ao_maps = {
        "body": cm.bake_cycles_ao(
            mesh_objs,
            body_obj,
            AO_DIR / "ccs3_ao_body.png",
            size=1024,
            samples=20,
            ao_distance=0.22,
            use_cache=False,
        ),
        "hair": cm.bake_cycles_ao(
            mesh_objs,
            hair_obj,
            AO_DIR / "ccs3_ao_hair.png",
            size=1024,
            samples=16,
            ao_distance=0.18,
            use_cache=True,
        ),
        "face": cm.bake_cycles_ao(
            mesh_objs,
            face_obj,
            AO_DIR / "ccs3_ao_face.png",
            size=1024,
            samples=20,
            ao_distance=0.14,
            use_cache=True,
        ),
        "skin": cm.bake_cycles_ao(
            mesh_objs,
            skin_obj,
            AO_DIR / "ccs3_ao_skin.png",
            size=512,
            samples=16,
            ao_distance=0.16,
            use_cache=True,
        ),
    }

    # 5. Synthesize Full 2K Couture PBR+Toon Texture Suite
    tex_manifest = prepare_straitjacket_textures(ao_maps)
    cm.render_master_showcase(
        mesh_objs, tex_manifest, resolve_material, CHAR_DIR / "preview", "ccs3_master"
    )

    # 6. Compute Grounding & Exact Anime Scale (matching CC_BlackKnight Head Y = 1.525m!)
    all_zs = [(o.matrix_world @ v.co).z for o in mesh_objs for v in o.data.vertices]
    min_z, max_z = min(all_zs), max(all_zs)
    head_z = (arm_obj.matrix_world @ arm_obj.data.bones["Bip001_Head"].head_local).z
    global_scale = TARGET_HEAD_Y / (head_z - min_z)
    z_shift = -min_z * global_scale
    total_h = (max_z - min_z) * global_scale
    height_scale = round(total_h / 1.75, 4)
    print(
        f"[SCALE] scale={global_scale:.5f}, height={total_h:.4f}m, head_y={TARGET_HEAD_Y:.3f}m, height_scale={height_scale}"
    )

    # 7. Build Target Skeleton & PhysBone Config
    bone_map, secondary_bones, skinned_final = bec.remap_and_prune_bones(
        mesh_objs=mesh_objs,
        arm_obj=arm_obj,
        src_to_nr=SRC_TO_NR,
        keep_secondary_fn=classify_354_3_secondary,
        max_secondary_bones=105,
        z_rotate_deg=0.0,
        z_shift=z_shift,
        global_scale=global_scale,
    )
    print(f"[RIG] Secondary={len(secondary_bones)}, unique_skinned={len(skinned_final)}")

    pre_xform = Matrix.Translation((0.0, 0.0, z_shift)) @ Matrix.Scale(global_scale, 4)
    mw_arm = pre_xform @ arm_obj.matrix_world
    char_joint_pos_nr = {}
    for src_bn, nr_bn in SRC_JOINT_POS_MAP.items():
        if src_bn in arm_obj.data.bones:
            char_joint_pos_nr[nr_bn] = bec.bl_to_nr_pos(mw_arm @ arm_obj.data.bones[src_bn].head_local)

    source_bones = core.load_native_source_skeleton()
    target_bones, name_to_idx = core.build_target_skeleton(
        source_bones=source_bones,
        char_joint_pos_nr=char_joint_pos_nr,
        secondary_bones=secondary_bones,
        skinned_bone_names=skinned_final,
        height_scale=height_scale,
    )
    max_skinned_idx = max(name_to_idx[nm] for nm in skinned_final)
    print(f"[SKEL] total_target={len(target_bones)}, max_skinned_idx={max_skinned_idx} (limit<=245)")
    assert max_skinned_idx <= 245, f"max_skinned_idx {max_skinned_idx} > 245!"

    physbone_cfg = build_ccs3_physbone(target_bones, secondary_bones)
    pb_nodes = sum(len(c["nodes"]) for c in physbone_cfg["chains"])
    print(
        f"[PHYSBONE] chains={len(physbone_cfg['chains'])}, nodes={pb_nodes}/512, colliders={len(physbone_cfg['colliders'])}"
    )

    # 8. Export High-Poly 4-Part Geometry & Package + Readback Verify!
    cm.export_four_parts_master(
        mesh_objs=mesh_objs,
        bone_map=bone_map,
        target_bones=target_bones,
        name_to_idx=name_to_idx,
        resolve_material_fn=resolve_material,
        part_override_fn=part_override,
        export_dir=EXPORT_DIR,
        global_scale=global_scale,
        z_shift=z_shift,
    )

    core.package_and_verify_character(
        char_dir=CHAR_DIR,
        char_id=CHAR_ID,
        src_model_id=SRC_MODEL_ID,
        profile_name=PROFILE_NAME,
        target_bones=target_bones,
        source_bones=source_bones,
        physbone_cfg=physbone_cfg,
        body_shape=BODY_SHAPE,
        height_scale=height_scale,
    )

    # Inject 4x native arm/forearm twistDrivers & re-run skin_tool.py check!
    prof_path = DELIVER_DIR / f"{PROFILE_NAME}.json"
    prof_obj = json.loads(prof_path.read_text("utf-8"))
    prof_obj["twistDrivers"] = TWIST_DRIVERS
    prof_path.write_text(json.dumps(prof_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    chk = core.run_cmd(
        [
            str(core.PYTHON_EXE),
            str(core.SKIN_TOOL_PY),
            "check",
            "--zip",
            str(DELIVER_DIR / f"{PROFILE_NAME}.zip"),
            "--profile",
            str(prof_path),
            "--reference",
            str(core.REF_PROFILE_JSON),
            "--readback",
            str(VERIFY_DIR / "rig-report.json"),
        ]
    )
    print("\n=== FINAL SKIN_TOOL CHECK (CC_Straitjacket Masterwork) ===\n" + chk)


if __name__ == "__main__":
    main()
