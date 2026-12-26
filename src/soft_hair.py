"""Smooth transition from head yaw to the independently simulated lower locks.
Inputs are the original artist's UV islands, not the welds of the postprocess."""

import numpy as np
from mesh_io import meshes
from paths import MASTER as old
import tailor
from tailor import smooth
from hairmap import groups

_, ov, ot = list(meshes(old / "export", "hd"))[3]
component = groups(ov, ot)


# Shape an outer coat, two lower side locks, a center lock and the inner lining separately.
# End taper and stagger are measured in m. Upper 15 cm near the scalp stays unmodified.
def shape(p, island):
    q = p.copy()
    x, y, z = p.T
    r = smooth((1.52 - y) / 0.15)
    tail = smooth((1.235 - y) / 0.20)
    low = smooth((1.34 - y) / 0.325)
    tip = smooth((1.17 - y) / 0.155)
    if island == 0:
        w = smooth((1.505 - y) / 0.14) * (1 - smooth((1.36 - y) / 0.17))
        q[:, 0] *= 1.0 + 0.10 * w - 0.12 * tail
        q[:, 0] += 0.004 * low * np.sin(16 * (y - 1.20) + 7 * x)
        q[:, 1] += (
            tail * (0.011 + 0.015 * np.cos(87 * x + 0.48) + 0.008 * np.sin(158 * x + 13 * z)) + tip * 0.014
        )
        q[:, 2] += 0.007 * r + 0.010 * low * np.cos(79 * x + 2 * y) - 0.012 * tip
    if island in (1, 8):
        sign = 1 if island == 8 else -1
        q[:, 0] += sign * (0.007 * low + 0.024 * tip + 0.006 * r * np.sin((y - 1.12) * 16))
        q[:, 1] -= tail * (0.012 - 0.009 * sign + 0.009 * np.cos(116 * x))
        q[:, 2] += 0.010 * low + 0.007 * r
    if island in (2, 4):
        q[:, 0] *= 1 - 0.16 * tail
        q[:, 0] += (0.010 if island == 4 else -0.009) * low
        q[:, 1] += tail * (
            (-0.043 if island == 4 else 0.006) + 0.019 * np.sin(119 * x + 6 * z) + 0.007 * np.cos(212 * x)
        )
        q[:, 2] += r * 0.007 + low * (0.018 if island == 4 else 0.002)
    if island in (11, 12):
        # Tiny disconnected lower islands follow the same outer contour as the coat.
        return shape(p, 0)
    return q


def weights(v, margin=0.0):
    x, y, z = v["p"].astype(float).T
    m = np.isin(component, [0, 1, 2, 4, 8, 11, 12]) & (y < 1.585)
    # Interpolate over a broad length, so a looking turn does not shear the nape.
    # A slightly quicker turn-in near the face keeps inner edges clear of the collar.
    spread = smooth((z - 0.105) / 0.117)
    head_frac = smooth((y - (1.305 - 0.056 * spread + margin)) / (0.273 + 0.056 * spread - margin))
    original_x = ov["p"][:, 0].astype(float)
    original_y = ov["p"][:, 1].astype(float)
    width = np.interp(
        original_y,
        [0.95, 1.05, 1.14, 1.26, 1.34, 1.42, 1.51, 1.57],
        [0.173, 0.178, 0.197, 0.180, 0.148, 0.121, 0.086, 0.072],
    )
    lane = original_x / width
    # Maintain layering during changes of direction. Inner and outer locks have different guides.
    lane = np.where(component == 2, lane * 0.78, lane)
    lane = np.where(component == 4, lane * 0.60, lane)
    lane = np.where(component == 1, lane * 0.61 - 0.36, lane)
    lane = np.where(component == 8, lane * 0.61 + 0.36, lane)
    q = np.clip(lane[m], -1.0, 1.0) * 3 + 3
    l = np.minimum(q.astype(int), 5)
    u = q - l
    row = np.clip((1.496 - y[m]) / 0.072 - 0.36, 0.0, 6.0)
    k = np.minimum(row.astype(int), 5)
    t = row - k
    # A barycentric patch uses a maximum of 3 dynamic influences, leaving a continuous Head slot.
    ids = 93 + 7 * l + k
    lo = u + t <= 1.0
    w0 = np.where(lo, 1.0 - u - t, u + t - 1.0)
    wa = np.where(lo, u, 1 - t)
    wb = np.where(lo, t, 1 - u)
    a = head_frac[m]
    ids = np.stack([np.full(len(k), 38), np.where(lo, ids, ids + 8), ids + 7, ids + 1], 1)
    wt = np.stack([a, w0 * (1.0 - a), wa * (1.0 - a), wb * (1.0 - a)], 1)
    wt[wt < 0.0001] = 0.0
    order = np.argsort(-wt, axis=1)
    v["i"][m] = np.take_along_axis(np.where(wt > 0, ids, 0), order, axis=1)
    v["w"][m] = np.take_along_axis(wt / wt.sum(axis=1)[:, None], order, axis=1)


def sculpt(dst, phys):
    for mat, v, t in meshes(dst, "hd", True):
        if mat != "CCS3_Hair":
            continue
        for island in (0, 1, 2, 4, 8, 11, 12):
            mask = component == island
            a = v[mask]
            tailor.deform(a, lambda p: shape(p, island))
            v[mask] = a
        weights(v)
        assert np.max(abs(v["w"].sum(1) - 1.0)) < 1e-6
        print("Coat depth/width/length", np.round(v["p"].max(0) - v["p"].min(0), 4))
    for ch in phys["chains"]:
        if not ch["name"].startswith("CC_BackHair"):
            continue
        lane = int(ch["name"][-2:])
        times = [0.92, 1.08, 1.04, 0.95, 1.04, 1.08, 0.92][lane]
        outer = abs(lane - 3) / 3
        ch["immobileVertical"] = 0.915 - 0.045 * outer
        for j1, node in enumerate(ch["nodes"]):
            f = node["boneRatio"]
            # Controlled roots with low bounce, independent response times along the hanging edges.
            node.update(
                pull=(0.365 - 0.235 * f) * times,
                stiffness=(0.176 - 0.119 * f) * times,
                spring=(0.278 + 0.076 * f) * times,
                gravity=(0.055 + 0.146 * f) * (1 + 0.06 * outer),
                immobile=0.895 - 0.11 * f - 0.036 * outer,
                maxAngle=[12 + 15 * f, 15 + 14 * f],
                radiusBegin=0.0215 + 0.007 * np.sin(f * 2.85),
                radiusEnd=0.022 + 0.007 * np.sin(f * 2.85),
            )
