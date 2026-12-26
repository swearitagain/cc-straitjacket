"""Final profile-space clearance targeting the original jacket strap, sleeves and two hair layers."""

import numpy as np
from tailor import smooth, unit, ramp


def tail_label(v, t):
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse import coo_matrix

    verts, inv = np.unique(v["p"].round(5), axis=0, return_inverse=True)
    f = inv[t]
    mat = coo_matrix((np.ones(f.size), (f.ravel(), f[:, [1, 2, 0]].ravel())), shape=(len(verts),) * 2)
    n, cb = connected_components(mat, directed=False)
    rows = cb[inv]
    label = rows[v["p"][:, 2].argmin()]
    mask = rows == label
    assert mask.sum() == 98
    return mask


def tidy_belt(p, back=0.061, up=0.009):
    x, y, z = p.T
    a = smooth((-x - 0.072) / 0.044)
    return np.stack([x, y + a * up, z + a * back], 1)


def facet(p, dx=0.013, dz=0.004):
    x, y, z = p.T
    a = smooth((1.415 - y) / 0.140)
    return np.stack([x - np.sign(x) * a * dx, y, z - a * dz], 1)


def drape(p, shrink=0.20, back=0.012):
    x, y, z = p.T
    a = smooth((1.48 - y) / 0.17)
    out = smooth((abs(x) - 0.031) / 0.105)
    return np.stack([x * (1 - shrink * a), y, z + out * a * back], 1)


def cuffs(pos, world, thin=0.24, medial=0.018, depth=0.016):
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
        f = smooth((a - 0.012) / 0.092)
        med = smooth((b + 0.018) / 0.086)
        # Keep the outer contour and width of the opening, trim only the fabric over the hip flexors.
        b2 = b - f * (medial * med + thin * ramp(b - 0.035, 0.012))
        c2 = c + f * (depth * smooth((-c - 0.003) / 0.070) + thin * ramp(-c - 0.042, 0.016))
        out[m] = np.stack([a, b2, c2], 1) @ basis.T + origin
    return out.reshape(np.asarray(pos).shape)


def hair_masks(v):
    rear = (((v["i"] >= 93) & (v["i"] <= 141)) & (v["w"] > 0)).any(1)
    side = (((v["i"] >= 83) & (v["i"] <= 92)) & (v["w"] > 0)).any(1)
    return rear, side
