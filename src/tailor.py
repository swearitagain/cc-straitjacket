"""Fit the existing white outfit to the character's neck and forearm in its original bind space."""

import numpy as np


def smooth(x):
    t = np.clip(x, 0, 1)
    return t * t * (3 - 2 * t)


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-10)


# smooth C1 replacement of max(x, 0) to avoid creases in surface normals
def ramp(x, half):
    a = np.clip((x + half) / (2 * half), 0, 1)
    return np.where(x > half, x, half * a * a)


def sleeve(pos, world, inner=0.78, side=0.47, shorten=0.62):
    # Deform the symmetrical inner panel, preserving the front contour near the knuckles.
    # Apply the same field to trim and bones; original upper sleeve and joint seams stay fixed.
    out = np.array(pos, float, copy=True).reshape(-1, 3)
    for sign, prefix in [(1, "L_"), (-1, "R_")]:
        m = sign * out[:, 0] > 0
        if not m.any():
            continue
        mirror = np.array([sign, 1.0, 1.0])
        origin = np.asarray(world[prefix + "Forearm"][0])
        d = unit((world[prefix + "Hand"][0] - origin) * mirror)
        n = unit(np.array([d[1], -d[0], 0]))
        k = np.cross(n, d)
        basis = np.stack([d, n, k], 1) * mirror[:, None]
        a, b, c = ((out[m] - origin) @ basis).T
        influence = smooth((a + 0.020) / 0.16)
        # Hold the heel of the hand open while compressing the fabric below it.
        g = np.where(c < 0, 1.0, smooth((b - 0.018) / 0.060))
        # The original bell ends beyond the fingers. Raise its opening toward the wrist.
        # Preserve the freely suspended tabs on the lower and rear edge of the sleeve.
        tail = 0.075 * smooth((b - 0.085) / 0.09)
        u = a - (shorten - tail) * ramp(a - 0.063, 0.024)
        v = b - inner * ramp(b - 0.040, 0.012) * influence
        w = c - side * np.sign(c) * ramp(abs(c) - 0.049, 0.010) * influence * (0.82 + 0.18 * g)
        out[m] = np.stack([u, v, w], 1) @ basis.T + origin
    return out.reshape(np.asarray(pos).shape)


def deform(v, fn):
    """Differentiate a smooth field for the correct normal and tangent, retaining UV and handedness."""
    p = v["p"].astype(float)
    h = 0.00001
    J = np.stack([(fn(p + d) - fn(p - d)) / (2 * h) for d in np.eye(3) * h], axis=-1)
    det = np.linalg.det(J)
    if det.min() < 0.04:
        raise ValueError(("Nonmonotonic fit", det.min(), p[det.argmin()]))
    old_t = v["tg"][:, :3].astype(float)
    n = unit(np.linalg.solve(J.transpose(0, 2, 1), v["n"][:, :, None])[:, :, 0])
    t = np.einsum("nij,nj->ni", J, old_t)
    t = unit(t - n * (n * t).sum(1)[:, None])
    v["n"] = n
    v["tg"][:, :3] = t
    v["p"] = fn(p)


def silver_piping(v, tri):
    """Relocate the independent bevel rings to the true raised back / scooped front collar edge.
    Preserve the 28 x 8 section topology and metal atlas. Avoid shooting back through the opening."""
    mask = v["p"][:, 1] > 1.505
    faces = mask[tri].all(1)
    assert mask.sum() == 896 and faces.sum() == 448 and (mask[tri].any(1) == faces).all()
    ids = np.flatnonzero(mask).reshape(28, 8, 4)
    # Measured triplets of left rim XYZ in mm. Mirror at both center points.
    edge = np.array(
        [
            [0, 1495, -129],
            [14, 1496, -127],
            [35, 1501, -115],
            [45, 1504, -104],
            [54, 1509, -89],
            [59, 1512, -74],
            [59, 1517, -59],
            [58, 1519, -46],
            [57, 1522, -35],
            [51, 1523, -23],
            [44, 1524, -13],
            [35, 1525, -4],
            [24, 1525, 3],
            [12, 1526, 7],
            [0, 1526, 9],
        ],
        float,
    )
    p = np.vstack([edge, edge[-2:0:-1] * [-1.0, 1.0, 1.0]]) / 1000.0
    t = unit(np.roll(p, -1, axis=0) - np.roll(p, 1, axis=0))
    u = unit(np.cross([0.0, 1.0, 0.0], t))
    q = unit(np.cross(t, u))
    angle = np.arange(8) * np.pi / 4
    normal = u[:, None] * np.cos(angle)[None, :, None] + q[:, None] * np.sin(angle)[None, :, None]
    pos = p[:, None] + 0.00145 * normal
    tg = unit(np.roll(pos, -1, axis=0) - np.roll(pos, 1, axis=0))
    for j, (i, k) in enumerate(((0, 0), (0, 1), (1, 1), (1, 0))):
        at = ids[:, :, j]
        v["p"][at] = np.roll(pos, (-i, -k), axis=(0, 1))
        v["n"][at] = np.roll(normal, (-i, -k), axis=(0, 1))
        v["tg"][at, :3] = np.roll(tg, (-i, -k), axis=(0, 1))
        v["tg"][at, 3] = 1
        U = np.broadcast_to(0.300 + (0.15 / 28) * (np.arange(28)[:, None] + i), (28, 8))
        V = np.broadcast_to(0.120 + (0.76 / 8) * (np.arange(8)[None, :] + k), (28, 8))
        v["uv"][at] = np.stack([U, V, U, V], 2)
    # Normals follow the positive cross product in the original NRHIRO_WW garment.
    tri[faces] = ids[:, :, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    assert np.max(np.linalg.norm(np.diff(v["p"][tri[faces]], axis=1), axis=2)) < 0.029
    return mask


def collar(v, tri, ornament):
    if ornament:
        piping = silver_piping(v, tri)
    y = v["p"][:, 1].astype(float).copy()
    # Keep the shoulder split (shared by AM and BD) precisely matched.
    m = y > 1.4339
    f = smooth((y - 1.464) / 0.040)

    def reshape(p):
        dst = p.copy()
        dst[:, 1] -= 0.019 * smooth((p[:, 1] - 1.434) / 0.072)
        return dst

    if m.any():
        vv = v[m]
        deform(vv, reshape)
        v[m] = vv
    h = f > 0
    if h.any():
        assert (v["i"][h, 0] == 15).all() and np.min(v["w"][h, 0]) > 0.999
        v["i"][h] = np.array([15, 37, 38, 0])
        v["w"][h] = np.stack([1 - 0.70 * f[h], 0.35 * f[h], 0.35 * f[h], np.zeros(h.sum())], 1)
