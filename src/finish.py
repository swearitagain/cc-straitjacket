"""A repeatable, non-destructive correction pass on CC's own Blender export.
Use the measured p2 guide transforms. Keep the helpers on the outer collision surface so their
radius includes the varying thickness of the hair sheet and sleeve. Outer trim travels with cloth.
"""

import numpy as np
import nr_skin_core as c
from mesh_io import meshes
import tailor
import retouch as fit


def apply(part, mat, v, t, w, offset):
    if part == "am" and mat in ("CCS3_Suit", "CCS3_Ornament"):
        tailor.deform(v, lambda x: fit.cuffs(x, w, 0.235, 0.018, 0.015))
    if part == "bd" and mat == "CCS3_Suit":
        mask = fit.tail_label(v, t)
        b = v[mask]
        tailor.deform(b, lambda x: fit.tidy_belt(x, 0.059, 0.009))
        v[mask] = b
    if part == "hd" and mat == "CCS3_Hair":
        rear, side = fit.hair_masks(v)
        b = v[rear]
        tailor.deform(b, lambda x: fit.drape(x, 0.255, 0.019))
        v[rear] = b
        b = v[side]
        tailor.deform(b, lambda x: fit.facet(x, 0.005, 0.014))
        v[side] = b
        n = v["n"].astype(float)
        tangent = v["tg"][:, :3].astype(float)
        tangent = tailor.unit(tangent - (tangent * n).sum(1)[:, None] * n)
        v["tg"][:, :3] = tangent
    v["p"] += offset


def postprocess(dst, target, offset):
    worlds = {b["name"]: (b["world_pos"], b["world_rot"]) for b in target}
    for part in ("hd", "bd", "am", "lg"):
        for mat, v, tri in meshes(dst, part, True):
            apply(part, mat, v, tri, worlds, offset)
            assert np.isfinite(v["p"]).all() and np.isfinite(v["w"]).all()
            assert np.max(abs((v["n"] * v["tg"][:, :3]).sum(axis=1))) < 0.0001
    # Relocate the complete human hierarchy consistently, leaving the four native motion roots intact.
    attached = set()
    for k, b in enumerate(target):
        p = b["parent"]
        if b["name"] in ("Pelvis", "Spine") or p in attached:
            attached.add(k)
            b["world_pos"] = (b["world_pos"] + offset).tolist()
    for k, b in enumerate(target):
        if b["name"] in ("Pelvis", "Spine"):
            p = target[b["parent"]]
            b["translation"] = c.qrot(c.qconj(p["world_rot"]), c.vsub(b["world_pos"], p["world_pos"]))
    fk = c.fk_world(target)
    assert max(np.linalg.norm(np.array(b["world_pos"]) - fk[b["name"]][0]) for b in target) < 2e-6
    print("Final Pelvis", fk["Pelvis"][0])
