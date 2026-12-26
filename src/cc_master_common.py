"""Blender mesh, ornament, ambient occlusion and texture helpers for C.C.

Designed for Blender 4.2.23 headless execution.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

import blender_export_common as bec

from paths import UPSCALES as UPSCALE_DIR


def load_rgba_np(path: Path, size: tuple[int, int] | None = None) -> np.ndarray:
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        cp = img.copy()
        if size is not None and (cp.size[0] != size[0] or cp.size[1] != size[1]):
            cp.scale(size[0], size[1])
        w, h = cp.size[0], cp.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        cp.pixels.foreach_get(buf)
        bpy.data.images.remove(cp)
        return buf.reshape((h, w, 4))
    finally:
        bpy.data.images.remove(img)


def save_rgba_np(arr: np.ndarray, out_path: Path) -> Path:
    """Save RGBA float32 [0..1] array verbatim to PNG without double gamma conversion."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    h, w, _ = arr.shape
    img = bpy.data.images.new(name=out_path.stem, width=w, height=h, alpha=True)
    img.colorspace_settings.name = "Non-Color"
    img.pixels.foreach_set(np.clip(arr, 0.0, 1.0).astype(np.float32).ravel())
    img.filepath_raw = str(out_path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return out_path


def box_blur_2d(arr: np.ndarray, radius: int = 2) -> np.ndarray:
    """Fast pure-NumPy separable box blur for soft blush/AO/micro-bump synthesis."""
    if radius <= 0:
        return arr
    k = 2 * radius + 1
    out = arr
    for axis in (0, 1):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (radius, radius)
        p = np.pad(out, pad, mode="edge")
        cs = np.cumsum(p, axis=axis, dtype=np.float64)
        s0 = [slice(None)] * out.ndim
        s1 = [slice(None)] * out.ndim
        s0[axis] = slice(k, None)
        s1[axis] = slice(0, -k)
        # prepend zeros along axis for exact sliding window
        zshape = list(p.shape)
        zshape[axis] = 1
        cs = np.concatenate([np.zeros(zshape, dtype=np.float64), cs], axis=axis)
        s0[axis] = slice(k, None)
        s1[axis] = slice(0, -k)
        out = ((cs[tuple(s0)] - cs[tuple(s1)]) / k).astype(np.float32)
    return out


def height_to_normal_xy(height: np.ndarray, strength: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Compute tangent-space normal perturbation (dNx, dNy) from 2D height field."""
    gx = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
    gy = np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)
    return (-gx * strength).astype(np.float32), (-gy * strength).astype(np.float32)


def blend_normal_xy(
    base_n: np.ndarray, dnx: np.ndarray, dny: np.ndarray, mask: np.ndarray | float = 1.0
) -> np.ndarray:
    """Add high-frequency tangent normal micro-detail cleanly onto [0..1] normal map."""
    out = base_n.copy()
    nx = (out[:, :, 0] * 2.0 - 1.0) + dnx * mask
    ny = (out[:, :, 1] * 2.0 - 1.0) + dny * mask
    # Renormalize safely
    l2 = nx * nx + ny * ny
    scale = np.where(l2 > 0.90, np.sqrt(0.90 / np.maximum(l2, 1e-6)), 1.0)
    out[:, :, 0] = np.clip((nx * scale) * 0.5 + 0.5, 0.02, 0.98)
    out[:, :, 1] = np.clip((ny * scale) * 0.5 + 0.5, 0.02, 0.98)
    return out


# ---------------------------------------------------------------------------
# High-Poly Geometry Remodeling & Weight Hygiene (Blender 4.2)
# ---------------------------------------------------------------------------


def fix_negative_v_uvs(mesh_objs: list[bpy.types.Object]) -> None:
    for obj in mesh_objs:
        for uv_layer in obj.data.uv_layers:
            vs = [l.uv.y for l in uv_layer.data]
            if vs and max(vs) <= 0.05:
                for l in uv_layer.data:
                    l.uv.y += 1.0


def subdivide_smooth_mesh(
    obj: bpy.types.Object,
    levels: int = 1,
    crease_angle_deg: float = 48.0,
    protect_boundary: bool = True,
    crease_val: float = 0.72,
) -> tuple[int, int]:
    """Apply crease-protected Catmull-Clark Subdivision Surface while preserving all UVs & skin weights."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    crease_layer = bm.edges.layers.float.get("crease_edge")
    if crease_layer is None:
        crease_layer = bm.edges.layers.float.new("crease_edge")

    thresh_rad = math.radians(crease_angle_deg)
    uv_layer = bm.loops.layers.uv.active

    for e in bm.edges:
        is_sharp = False
        if protect_boundary and len(e.link_faces) == 1:
            is_sharp = True
        elif len(e.link_faces) == 2:
            if e.calc_face_angle(0.0) >= thresh_rad:
                is_sharp = True
            elif uv_layer is not None:
                # Preserve UV island seams lightly so textures never distort across islands
                f0, f1 = e.link_faces[0], e.link_faces[1]
                uv0 = [l[uv_layer].uv.copy() for l in f0.loops if l.vert in e.verts]
                uv1 = [l[uv_layer].uv.copy() for l in f1.loops if l.vert in e.verts]
                if len(uv0) == 2 and len(uv1) == 2:
                    d_direct = (uv0[0] - uv1[0]).length + (uv0[1] - uv1[1]).length
                    d_swap = (uv0[0] - uv1[1]).length + (uv0[1] - uv1[0]).length
                    if min(d_direct, d_swap) > 0.015:
                        e[crease_layer] = max(e[crease_layer], 0.35)
        if is_sharp:
            e[crease_layer] = max(e[crease_layer], crease_val)

    bm.to_mesh(me)
    bm.free()

    mod = obj.modifiers.new(name="MasterSubsurf", type="SUBSURF")
    mod.subdivision_type = "CATMULL_CLARK"
    mod.levels = levels
    mod.render_levels = levels
    mod.uv_smooth = "PRESERVE_CORNERS"
    mod.boundary_smooth = "PRESERVE_CORNERS"
    mod.use_creases = True

    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    # Move MasterSubsurf before Armature so it applies cleanly on rest-pose mesh with zero warnings
    bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=0)
    bpy.ops.object.modifier_apply(modifier=mod.name)
    obj.select_set(False)

    # Set smooth shading on all faces & recalculate crisp vertex normals
    me = obj.data
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    me.calc_loop_triangles()
    return len(me.vertices), len(me.loop_triangles)


def sculpt_graceful_hair(hair_obj: bpy.types.Object, extra_length_qm: float = 0.105) -> None:
    """Subdivide Quantum Maki C.C. hair (4x smooth density) and gracefully elongate/V-taper
    the blunt lower back curtain into lush waist-length layered Code Geass anime locks!
    Coordinates are in raw Quantum Maki world space (head Z~1.986, hair hem Z~1.411).
    """
    nv, nt = subdivide_smooth_mesh(
        hair_obj, levels=1, crease_angle_deg=60.0, protect_boundary=False, crease_val=0.45
    )

    me = hair_obj.data
    mw = hair_obj.matrix_world
    inv_mw = mw.inverted()
    vgn = [vg.name for vg in hair_obj.vertex_groups]

    # Gently elongate back hair locks below Z=1.66 (QM space), avoiding front bangs (Y < -0.10)
    # Create an organic multi-strand V-taper: center-back longest (-10.5cm), outer sides softer (-5cm),
    # plus subtle multi-frequency wave so tips feel feathery & dimensional instead of straight-cut!
    displaced = 0
    for v in me.vertices:
        wp = mw @ v.co
        # Back & lower side curtains only (behind face plane Y > -0.105 and below shoulder level Z < 1.68)
        if wp.z < 1.68 and wp.y > -0.105:
            t = max(0.0, min(1.0, (1.68 - wp.z) / (1.68 - 1.411)))
            t_smooth = t * t * (3.0 - 2.0 * t)
            # Center V-taper: longest near center X=0, gentler toward outer X=+-0.26
            x_norm = min(1.0, abs(wp.x) / 0.26)
            v_profile = 1.0 - 0.42 * (x_norm * x_norm)
            # Subtle strand-by-strand organic length feathering (eliminates straight horizontal hem!)
            feather = 1.0 + 0.14 * math.sin(wp.x * 48.0 + wp.y * 19.0) + 0.08 * math.cos(wp.x * 91.0)
            dz = -extra_length_qm * t_smooth * v_profile * feather
            # Gentle graceful outward-back sweep at very tips so longer hair drapes cleanly behind shoulders
            dy = +0.018 * (t_smooth**1.4) * (1.0 - 0.5 * x_norm)
            wp_new = Vector((wp.x, wp.y + dy, wp.z + dz))
            v.co = inv_mw @ wp_new
            displaced += 1

    me.update()
    print(
        f"[HAIR MASTERWORK] Subdivided to v={nv}, t={nt}; sculpted graceful V-taper on {displaced} curtain verts"
    )


def smooth_joint_weights(
    obj: bpy.types.Object, target_bones: set[str], iterations: int = 2, factor: float = 0.28
) -> None:
    """Gentle topological weight-smoothing strictly on vertices shared across joint deformation seams."""
    me = obj.data
    vgn = [vg.name for vg in obj.vertex_groups]
    target_gids = {i for i, nm in enumerate(vgn) if nm in target_bones}
    if not target_gids:
        return

    # Build adjacency
    adj: list[list[int]] = [[] for _ in range(len(me.vertices))]
    for e in me.edges:
        a, b = e.vertices[0], e.vertices[1]
        adj[a].append(b)
        adj[b].append(a)

    # Extract dense-ish dict per vertex ONLY for vertices influenced by target joint bones
    v_weights: dict[int, dict[int, float]] = {}
    boundary_verts: set[int] = set()
    for v in me.vertices:
        gmap = {g.group: g.weight for g in v.groups if g.weight > 1e-4}
        if any(gi in target_gids for gi in gmap):
            v_weights[v.index] = gmap
            if len(gmap) >= 2:
                boundary_verts.add(v.index)

    # Also include 1-ring neighbors of multi-bone joint vertices
    active_verts = set(boundary_verts)
    for vi in boundary_verts:
        for nb in adj[vi]:
            if nb in v_weights:
                active_verts.add(nb)

    if not active_verts:
        return

    for _ in range(iterations):
        nxt: dict[int, dict[int, float]] = {}
        for vi in active_verts:
            nbs = [nb for nb in adj[vi] if nb in v_weights]
            if not nbs:
                continue
            cur = v_weights[vi]
            acc: dict[int, float] = {k: v * (1.0 - factor) for k, v in cur.items()}
            inv_n = factor / len(nbs)
            for nb in nbs:
                for k, w in v_weights[nb].items():
                    acc[k] = acc.get(k, 0.0) + w * inv_n
            # Keep top 4 normalized
            top4 = sorted(acc.items(), key=lambda kv: kv[1], reverse=True)[:4]
            tot = sum(w for _, w in top4)
            if tot > 1e-6:
                nxt[vi] = {k: w / tot for k, w in top4}
        v_weights.update(nxt)

    # Write back smoothly
    for vi in active_verts:
        wm = v_weights[vi]
        # Clear existing weights for this vertex on touched groups, write normalized top4
        for g in list(me.vertices[vi].groups):
            if g.group not in wm:
                obj.vertex_groups[g.group].remove([vi])
        for gid, w in wm.items():
            obj.vertex_groups[gid].add([vi], w, "REPLACE")

    print(f"[WEIGHT SMOOTH] Smoothed {len(active_verts)} joint transition verts on {obj.name}")


# ---------------------------------------------------------------------------
# 3D Ornamental Hardware & Couture Trim bmesh Kit (BVH-Snapped & Auto-Rigged!)
# ---------------------------------------------------------------------------
# Ornament UV Atlas Regions (4 vertical bands in u=[0..1], v=[0..1]):
#   UV_GOLD    : u in [0.02, 0.23]  (Brushed Champagne-Gold Metallic + Baroque Filigree)
#   UV_SILVER  : u in [0.27, 0.48]  (Satin Platinum-Silver Steel Hardware)
#   UV_GEASS   : u in [0.52, 0.73]  (Crimson Enamel + Iconic Code Geass Bird Sigil!)
#   UV_LEATHER : u in [0.77, 0.98]  (Stitched Navy / Obsidian-Crimson Luxury Leather)

UV_GOLD = (0.03, 0.22, 0.05, 0.95)
UV_SILVER = (0.28, 0.47, 0.05, 0.95)
UV_GEASS = (0.53, 0.72, 0.08, 0.92)
UV_LEATHER = (0.78, 0.97, 0.05, 0.95)


class OrnamentBuilder:
    """Builds clean beveled 3D ornamental meshes in world space, BVH-snapped to host surfaces
    with automatic nearest-triangle skin weight transfer so every ornament moves with zero drift."""

    def __init__(self, name: str, arm_obj: bpy.types.Object, host_meshes: list[bpy.types.Object]):
        self.name = name
        self.arm_obj = arm_obj
        self.host_meshes = host_meshes
        self.bm = bmesh.new()
        self.uv_layer = self.bm.loops.layers.uv.new("UVMap")
        # Per-vertex explicit bone weight override or None (auto-transfer from host!)
        self.v_override_bone: list[tuple[str, float] | None] = []
        # Build BVHTrees in world space for each host mesh
        self.host_bvhs: list[tuple[bpy.types.Object, BVHTree, bpy.types.Mesh]] = []
        deps = bpy.context.evaluated_depsgraph_get()
        for ho in host_meshes:
            ev = ho.evaluated_get(deps)
            me = ev.to_mesh()
            me.transform(ho.matrix_world)
            me.calc_loop_triangles()
            verts = [v.co.copy() for v in me.vertices]
            polys = [tuple(t.vertices) for t in me.loop_triangles]
            tree = BVHTree.FromPolygons(verts, polys)
            self.host_bvhs.append((ho, tree, me))

    def cleanup_hosts(self):
        deps = bpy.context.evaluated_depsgraph_get()
        for ho, _, _ in self.host_bvhs:
            ho.evaluated_get(deps).to_mesh_clear()
        self.host_bvhs.clear()

    def snap_to_surface(self, pt: Vector, host_idx: int = 0) -> tuple[Vector, Vector]:
        """Return (surface_point, outward_normal) on host_meshes[host_idx] nearest to pt."""
        _, tree, _ = self.host_bvhs[host_idx]
        loc, norm, _, _ = tree.find_nearest(pt)
        if loc is None:
            return pt.copy(), Vector((0.0, -1.0, 0.0))
        return loc.copy(), norm.normalized()

    def raycast_surface(
        self, origin: Vector, direction: Vector, host_idx: int = 0, max_dist: float = 0.6
    ) -> tuple[Vector, Vector] | None:
        """Cast ray from exterior `origin` along `direction` to hit the exact OUTERMOST surface with guaranteed outward normal."""
        _, tree, _ = self.host_bvhs[host_idx]
        d = direction.normalized()
        loc, norm, _, _ = tree.ray_cast(origin, d, max_dist)
        if loc is None:
            return None
        n = norm.normalized()
        if n.dot(-d) < 0.0:
            n = -n
        return loc.copy(), n

    def add_diamond_crest(
        self,
        center: Vector,
        normal: Vector,
        up_hint: Vector,
        w: float = 0.022,
        h: float = 0.042,
        depth: float = 0.005,
        uv_outer=UV_GOLD,
        uv_inner=UV_SILVER,
        override_bone: str | None = None,
    ):
        """Sculpted beveled 3D diamond crest plate (for boot knee crests, chest accents, cuff emblems)."""
        xf = Matrix.Translation(center + normal.normalized() * (depth * 0.35)) @ self._frame_from_normal(
            normal, up_hint
        )
        # Outer beveled diamond
        sub = bmesh.new()
        v_top = sub.verts.new((0.0, h * 0.5, -depth * 0.3))
        v_r = sub.verts.new((w * 0.5, 0.0, -depth * 0.3))
        v_bot = sub.verts.new((0.0, -h * 0.5, -depth * 0.3))
        v_l = sub.verts.new((-w * 0.5, 0.0, -depth * 0.3))
        v_ct = sub.verts.new((0.0, h * 0.36, depth * 0.65))
        v_cr = sub.verts.new((w * 0.36, 0.0, depth * 0.65))
        v_cb = sub.verts.new((0.0, -h * 0.36, depth * 0.65))
        v_cl = sub.verts.new((-w * 0.36, 0.0, depth * 0.65))
        v_pk = sub.verts.new((0.0, 0.0, depth * 0.95))
        base = [v_top, v_r, v_bot, v_l]
        mid = [v_ct, v_cr, v_cb, v_cl]
        for i in range(4):
            j = (i + 1) % 4
            sub.faces.new((base[i], base[j], mid[j], mid[i]))
            sub.faces.new((mid[i], mid[j], v_pk))
        sub.faces.new(list(reversed(base)))
        bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
        self._add_sub_bm(sub, xf, uv_outer, override_bone=override_bone)
        # Central jewel micro-rivet
        self.add_rivet(
            xf @ Vector((0.0, 0.0, depth * 0.85)),
            normal,
            radius=min(w, h) * 0.14,
            height=depth * 0.35,
            uv_region=uv_inner,
            override_bone=override_bone,
        )

    def _frame_from_normal(self, normal: Vector, up_hint: Vector = Vector((0.0, 0.0, 1.0))) -> Matrix:
        """Build right-handed orthonormal 3x3 basis with local +Z = outward normal, +Y ~ up_hint."""
        z = normal.normalized()
        if abs(z.dot(up_hint.normalized())) > 0.96:
            up_hint = Vector((1.0, 0.0, 0.0))
        x = up_hint.cross(z).normalized()
        y = z.cross(x).normalized()
        m = Matrix.Identity(4)
        m[0][0], m[1][0], m[2][0] = x.x, x.y, x.z
        m[0][1], m[1][1], m[2][1] = y.x, y.y, y.z
        m[0][2], m[1][2], m[2][2] = z.x, z.y, z.z
        return m

    def _assign_uv_region(
        self,
        faces: list[bmesh.types.BMFace],
        region: tuple[float, float, float, float],
        planar_proj: Matrix | None = None,
    ):
        u0, u1, v0, v1 = region
        if planar_proj is not None:
            # Map local XY bounding box neatly into [u0..u1] x [v0..v1] (ideal for emblems!)
            inv_m = planar_proj.inverted()
            pts = [inv_m @ l.vert.co for f in faces for l in f.loops]
            xs = [p.x for p in pts]
            ys = [p.y for p in pts]
            xmin, xmax = min(xs), max(xs)
            ymin, ymax = min(ys), max(ys)
            dx = max(1e-6, xmax - xmin)
            dy = max(1e-6, ymax - ymin)
            for f in faces:
                for l in f.loops:
                    lp = inv_m @ l.vert.co
                    u = u0 + ((lp.x - xmin) / dx) * (u1 - u0)
                    v = v0 + ((lp.y - ymin) / dy) * (v1 - v0)
                    l[self.uv_layer].uv = (u, v)
        else:
            # Box-style scaled UV inside the solid/grained material band
            uc, vc = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
            ur, vr = 0.44 * (u1 - u0), 0.44 * (v1 - v0)
            for f in faces:
                for idx, l in enumerate(f.loops):
                    ang = (idx / max(1, len(f.loops))) * 2.0 * math.pi
                    l[self.uv_layer].uv = (uc + ur * math.cos(ang), vc + vr * math.sin(ang))

    def _add_sub_bm(
        self,
        sub: bmesh.types.BMesh,
        xform: Matrix,
        uv_region: tuple[float, float, float, float],
        planar_uv: bool = False,
        override_bone: str | None = None,
    ):
        bmesh.ops.transform(sub, matrix=xform, verts=sub.verts)
        sub.verts.ensure_lookup_table()
        vmap = {}
        for v in sub.verts:
            nv = self.bm.verts.new(v.co)
            vmap[v.index] = nv
            self.v_override_bone.append((override_bone, 1.0) if override_bone else None)
        new_faces = []
        for f in sub.faces:
            try:
                nf = self.bm.faces.new([vmap[v.index] for v in f.verts])
                nf.smooth = True
                new_faces.append(nf)
            except ValueError:
                pass
        self._assign_uv_region(new_faces, uv_region, planar_proj=xform if planar_uv else None)
        sub.free()

    def add_beveled_box(
        self,
        xform: Matrix,
        sx: float,
        sy: float,
        sz: float,
        bevel: float,
        uv_region: tuple[float, float, float, float],
        override_bone: str | None = None,
    ):
        sub = bmesh.new()
        bmesh.ops.create_cube(sub, size=1.0)
        bmesh.ops.scale(sub, vec=(sx, sy, sz), verts=sub.verts)
        if bevel > 1e-5:
            bmesh.ops.bevel(
                sub, geom=list(sub.edges), offset=bevel, segments=2, affect="EDGES", clamp_overlap=True
            )
        self._add_sub_bm(sub, xform, uv_region, override_bone=override_bone)

    def add_rivet(
        self,
        pos: Vector,
        normal: Vector,
        radius: float = 0.0042,
        height: float = 0.0028,
        uv_region=UV_SILVER,
        override_bone: str | None = None,
    ):
        sub = bmesh.new()
        bmesh.ops.create_uvsphere(sub, u_segments=10, v_segments=6, radius=radius)
        bmesh.ops.scale(sub, vec=(1.0, 1.0, height / max(radius, 1e-5)), verts=sub.verts)
        xf = Matrix.Translation(pos) @ self._frame_from_normal(normal)
        self._add_sub_bm(sub, xf, uv_region, override_bone=override_bone)

    def add_beveled_buckle(
        self,
        center: Vector,
        normal: Vector,
        up_hint: Vector,
        width: float = 0.036,
        height: float = 0.026,
        depth: float = 0.0065,
        bar: float = 0.0045,
        frame_uv=UV_SILVER,
        accent_uv=UV_GOLD,
        with_rivets: bool = True,
        override_bone: str | None = None,
    ):
        """Real 3D 4-bar beveled metallic buckle frame + center tongue pin + corner rivets."""
        xf = Matrix.Translation(center + normal.normalized() * (depth * 0.45)) @ self._frame_from_normal(
            normal, up_hint
        )
        bev = min(bar * 0.32, depth * 0.32)
        # Top & bottom horizontal bars
        for sgn in (-1.0, 1.0):
            m = xf @ Matrix.Translation((0.0, sgn * (height * 0.5 - bar * 0.5), 0.0))
            self.add_beveled_box(m, width, bar, depth, bev, frame_uv, override_bone)
        # Left & right vertical bars
        for sgn in (-1.0, 1.0):
            m = xf @ Matrix.Translation((sgn * (width * 0.5 - bar * 0.5), 0.0, 0.0))
            self.add_beveled_box(m, bar, height - bar * 1.2, depth, bev, frame_uv, override_bone)
        # Center crossbar + chamfered prong pin
        self.add_beveled_box(
            xf @ Matrix.Translation((0.0, 0.0, 0.0004)),
            bar * 0.85,
            height - bar * 1.1,
            depth * 0.85,
            bev * 0.7,
            frame_uv,
            override_bone,
        )
        self.add_beveled_box(
            xf @ Matrix.Translation((width * 0.16, 0.0, depth * 0.35)),
            width * 0.38,
            bar * 0.55,
            depth * 0.48,
            bev * 0.5,
            accent_uv,
            override_bone,
        )
        if with_rivets:
            for sx in (-1.0, 1.0):
                for sy in (-1.0, 1.0):
                    rp = xf @ Vector(
                        (sx * (width * 0.5 - bar * 0.5), sy * (height * 0.5 - bar * 0.5), depth * 0.48)
                    )
                    self.add_rivet(
                        rp,
                        normal,
                        radius=bar * 0.36,
                        height=bar * 0.24,
                        uv_region=accent_uv,
                        override_bone=override_bone,
                    )

    def add_geass_medallion(
        self,
        center: Vector,
        normal: Vector,
        up_hint: Vector,
        rx: float = 0.022,
        ry: float = 0.025,
        depth: float = 0.006,
        rim_uv=UV_GOLD,
        emblem_uv=UV_GEASS,
        override_bone: str | None = None,
    ):
        """Sculpted beveled royal oval/shield medallion with recessed crimson Geass sigil face."""
        xf = Matrix.Translation(center + normal.normalized() * (depth * 0.35)) @ self._frame_from_normal(
            normal, up_hint
        )
        # Outer beveled metallic bezel (octagonal-oval crown frame)
        sub = bmesh.new()
        bmesh.ops.create_cone(
            sub, cap_ends=True, cap_tris=False, segments=20, radius1=1.0, radius2=0.88, depth=depth
        )
        bmesh.ops.scale(sub, vec=(rx, ry, 1.0), verts=sub.verts)
        bmesh.ops.bevel(
            sub,
            geom=list(sub.edges),
            offset=min(rx, ry) * 0.06,
            segments=2,
            affect="EDGES",
            clamp_overlap=True,
        )
        self._add_sub_bm(sub, xf, rim_uv, override_bone=override_bone)

        # Inner raised crimson Geass enamel cabochon face (planar UV mapped directly onto UV_GEASS!)
        sub2 = bmesh.new()
        bmesh.ops.create_cone(
            sub2, cap_ends=True, cap_tris=False, segments=20, radius1=0.76, radius2=0.72, depth=depth * 0.45
        )
        bmesh.ops.scale(sub2, vec=(rx, ry, 1.0), verts=sub2.verts)
        xf_face = xf @ Matrix.Translation((0.0, 0.0, depth * 0.42))
        self._add_sub_bm(sub2, xf_face, emblem_uv, planar_uv=True, override_bone=override_bone)

        # 4 cardinal micro-studs on the gold bezel
        for ang in (0.0, math.pi * 0.5, math.pi, math.pi * 1.5):
            rp = xf @ Vector((math.cos(ang) * rx * 0.87, math.sin(ang) * ry * 0.87, depth * 0.46))
            self.add_rivet(
                rp,
                normal,
                radius=min(rx, ry) * 0.10,
                height=depth * 0.28,
                uv_region=UV_SILVER,
                override_bone=override_bone,
            )

    def add_zipper_pull(
        self,
        pos: Vector,
        normal: Vector,
        down_dir: Vector,
        scale: float = 1.0,
        body_uv=UV_SILVER,
        pull_uv=UV_GOLD,
        override_bone: str | None = None,
    ):
        """Real 3D machined metallic zipper slider housing + sleek tapered diamond zipper pull."""
        up_hint = -down_dir.normalized()
        xf = Matrix.Translation(pos + normal.normalized() * (0.004 * scale)) @ self._frame_from_normal(
            normal, up_hint
        )
        # Slider housing
        self.add_beveled_box(
            xf, 0.011 * scale, 0.016 * scale, 0.0065 * scale, 0.0015 * scale, body_uv, override_bone
        )
        # Hinge loop
        self.add_beveled_box(
            xf @ Matrix.Translation((0.0, -0.009 * scale, 0.003 * scale)),
            0.005 * scale,
            0.008 * scale,
            0.004 * scale,
            0.001 * scale,
            pull_uv,
            override_bone,
        )
        # Tapered diamond teardrop pull hanging down slightly angled outward
        sub = bmesh.new()
        bmesh.ops.create_cone(
            sub,
            cap_ends=True,
            cap_tris=False,
            segments=6,
            radius1=0.0055 * scale,
            radius2=0.0020 * scale,
            depth=0.026 * scale,
        )
        bmesh.ops.scale(sub, vec=(1.0, 0.38, 1.0), verts=sub.verts)
        bmesh.ops.rotate(
            sub, cent=(0, 0, 0), matrix=Euler((math.radians(90.0), 0.0, 0.0)).to_matrix(), verts=sub.verts
        )
        xf_pull = (
            xf
            @ Matrix.Translation((0.0, -0.023 * scale, 0.0045 * scale))
            @ Euler((math.radians(-10.0), 0.0, 0.0)).to_matrix().to_4x4()
        )
        self._add_sub_bm(sub, xf_pull, pull_uv, override_bone=override_bone)

    def add_geass_hairpin(
        self,
        pos: Vector,
        normal: Vector,
        tangent_dir: Vector,
        scale: float = 1.0,
        override_bone: str = "Bip001_Head",
    ):
        """Sleek Code Geass-inspired twin-bar antique gold hairpin with recessed crimson/emerald facet."""
        xf = Matrix.Translation(pos + normal.normalized() * (0.004 * scale)) @ self._frame_from_normal(
            normal, tangent_dir
        )
        # Twin sleek chamfered gold bars
        for sy in (-0.0052, 0.0052):
            self.add_beveled_box(
                xf @ Matrix.Translation((0.0, sy * scale, 0.0)),
                0.046 * scale,
                0.0032 * scale,
                0.0038 * scale,
                0.0009 * scale,
                UV_GOLD,
                override_bone,
            )
        # Central diamond clasp with crimson Geass enamel gem
        xf_gem = xf @ Euler((0.0, 0.0, math.radians(45.0))).to_matrix().to_4x4()
        self.add_beveled_box(
            xf_gem @ Matrix.Translation((0.0, 0.0, 0.001 * scale)),
            0.015 * scale,
            0.015 * scale,
            0.0055 * scale,
            0.0018 * scale,
            UV_GOLD,
            override_bone,
        )
        self.add_beveled_box(
            xf_gem @ Matrix.Translation((0.0, 0.0, 0.0035 * scale)),
            0.0095 * scale,
            0.0095 * scale,
            0.0030 * scale,
            0.0010 * scale,
            UV_GEASS,
            override_bone,
        )
        # Flanking pearl-silver micro studs
        for sx in (-0.018, 0.018):
            rp = xf @ Vector((sx * scale, 0.0, 0.0022 * scale))
            self.add_rivet(
                rp,
                normal,
                radius=0.0026 * scale,
                height=0.0022 * scale,
                uv_region=UV_SILVER,
                override_bone=override_bone,
            )

    def add_contour_tube(
        self,
        world_points: list[Vector],
        radius: float = 0.0032,
        segments: int = 8,
        closed: bool = False,
        uv_region=UV_GOLD,
        override_bone: str | None = None,
    ):
        """Extrude a smooth circular 3D metallic piping/trim tube along a 3D curve of surface points."""
        n = len(world_points)
        if n < 2:
            return
        sub = bmesh.new()
        rings = []
        for i in range(n):
            p = world_points[i]
            if closed:
                t = (world_points[(i + 1) % n] - world_points[(i - 1) % n]).normalized()
            elif i == 0:
                t = (world_points[1] - world_points[0]).normalized()
            elif i == n - 1:
                t = (world_points[-1] - world_points[-2]).normalized()
            else:
                t = (world_points[i + 1] - world_points[i - 1]).normalized()
            if t.length < 1e-6:
                t = Vector((0.0, 0.0, 1.0))
            up = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.92 else Vector((1.0, 0.0, 0.0))
            u = t.cross(up).normalized()
            v = t.cross(u).normalized()
            ring = []
            for s in range(segments):
                ang = (s / segments) * 2.0 * math.pi
                pt = p + (u * math.cos(ang) + v * math.sin(ang)) * radius
                ring.append(sub.verts.new(pt))
            rings.append(ring)

        count = n if closed else (n - 1)
        for i in range(count):
            r0 = rings[i]
            r1 = rings[(i + 1) % n]
            for s in range(segments):
                s2 = (s + 1) % segments
                try:
                    sub.faces.new((r0[s], r0[s2], r1[s2], r1[s]))
                except ValueError:
                    pass
        if not closed:
            try:
                sub.faces.new(list(reversed(rings[0])))
                sub.faces.new(rings[-1])
            except ValueError:
                pass
        bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
        self._add_sub_bm(sub, Matrix.Identity(4), uv_region, override_bone=override_bone)

    def add_strap_ring(
        self,
        center: Vector,
        axis_dir: Vector,
        major_r: float,
        minor_r: float,
        segs_major: int = 24,
        segs_minor: int = 8,
        uv_region=UV_LEATHER,
        override_bone: str | None = None,
    ):
        """Sculpted 3D torus/band ring (for arm restraint cuffs, collar piping, waist rings, heel rings)."""
        ax = axis_dir.normalized()
        up = Vector((0.0, 0.0, 1.0)) if abs(ax.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        u = ax.cross(up).normalized()
        v = ax.cross(u).normalized()
        pts = [
            center + (u * math.cos(a) + v * math.sin(a)) * major_r
            for a in (2.0 * math.pi * i / segs_major for i in range(segs_major))
        ]
        self.add_contour_tube(
            pts,
            radius=minor_r,
            segments=segs_minor,
            closed=True,
            uv_region=uv_region,
            override_bone=override_bone,
        )

    def finalize_object(self, mat_name: str = "CCM_OrnamentMat") -> bpy.types.Object:
        """Convert accumulated world-space bmesh into a rigged Blender Object parented to arm_obj
        with exact world-space preservation, triangulated faces for crisp tangents, and transferred weights."""
        bmesh.ops.triangulate(self.bm, faces=list(self.bm.faces))
        bmesh.ops.recalc_face_normals(self.bm, faces=list(self.bm.faces))

        # Capture world-space vertex coords BEFORE converting into arm_obj local space for BVH weight transfer!
        self.bm.verts.ensure_lookup_table()
        world_cos = [v.co.copy() for v in self.bm.verts]

        # CRITICAL: arm_obj carries Collada's +90 deg X rotation; transform bmesh into arm_obj local space
        # so obj.matrix_world @ v.co equals exact world_cos!
        inv_arm = self.arm_obj.matrix_world.inverted()
        bmesh.ops.transform(self.bm, matrix=inv_arm, verts=self.bm.verts)
        bmesh.ops.recalc_face_normals(self.bm, faces=list(self.bm.faces))

        me = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(me)
        self.bm.free()

        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        mat = bpy.data.materials.new(name=mat_name)
        mat.use_nodes = True
        me.materials.append(mat)

        obj = bpy.data.objects.new(self.name, me)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = self.arm_obj
        mod = obj.modifiers.new("Armature", "ARMATURE")
        mod.object = self.arm_obj

        # Transfer exact interpolated skin weights from nearest host triangle in WORLD space!
        vg_cache: dict[str, bpy.types.VertexGroup] = {}

        def get_vg(bn: str) -> bpy.types.VertexGroup:
            vg = vg_cache.get(bn)
            if vg is None:
                vg = obj.vertex_groups.new(name=bn)
                vg_cache[bn] = vg
            return vg

        for vi, wco in enumerate(world_cos):
            ovr = self.v_override_bone[vi] if vi < len(self.v_override_bone) else None
            if ovr is not None:
                get_vg(ovr[0]).add([vi], ovr[1], "REPLACE")
                continue

            best_dist = 1e9
            best_weights: dict[str, float] = {}
            for ho, tree, hme in self.host_bvhs:
                loc, _, tri_idx, dist = tree.find_nearest(wco)
                if loc is not None and dist < best_dist:
                    best_dist = dist
                    tri = hme.loop_triangles[tri_idx]
                    h_vgn = [vg.name for vg in ho.vertex_groups]
                    acc: dict[str, float] = {}
                    for hvi in tri.vertices:
                        dv = (hme.vertices[hvi].co - loc).length + 1e-4
                        wt = 1.0 / dv
                        for g in ho.data.vertices[hvi].groups:
                            if g.weight > 1e-4 and g.group < len(h_vgn):
                                bn = h_vgn[g.group]
                                acc[bn] = acc.get(bn, 0.0) + g.weight * wt
                    tot = sum(acc.values())
                    if tot > 1e-6:
                        best_weights = {
                            bn: w / tot
                            for bn, w in sorted(acc.items(), key=lambda kv: kv[1], reverse=True)[:4]
                        }

            if not best_weights:
                best_weights = {"Bip001_Spine1": 1.0}
            for bn, w in best_weights.items():
                get_vg(bn).add([vi], w, "REPLACE")

        self.cleanup_hosts()
        me.calc_loop_triangles()
        # Sanity assert: verify ornaments sit in exact world space (not rotated onto floor!)
        bpy.context.view_layer.update()
        wzs = [(obj.matrix_world @ v.co).z for v in me.vertices]
        print(
            f"[ORNAMENTS] Finalized {self.name}: verts={len(me.vertices)}, tris={len(me.loop_triangles)}, vgroups={len(obj.vertex_groups)}, Z=[{min(wzs):.3f},{max(wzs):.3f}]"
        )
        assert min(wzs) > 0.02 and max(wzs) > 1.75, (
            f"Ornament world-space Z out of bounds: [{min(wzs):.3f},{max(wzs):.3f}]!"
        )
        return obj


# ---------------------------------------------------------------------------
# Real Blender Cycles Raytraced Ambient Occlusion Baker!
# ---------------------------------------------------------------------------


def bake_cycles_ao(
    all_occluders: list[bpy.types.Object],
    target_obj: bpy.types.Object,
    out_png: Path,
    size: int = 1024,
    samples: int = 20,
    ao_distance: float = 0.22,
    use_cache: bool = False,
) -> np.ndarray:
    """Bake real Cycles raytraced Ambient Occlusion onto target_obj's active UVMap with all character
    meshes (including hair + 3D ornaments!) enabled as occluders. Returns float32 [H, W] in [0..1]."""
    if use_cache and out_png.is_file():
        cached = load_rgba_np(out_png)[:, :, 0]
        print(
            f"[CYCLES AO] Reusing cached {out_png.name} ({cached.shape[1]}x{cached.shape[0]}, mean={cached.mean():.3f})"
        )
        return cached
    scene = bpy.context.scene
    prev_engine = scene.render.engine
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 2
    scene.cycles.diffuse_bounces = 1

    # Ensure World has AO distance configured
    if scene.world is None:
        scene.world = bpy.data.worlds.new("BakeWorld")
    scene.world.light_settings.distance = ao_distance

    # Temporarily swap target_obj materials to a clean bake material containing our bake image
    bake_img = bpy.data.images.new(name=f"AO_{target_obj.name}", width=size, height=size, alpha=False)
    bake_img.colorspace_settings.name = "Non-Color"
    bake_mat = bpy.data.materials.new(name=f"BakeAO_{target_obj.name}")
    bake_mat.use_nodes = True
    nt = bake_mat.node_tree
    nt.nodes.clear()
    ao_node = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao_node.samples = 16
    ao_node.inputs["Distance"].default_value = ao_distance
    em_node = nt.nodes.new("ShaderNodeEmission")
    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    tex_node.image = bake_img
    nt.links.new(ao_node.outputs["AO"], em_node.inputs["Color"])
    nt.links.new(em_node.outputs["Emission"], out_node.inputs["Surface"])
    nt.nodes.active = tex_node

    saved_mats = [ms.material for ms in target_obj.material_slots]
    if len(target_obj.material_slots) == 0:
        target_obj.data.materials.append(bake_mat)
    else:
        for i in range(len(target_obj.material_slots)):
            target_obj.material_slots[i].material = bake_mat

    # Make sure all occluders are renderable; select only target_obj
    for o in bpy.data.objects:
        o.select_set(False)
        if o.type == "MESH":
            o.hide_render = o not in all_occluders
    target_obj.hide_render = False
    target_obj.select_set(True)
    bpy.context.view_layer.objects.active = target_obj

    bpy.ops.object.bake(type="EMIT", pass_filter=set(), margin=8, use_clear=True)

    # Extract pixels & save diagnostic PNG
    buf = np.empty(size * size * 4, dtype=np.float32)
    bake_img.pixels.foreach_get(buf)
    ao_arr = buf.reshape((size, size, 4))[:, :, 0].copy()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    ao_rgba = np.ones((size, size, 4), dtype=np.float32)
    ao_rgba[:, :, 0] = ao_arr
    ao_rgba[:, :, 1] = ao_arr
    ao_rgba[:, :, 2] = ao_arr
    save_rgba_np(ao_rgba, out_png)

    # Restore original materials & render engine
    if saved_mats:
        for i, m in enumerate(saved_mats):
            target_obj.material_slots[i].material = m
    bpy.data.materials.remove(bake_mat)
    bpy.data.images.remove(bake_img)
    scene.render.engine = prev_engine
    print(
        f"[CYCLES AO] Baked {target_obj.name} ({size}x{size}, mean={ao_arr.mean():.3f}, p10={np.percentile(ao_arr, 10):.3f}) -> {out_png.name}"
    )
    return ao_arr


def resize_gray_np(gray: np.ndarray, target_hw: tuple[int, int]) -> np.ndarray:
    if gray.shape == target_hw:
        return gray
    h, w = gray.shape
    th, tw = target_hw
    yi = np.clip(np.round(np.linspace(0, h - 1, th)).astype(np.int32), 0, h - 1)
    xi = np.clip(np.round(np.linspace(0, w - 1, tw)).astype(np.int32), 0, w - 1)
    return gray[np.ix_(yi, xi)]


# ---------------------------------------------------------------------------
# Procedural Luxury Ornament Atlas (Gold Filigree, Platinum Steel, Crimson Geass Sigil, Stitched Leather)
# ---------------------------------------------------------------------------


def generate_ornament_atlas(
    tex_dir: Path, prefix: str, leather_rgb: tuple[float, float, float]
) -> dict[str, tuple[Path, bool]]:
    """Synthesize a crisp 1024x1024 4-zone luxury hardware/jewelry PBR+Toon atlas."""
    S = 1024
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) / float(S)  # y=0 bottom, y=1 top (Blender pixel order)

    alb = np.ones((S, S, 4), dtype=np.float32)
    em = np.ones((S, S, 4), dtype=np.float32)
    nrm = np.ones((S, S, 4), dtype=np.float32)
    nrm[:, :, 0] = 0.5
    nrm[:, :, 1] = 0.5
    nrm[:, :, 2] = 0.50
    met = np.ones((S, S, 4), dtype=np.float32)
    met[:, :, :3] = 0.0

    # --- Zone 0: u in [0.00, 0.25) -> Brushed Champagne Gold + Engraved Baroque Filigree ---
    z0 = xx < 0.25
    brush0 = 0.5 + 0.5 * np.sin(yy * 420.0 + np.sin(xx * 90.0) * 1.2)
    filigree = np.sin(xx * 140.0) * np.cos(yy * 140.0)
    fil_relief = np.clip((filigree - 0.55) * 2.5, 0.0, 1.0)
    alb[z0, 0] = np.clip(0.84 + 0.05 * brush0[z0] - 0.07 * fil_relief[z0], 0.0, 0.92)
    alb[z0, 1] = np.clip(0.68 + 0.04 * brush0[z0] - 0.07 * fil_relief[z0], 0.0, 0.85)
    alb[z0, 2] = np.clip(0.36 + 0.03 * brush0[z0] - 0.05 * fil_relief[z0], 0.0, 0.65)
    em[z0, :3] = alb[z0, :3] * 0.55
    met[z0, :3] = 0.90
    nrm[z0, 2] = 0.80 - 0.14 * fil_relief[z0]

    # --- Zone 1: u in [0.25, 0.50) -> Satin Platinum-Silver Steel Hardware ---
    z1 = (xx >= 0.25) & (xx < 0.50)
    brush1 = 0.5 + 0.5 * np.sin(yy * 520.0)
    alb[z1, 0] = 0.78 + 0.05 * brush1[z1]
    alb[z1, 1] = 0.81 + 0.05 * brush1[z1]
    alb[z1, 2] = 0.86 + 0.04 * brush1[z1]
    em[z1, :3] = alb[z1, :3] * 0.52
    met[z1, :3] = 0.88
    nrm[z1, 2] = 0.82

    # --- Zone 2: u in [0.50, 0.75) -> Deep Ruby Enamel + Crisp Code Geass Bird-Wing Sigil! ---
    z2 = (xx >= 0.50) & (xx < 0.75)
    # Local normalized coords lx, ly in [-1, 1] centered at (0.625, 0.5)
    lx = (xx - 0.625) / 0.095
    ly = (yy - 0.50) / 0.36
    r2 = np.sqrt(lx * lx + ly * ly)
    # Deep ruby-garnet enamel jewel backdrop with soft radial depth
    enamel_v = np.clip(1.0 - 0.35 * r2, 0.45, 1.0)
    alb[z2, 0] = 0.52 * enamel_v[z2]
    alb[z2, 1] = 0.07 * enamel_v[z2]
    alb[z2, 2] = 0.12 * enamel_v[z2]
    em[z2, :3] = alb[z2, :3] * 0.65
    met[z2, :3] = 0.22
    nrm[z2, 2] = 0.90

    # Analytical Code Geass Bird-Wing Sigil (symmetric twin sweeping wings + central crown beak!)
    ax = np.abs(lx)
    # Upper wing arch: sweeping parabola from center upward and outward
    wing_up = np.abs(ly - (0.34 * np.sin(np.clip(ax * 2.2, 0.0, math.pi)) + 0.14 * ax - 0.06)) < (
        0.085 * np.clip(1.1 - ax * 0.7, 0.18, 1.0)
    )
    wing_up &= (ax > 0.05) & (ax < 0.92)
    # Lower wing sweep
    wing_lo = np.abs(ly - (-0.28 * (ax**1.3) + 0.08 * np.sin(ax * 4.0) - 0.04)) < (
        0.070 * np.clip(1.0 - ax * 0.65, 0.18, 1.0)
    )
    wing_lo &= (ax > 0.12) & (ax < 0.86)
    # Central vertical spear/diamond core
    core_spear = (
        (ax < (0.14 * np.clip(1.0 - np.abs(ly + 0.05) * 1.4, 0.0, 1.0))) & (ly > -0.68) & (ly < 0.58)
    )
    # Delicate gold outer halo ring
    ring_gold = np.abs(r2 - 0.86) < 0.055
    sigil_mask = z2 & (wing_up | wing_lo | core_spear)
    ring_mask = z2 & ring_gold

    # Radiant ruby-crimson Geass glow sigil (bright enough to read cleanly, zero HDR blowup!)
    alb[sigil_mask, 0] = 0.95
    alb[sigil_mask, 1] = 0.18
    alb[sigil_mask, 2] = 0.24
    em[sigil_mask, 0] = 0.88
    em[sigil_mask, 1] = 0.15
    em[sigil_mask, 2] = 0.22
    met[sigil_mask, :3] = 0.35
    # Gold inner frame ring
    alb[ring_mask, 0] = 0.88
    alb[ring_mask, 1] = 0.72
    alb[ring_mask, 2] = 0.38
    em[ring_mask, :3] = alb[ring_mask, :3] * 0.58
    met[ring_mask, :3] = 0.90

    # --- Zone 3: u in [0.75, 1.00] -> Fine Pebbled Luxury Leather with Golden Double-Stitching ---
    z3 = xx >= 0.75
    # Procedural pebbled leather grain
    pebble = (
        np.sin(xx * 580.0 + np.cos(yy * 410.0) * 1.5) * np.cos(yy * 580.0 + np.sin(xx * 390.0) * 1.5)
        + 0.5 * np.sin((xx + yy) * 820.0)
    ) * 0.5
    # Double-stitching edge lines near u=0.79 and u=0.96
    stitch_u = (np.abs(xx - 0.79) < 0.0045) | (np.abs(xx - 0.96) < 0.0045)
    stitch_dash = np.sin(yy * 240.0) > 0.15
    stitch = z3 & stitch_u & stitch_dash

    alb[z3, 0] = np.clip(leather_rgb[0] + 0.025 * pebble[z3], 0.0, 1.0)
    alb[z3, 1] = np.clip(leather_rgb[1] + 0.025 * pebble[z3], 0.0, 1.0)
    alb[z3, 2] = np.clip(leather_rgb[2] + 0.025 * pebble[z3], 0.0, 1.0)
    alb[stitch, 0] = 0.82
    alb[stitch, 1] = 0.68
    alb[stitch, 2] = 0.40
    em[z3, :3] = alb[z3, :3] * 0.44
    met[z3, :3] = 0.06
    nrm[z3, 2] = 0.46

    # Synthesize real normal perturbations across all 4 zones!
    h_field = np.zeros((S, S), dtype=np.float32)
    h_field[z0] = 0.08 * brush0[z0] - 0.35 * fil_relief[z0]
    h_field[z1] = 0.05 * brush1[z1]
    h_field[sigil_mask] = 0.55
    h_field[ring_mask] = 0.45
    h_field[z3] = 0.18 * pebble[z3]
    h_field[stitch] = 0.50
    dnx, dny = height_to_normal_xy(h_field, strength=1.4)
    nrm = blend_normal_xy(nrm, dnx, dny, 1.0)

    return {
        f"{prefix}_Orn_D": (save_rgba_np(alb, tex_dir / f"{prefix}_Orn_D.png"), True),
        f"{prefix}_Orn_E": (save_rgba_np(em, tex_dir / f"{prefix}_Orn_E.png"), True),
        f"{prefix}_Orn_N": (save_rgba_np(nrm, tex_dir / f"{prefix}_Orn_N.png"), False),
        f"{prefix}_Orn_M": (save_rgba_np(met, tex_dir / f"{prefix}_Orn_M.png"), False),
    }


# ---------------------------------------------------------------------------
# Shared AAA C.C. Head / Face / Eyes / Hair / Skin Texture Suite
# ---------------------------------------------------------------------------


def author_shared_cc_head_textures(
    tex_dir: Path,
    prefix: str,
    ao_face: np.ndarray | None = None,
    ao_hair: np.ndarray | None = None,
    ao_skin: np.ndarray | None = None,
) -> dict[str, tuple[Path, bool]]:
    """Author 2K silky anime hair, porcelain blush face, jewel amber-gold eyes & skin maps."""
    out: dict[str, tuple[Path, bool]] = {}

    # 1. Helper calibration maps
    out[f"{prefix}_FlatSkin_N"] = (
        bec.save_solid_png(tex_dir / f"{prefix}_FlatSkin_N.png", (0.5, 0.5, 0.24, 1.0)),
        False,
    )
    out[f"{prefix}_Zero_M"] = (
        bec.save_solid_png(tex_dir / f"{prefix}_Zero_M.png", (0.0, 0.0, 0.0, 1.0)),
        False,
    )
    out[f"{prefix}_Face_SDF_Lin"] = (
        bec.save_solid_png(tex_dir / f"{prefix}_Face_SDF_Lin.png", (1.0, 1.0, 0.91, 1.0)),
        False,
    )
    out[f"{prefix}_HairMask_Lin"] = (
        bec.save_solid_png(tex_dir / f"{prefix}_HairMask_Lin.png", (1.0, 0.025, 1.0, 1.0)),
        False,
    )
    out[f"{prefix}_White_Lin"] = (
        bec.save_solid_png(tex_dir / f"{prefix}_White_Lin.png", (1.0, 1.0, 1.0, 1.0)),
        False,
    )
    out[f"{prefix}_White_sRGB"] = (
        bec.save_solid_png(tex_dir / f"{prefix}_White_sRGB.png", (1.0, 1.0, 1.0, 1.0)),
        True,
    )

    # 2. Silky Multi-Strand Anime Hair (2048x2048) — Zero Bloom + Anisotropic Strand Sheen + Cycles Hair AO!
    hd = load_rgba_np(UPSCALE_DIR / "qm_hair_d_2x.png", size=(2048, 2048))
    hmask = load_rgba_np(UPSCALE_DIR / "qm_hair_mask_2x.png", size=(2048, 2048))[:, :, 0]
    hn = load_rgba_np(UPSCALE_DIR / "qm_hair_n_2x.png", size=(2048, 2048))
    hns = load_rgba_np(UPSCALE_DIR / "qm_hair_ns_2x.png", size=(2048, 2048))[:, :, 0]

    rgb = hd[:, :, :3]
    luma = 0.2126 * rgb[:, :, 0:1] + 0.7152 * rgb[:, :, 1:2] + 0.0722 * rgb[:, :, 2:3]
    desat = luma + (rgb - luma) * 0.88
    toned = np.power(np.clip(desat, 0.0, 1.0), 1.18)
    toned[:, :, 0] *= 0.86
    toned[:, :, 1] *= 0.79
    toned[:, :, 2] *= 0.82

    # Inject delicate silky strand-highlight contrast from Quantum Maki's real painted strand mask!
    strand_hi = box_blur_2d(hmask, radius=1)
    # Soft vertical crown/mid-length sheen envelope (classic Code Geass anime hair luster)
    yy_h = np.linspace(0.0, 1.0, 2048, dtype=np.float32)[:, None]
    angel_band = np.exp(-((yy_h - 0.68) ** 2) / 0.018) * 0.55 + np.exp(-((yy_h - 0.32) ** 2) / 0.025) * 0.28
    # Lift glossy ridges gently in warm chartreuse-gold while deepening strand crevices in cool emerald!
    ridge = (strand_hi - 0.42)[:, :, None]
    toned[:, :, 0] += ridge[:, :, 0] * (0.055 + 0.095 * angel_band)
    toned[:, :, 1] += ridge[:, :, 0] * (0.065 + 0.090 * angel_band)
    toned[:, :, 2] += ridge[:, :, 0] * (0.020 + 0.045 * angel_band)

    # Multiply Cycles-baked multi-layer hair AO softly (cool emerald-jade inner shadow!)
    if ao_hair is not None:
        ao_h = np.sqrt(np.clip(box_blur_2d(resize_gray_np(ao_hair, (2048, 2048)), radius=2), 0.0, 1.0))
        # Soft airy cool-emerald shading on inner hair layers (never muddy black!)
        toned[:, :, 0] *= 0.76 + 0.24 * ao_h
        toned[:, :, 1] *= 0.81 + 0.19 * ao_h
        toned[:, :, 2] *= 0.83 + 0.17 * ao_h

    toned = np.clip(toned, 0.0, 0.76)  # Strict HDR anti-bloom cap!
    hair_d_arr = np.ones((2048, 2048, 4), dtype=np.float32)
    hair_d_arr[:, :, :3] = toned
    hair_e_arr = np.ones((2048, 2048, 4), dtype=np.float32)
    hair_e_arr[:, :, :3] = toned * 0.44  # Matches zero-bloom calibration!

    # Hair Normal + Anisotropic Strand Smoothness in B channel!
    # Boost hair strand grooves slightly (1.25x) so light catches individual locks
    hair_n_arr = np.ones((2048, 2048, 4), dtype=np.float32)
    nx_h = (hn[:, :, 0] * 2.0 - 1.0) * 1.25
    ny_h = (hn[:, :, 1] * 2.0 - 1.0) * 1.25
    hair_n_arr[:, :, 0] = np.clip(nx_h * 0.5 + 0.5, 0.05, 0.95)
    hair_n_arr[:, :, 1] = np.clip(ny_h * 0.5 + 0.5, 0.05, 0.95)
    # Combine real smoothness + strand mask -> silky specular bands!
    hair_n_arr[:, :, 2] = np.clip(0.20 + 0.22 * hns + 0.20 * strand_hi, 0.18, 0.62)

    out[f"{prefix}_Hair_D"] = (save_rgba_np(hair_d_arr, tex_dir / f"{prefix}_Hair_D.png"), True)
    out[f"{prefix}_Hair_E"] = (save_rgba_np(hair_e_arr, tex_dir / f"{prefix}_Hair_E.png"), True)
    out[f"{prefix}_Hair_N"] = (save_rgba_np(hair_n_arr, tex_dir / f"{prefix}_Hair_N.png"), False)

    # 3. Porcelain Anime Face (2048x2048) — Refined Blush, Crisp Lips & Soft Cycles Bangs-Shadow AO!
    fd = load_rgba_np(UPSCALE_DIR / "qm_face_d_4x.png", size=(2048, 2048))
    frgb = fd[:, :, :3].copy()
    # Gentle warm-cool balance + subtle anime peach-rose cheek blush enhancement
    if ao_face is not None:
        ao_f = np.sqrt(np.clip(box_blur_2d(resize_gray_np(ao_face, (2048, 2048)), radius=4), 0.0, 1.0))
        # Keep face super luminous & clean: delicate 10% warm-rose shadow under bangs & chin!
        frgb[:, :, 0] *= 0.91 + 0.09 * ao_f
        frgb[:, :, 1] *= 0.89 + 0.11 * ao_f
        frgb[:, :, 2] *= 0.90 + 0.10 * ao_f
    frgb = np.clip(frgb, 0.0, 0.96)
    face_d_arr = np.ones((2048, 2048, 4), dtype=np.float32)
    face_d_arr[:, :, :3] = frgb
    face_e_arr = np.ones((2048, 2048, 4), dtype=np.float32)
    face_e_arr[:, :, :3] = frgb * 0.80
    out[f"{prefix}_Face_D"] = (save_rgba_np(face_d_arr, tex_dir / f"{prefix}_Face_D.png"), True)
    out[f"{prefix}_Face_E"] = (save_rgba_np(face_e_arr, tex_dir / f"{prefix}_Face_E.png"), True)

    # 4. Jewel-Like Molten Golden Anime Eyes (1024x1024 from qm_eye_do_4x.png!)
    ed = load_rgba_np(UPSCALE_DIR / "qm_eye_do_4x.png", size=(1024, 1024))
    ergb = ed[:, :, :3].copy()
    # Identify golden iris pixels (warm yellow-gold chroma) and enrich iris luster & radial depth!
    is_gold_iris = (
        (ergb[:, :, 0] > 0.25) & (ergb[:, :, 1] > 0.18) & ((ergb[:, :, 0] - ergb[:, :, 2]) > 0.12)
    )
    # Boost amber-gold vibrancy slightly so C.C.'s eyes shimmer unmistakably in Roundtable Hold
    yy_e, xx_e = np.mgrid[0:1024, 0:1024].astype(np.float32) / 1024.0
    # Iris center in player_354_eye01_d_o.png (y inverted vs image top: iris sits in upper-left quadrant u~0.38, v~0.60)
    ang_e = np.arctan2(yy_e - 0.60, xx_e - 0.38)
    rad_fibers = 0.045 * np.sin(ang_e * 36.0) + 0.025 * np.cos(ang_e * 64.0)
    ergb[is_gold_iris, 0] = np.clip(ergb[is_gold_iris, 0] * 1.12 + rad_fibers[is_gold_iris], 0.0, 0.98)
    ergb[is_gold_iris, 1] = np.clip(
        ergb[is_gold_iris, 1] * 1.08 + rad_fibers[is_gold_iris] * 0.85, 0.0, 0.94
    )
    ergb[is_gold_iris, 2] = np.clip(ergb[is_gold_iris, 2] * 0.90, 0.0, 0.70)
    eye_d_arr = np.ones((1024, 1024, 4), dtype=np.float32)
    eye_d_arr[:, :, :3] = ergb
    eye_e_arr = np.ones((1024, 1024, 4), dtype=np.float32)
    eye_e_arr[:, :, :3] = ergb * 0.86
    out[f"{prefix}_Eye_D"] = (save_rgba_np(eye_d_arr, tex_dir / f"{prefix}_Eye_D.png"), True)
    out[f"{prefix}_Eye_E"] = (save_rgba_np(eye_e_arr, tex_dir / f"{prefix}_Eye_E.png"), True)

    # 5. Porcelain Skin (1024x1024) + Cycles AO
    sd = load_rgba_np(UPSCALE_DIR / "qm_skin_d_4x.png", size=(1024, 1024))
    srgb = sd[:, :, :3].copy()
    if ao_skin is not None:
        ao_s = box_blur_2d(resize_gray_np(ao_skin, (1024, 1024)), radius=4)
        srgb[:, :, 0] *= 0.86 + 0.14 * ao_s
        srgb[:, :, 1] *= 0.82 + 0.18 * ao_s
        srgb[:, :, 2] *= 0.83 + 0.17 * ao_s
    skin_d_arr = np.ones((1024, 1024, 4), dtype=np.float32)
    skin_d_arr[:, :, :3] = np.clip(srgb, 0.0, 0.95)
    skin_e_arr = np.ones((1024, 1024, 4), dtype=np.float32)
    skin_e_arr[:, :, :3] = skin_d_arr[:, :, :3] * 0.76
    out[f"{prefix}_Skin_D"] = (save_rgba_np(skin_d_arr, tex_dir / f"{prefix}_Skin_D.png"), True)
    out[f"{prefix}_Skin_E"] = (save_rgba_np(skin_e_arr, tex_dir / f"{prefix}_Skin_E.png"), True)

    return out


# ---------------------------------------------------------------------------
# Fast NumPy 4-Part FLVER Geometry Exporter (Blender 4.2 safe!)
# ---------------------------------------------------------------------------


def export_four_parts_master(
    mesh_objs: list[bpy.types.Object],
    bone_map: dict[str, str],
    target_bones: list[dict],
    name_to_idx: dict[str, int],
    resolve_material_fn,
    part_override_fn,
    export_dir: Path,
    global_scale: float,
    z_shift: float,
) -> dict:
    export_dir.mkdir(parents=True, exist_ok=True)
    parent_by_name = {
        b["name"]: (None if b["parent"] == -1 else target_bones[b["parent"]]["name"]) for b in target_bones
    }
    bone_part_lut = {b["name"]: bec.infer_bone_part(b["name"], parent_by_name) for b in target_bones}
    pre_xform = Matrix.Translation((0.0, 0.0, z_shift)) @ Matrix.Scale(global_scale, 4)

    part_data: dict[str, dict[str, dict]] = {p: {} for p in ("hd", "bd", "am", "lg")}
    stats = {p: {"verts": 0, "tris": 0, "mats": 0} for p in ("hd", "bd", "am", "lg")}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    pack_v = struct.Struct("<3f3f4f4f4B4B4f").pack
    bl_dir = bec.bl_to_nr_dir
    default_bidx = name_to_idx.get("Pelvis", 0)

    for mesh_obj in mesh_objs:
        eval_obj = mesh_obj.evaluated_get(depsgraph)
        me = eval_obj.to_mesh()
        try:
            me.transform(pre_xform @ mesh_obj.matrix_world)
            me.calc_loop_triangles()

            uv_name = (
                me.uv_layers.active.name
                if me.uv_layers.active
                else (me.uv_layers[0].name if me.uv_layers else None)
            )
            has_tangents = False
            if uv_name:
                try:
                    me.calc_tangents(uvmap=uv_name)
                    has_tangents = True
                except Exception:
                    has_tangents = False

            n_v, n_l = len(me.vertices), len(me.loops)
            v_co = np.empty(n_v * 3, dtype=np.float32)
            me.vertices.foreach_get("co", v_co)
            v_co = v_co.reshape((n_v, 3))
            l_vi = np.empty(n_l, dtype=np.int32)
            me.loops.foreach_get("vertex_index", l_vi)
            l_no = np.empty(n_l * 3, dtype=np.float32)
            me.loops.foreach_get("normal", l_no)
            l_no = l_no.reshape((n_l, 3))
            if has_tangents:
                l_tg = np.empty(n_l * 3, dtype=np.float32)
                me.loops.foreach_get("tangent", l_tg)
                l_tg = l_tg.reshape((n_l, 3))
                l_bs = np.empty(n_l, dtype=np.float32)
                me.loops.foreach_get("bitangent_sign", l_bs)
            else:
                l_tg = l_bs = None
            if uv_name:
                l_uv = np.empty(n_l * 2, dtype=np.float32)
                me.uv_layers[uv_name].data.foreach_get("uv", l_uv)
                l_uv = l_uv.reshape((n_l, 2))
            else:
                l_uv = None

            vg_names = [vg.name for vg in mesh_obj.vertex_groups]
            v_skin = []
            for v in me.vertices:
                acc: dict[int, float] = {}
                for g in v.groups:
                    if g.weight > 1e-4 and g.group < len(vg_names):
                        nr_bn = bone_map.get(vg_names[g.group])
                        if nr_bn is not None and nr_bn in name_to_idx:
                            bi = name_to_idx[nr_bn]
                            if bi <= 254:
                                acc[bi] = acc.get(bi, 0.0) + g.weight
                if not acc:
                    v_skin.append(((default_bidx, 0, 0, 0), (1.0, 0.0, 0.0, 0.0), "bd"))
                else:
                    top4 = sorted(acc.items(), key=lambda kv: kv[1], reverse=True)[:4]
                    tot = sum(w for _, w in top4)
                    bl = [bi for bi, _ in top4] + [0] * (4 - len(top4))
                    wl = [w / tot for _, w in top4] + [0.0] * (4 - len(top4))
                    ps = {"hd": 0.0, "bd": 0.0, "am": 0.0, "lg": 0.0}
                    for bi, w in top4:
                        ps[bone_part_lut[target_bones[bi]["name"]]] += w
                    vp = max(ps.items(), key=lambda kv: kv[1])[0]
                    v_skin.append(((bl[0], bl[1], bl[2], bl[3]), (wl[0], wl[1], wl[2], wl[3]), vp))

            mat_slots = [
                ms.material.name if ms.material else "Default" for ms in mesh_obj.material_slots
            ] or ["Default"]
            mat_cache = {}
            for mi, mname in enumerate(mat_slots):
                mspec, cull = resolve_material_fn(mesh_obj.name, mname)
                p_ovr = part_override_fn(mesh_obj.name, mname)
                mat_cache[mi] = (mspec, cull, p_ovr)

            n_t = len(me.loop_triangles)
            tri_loops = np.empty(n_t * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("loops", tri_loops)
            tri_loops = tri_loops.reshape((n_t, 3))
            tri_mats = np.empty(n_t, dtype=np.int32)
            me.loop_triangles.foreach_get("material_index", tri_mats)

            for ti in range(n_t):
                mi = int(tri_mats[ti]) if int(tri_mats[ti]) in mat_cache else 0
                mspec, cull, p_ovr = mat_cache[mi]
                l0, l1, l2 = int(tri_loops[ti, 0]), int(tri_loops[ti, 1]), int(tri_loops[ti, 2])
                vi0, vi1, vi2 = int(l_vi[l0]), int(l_vi[l1]), int(l_vi[l2])
                if p_ovr is not None:
                    part = p_ovr
                else:
                    p_cnt = {"hd": 0, "bd": 0, "am": 0, "lg": 0}
                    p_cnt[v_skin[vi0][2]] += 1
                    p_cnt[v_skin[vi1][2]] += 1
                    p_cnt[v_skin[vi2][2]] += 1
                    part = max(("hd", "am", "lg", "bd"), key=lambda p: p_cnt[p])

                mat_key = f"{mspec['name']}|{mspec['mtd']}|{int(cull)}"
                bucket = part_data[part].get(mat_key)
                if bucket is None:
                    bucket = {"mat_spec": mspec, "cull": cull, "verts": [], "indices": [], "v_dedup": {}}
                    part_data[part][mat_key] = bucket

                tri_out = []
                for li in (l0, l2, l1):
                    vi = int(l_vi[li])
                    co = v_co[vi]
                    px, py, pz = float(co[0]), float(co[2]), float(co[1])
                    no = l_no[li]
                    nx, ny, nz = bl_dir((float(no[0]), float(no[1]), float(no[2])))
                    if has_tangents:
                        tg = l_tg[li]
                        tx, ty, tz = bl_dir((float(tg[0]), float(tg[1]), float(tg[2])))
                        bs = float(l_bs[li])
                        tw = -bs if bs != 0.0 else 1.0
                    else:
                        tx, ty, tz, tw = 1.0, 0.0, 0.0, 1.0
                    if l_uv is not None:
                        u0 = float(l_uv[li, 0])
                        v0 = 1.0 - float(l_uv[li, 1])
                    else:
                        u0 = v0 = 0.0
                    bidxs, bwts, _ = v_skin[vi]
                    key = (vi, round(nx, 3), round(ny, 3), round(nz, 3), round(u0, 4), round(v0, 4))
                    ex = bucket["v_dedup"].get(key)
                    if ex is None:
                        nv = len(bucket["verts"])
                        bucket["v_dedup"][key] = nv
                        bucket["verts"].append(
                            pack_v(
                                px,
                                py,
                                pz,
                                nx,
                                ny,
                                nz,
                                tx,
                                ty,
                                tz,
                                tw,
                                u0,
                                v0,
                                u0,
                                v0,
                                255,
                                255,
                                255,
                                255,
                                bidxs[0],
                                bidxs[1],
                                bidxs[2],
                                bidxs[3],
                                bwts[0],
                                bwts[1],
                                bwts[2],
                                bwts[3],
                            )
                        )
                        tri_out.append(nv)
                    else:
                        tri_out.append(ex)
                bucket["indices"].extend(tri_out)
        finally:
            eval_obj.to_mesh_clear()

    for part in ("hd", "bd", "am", "lg"):
        buckets = list(part_data[part].values())
        assert buckets, f"Empty part {part}!"
        final_mats, final_meshes, chunks = [], [], []
        for bkt in buckets:
            midx = len(final_mats)
            final_mats.append(bkt["mat_spec"])
            nv, ni = len(bkt["verts"]), len(bkt["indices"])
            final_meshes.append(
                {"material_index": midx, "cull_backfaces": bkt["cull"], "vert_count": nv, "idx_count": ni}
            )
            chunks.append(b"".join(bkt["verts"]))
            chunks.append(struct.pack(f"<{ni}I", *bkt["indices"]))
            stats[part]["verts"] += nv
            stats[part]["tris"] += ni // 3
        stats[part]["mats"] = len(final_mats)
        (export_dir / f"{part}_geom.bin").write_bytes(b"".join(chunks))
        (export_dir / f"{part}_spec.json").write_text(
            json.dumps({"materials": final_mats, "meshes": final_meshes}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    tot_t = sum(s["tris"] for s in stats.values())
    tot_v = sum(s["verts"] for s in stats.values())
    print(f"[EXPORT MASTER] Total verts={tot_v}, tris={tot_t} | {json.dumps(stats)}")
    return stats


def render_master_showcase(
    mesh_objs: list[bpy.types.Object],
    tex_manifest: dict[str, dict],
    resolve_material_fn,
    out_dir: Path,
    tag: str,
) -> None:
    """Fast Blender EEVEE showcase render (Front, Upper Closeup, Back) to visually inspect
    every sculpted 3D ornament, hair taper, and 2K texture before launching Nightreign."""
    out_dir.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = 900
    scene.render.resolution_y = 1200
    scene.render.image_settings.file_format = "PNG"

    if scene.world is None:
        scene.world = bpy.data.worlds.new("ShowWorld")
    scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.14, 0.16, 0.20, 1.0)
        bg.inputs[1].default_value = 0.75

    # Studio 3-point lighting
    for nm, rot_deg, energy in [
        ("Key", (55, 0, -28), 2.8),
        ("Fill", (65, 0, 130), 1.4),
        ("Rim", (45, 0, 195), 1.6),
    ]:
        ld = bpy.data.lights.new(nm, "SUN")
        ld.energy = energy
        lo = bpy.data.objects.new(nm, ld)
        lo.rotation_euler = tuple(math.radians(a) for a in rot_deg)
        scene.collection.objects.link(lo)

    # Wire final 2K Albedo + Normal + Metallic onto meshes for authentic PBR+Toon preview
    loaded_imgs: dict[str, bpy.types.Image] = {}

    def load_img(stem: str, non_color: bool = False):
        key = f"{stem}_{int(non_color)}"
        if key not in loaded_imgs and stem in tex_manifest:
            im = bpy.data.images.load(tex_manifest[stem]["png"], check_existing=False)
            im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
            loaded_imgs[key] = im
        return loaded_imgs.get(key)

    for o in bpy.data.objects:
        if o.type == "MESH":
            o.hide_render = o not in mesh_objs

    for obj in mesh_objs:
        mspec, _ = resolve_material_fn(obj.name, "Default")
        mat = bpy.data.materials.new(name=f"PV_{obj.name}")
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        bsdf.inputs["Roughness"].default_value = 0.55
        alb_stem = Path(mspec["textures"][0]["path"]).stem
        met_stem = Path(mspec["textures"][1]["path"]).stem
        nrm_stem = Path(mspec["textures"][2]["path"]).stem
        im_a = load_img(alb_stem, False)
        if im_a:
            ta = nt.nodes.new("ShaderNodeTexImage")
            ta.image = im_a
            nt.links.new(ta.outputs["Color"], bsdf.inputs["Base Color"])
        im_m = load_img(met_stem, True)
        if im_m:
            tm = nt.nodes.new("ShaderNodeTexImage")
            tm.image = im_m
            nt.links.new(tm.outputs["Color"], bsdf.inputs["Metallic"])
        im_n = load_img(nrm_stem, True)
        if im_n:
            tn = nt.nodes.new("ShaderNodeTexImage")
            tn.image = im_n
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            nt.links.new(tn.outputs["Color"], sep.inputs["Color"])
            inv = nt.nodes.new("ShaderNodeMath")
            inv.operation = "SUBTRACT"
            inv.inputs[0].default_value = 1.0
            nt.links.new(sep.outputs["Blue"], inv.inputs[1])
            nt.links.new(inv.outputs["Value"], bsdf.inputs["Roughness"])
        obj.data.materials.clear()
        obj.data.materials.append(mat)

    cam_d = bpy.data.cameras.new("ShowCam")
    cam_d.lens = 58
    cam = bpy.data.objects.new("ShowCam", cam_d)
    scene.collection.objects.link(cam)
    scene.camera = cam

    # Compute center Z in current QM world coords (~0..2.23)
    zs = [(o.matrix_world @ v.co).z for o in mesh_objs for v in o.data.vertices]
    zmin, zmax = min(zs), max(zs)
    h = zmax - zmin
    shots = [
        (f"{tag}_front.png", (0.0, -h * 1.85, zmin + h * 0.52), (0.0, 0.0, zmin + h * 0.50)),
        (f"{tag}_upper.png", (0.12, -h * 0.72, zmin + h * 0.77), (0.0, -0.05, zmin + h * 0.75)),
        (f"{tag}_back.png", (0.0, +h * 1.85, zmin + h * 0.52), (0.0, 0.0, zmin + h * 0.50)),
    ]
    for fname, cloc, target in shots:
        cam.location = Vector(cloc)
        cam.rotation_euler = (Vector(target) - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(out_dir / fname)
        bpy.ops.render.render(write_still=True)
    print(f"[SHOWCASE] Rendered 3 studio previews in {out_dir}")
