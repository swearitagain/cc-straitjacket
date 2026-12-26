"""Close the existing eyelids without changing vertex order, topology or the other poses.

Coordinates are measured in millimetres. All corrections apply only to Blink and Fall.
"""
import numpy as np
from scipy.spatial import cKDTree


def magnitude(vectors):
    return np.linalg.norm(vectors, axis=-1)


def cross_products(points, triangles):
    a, b, c = points[triangles].transpose(1, 0, 2)
    return np.cross(b - a, c - a)


def cage(head, source, face, triangles):
    """Meet on a common crease and taper a sub-millimetre overlap to zero at either end."""
    target = face.copy()
    islands = head.islands['CCS3_Face']
    skin = np.flatnonzero(islands == 0)
    tree = cKDTree(source[skin])
    lo, hi = head.terminal
    locked = []
    for loop, sign in ((head.top, -1.), (head.bottom, 1.)):
        distance, index = tree.query(source[loop] * (-1, 1, 1))
        if np.max(distance) >= .03:
            raise ValueError('Eyelid topology has changed')
        for edge in [np.asarray(loop), skin[index]]:
            xx = np.abs(source[edge, 0])
            u = np.clip((xx - lo) / (hi - lo), 0., 1.)
            arc = np.sin(np.pi * u)
            ztop, zbottom = [np.interp(xx, row[:, 0], row[:, 2]) for row in head.lids]
            target[edge, 1] = 1567.22 + 6.08 * u - 4.25 * arc + sign * .19 * np.minimum(1., 3.75 * arc)
            target[edge, 2] = .55 * ztop + .45 * zbottom - 1.1 * arc + sign * .025 * arc
            locked.extend(edge)

    # Retain part of the natural lash relief before resolving folded faces.
    lashes = np.isin(islands, [2, 3, 13, 14])
    target[lashes] += .038 * (source[lashes] - target[lashes])
    return project(source, target, triangles, (islands == 0) | lashes, locked, margin=.08)


def project(source, target, triangles, mask, locked, margin):
    """Keep a positive signed area at every point of the linear morph.

    Area projected onto each original triangle normal is quadratic in morph weight.
    Find the minimum and apply a short area-gradient correction at that weight.
    Duplicate vertices at UV seams share a single correction.
    """
    _, first, reverse = np.unique(np.round(source, 5), axis=0, return_index=True, return_inverse=True)
    mobility = np.ones_like(source[first])
    # Preserve lid closure. At the inner corner permit limited X and depth relief only.
    mobility[reverse[locked]] = np.where(
        (np.abs(source[locked, 0]) < 23.45)[:, None], [.015, 0., .5], 0.
    )
    selected = triangles[mask[triangles[:, 0]]]
    selected = selected[np.any(magnitude(source[selected] - target[selected]) > 1.e-7, axis=1)]
    indices = reverse[selected]
    original = source[first]
    current = target[first].copy()
    normals = cross_products(original, indices)
    sizes = magnitude(normals)
    if sizes.min() <= 1.e-10:
        raise ValueError('Degenerate triangle in input geometry')
    normals /= sizes[:, None]

    def signed_ratio(points):
        return np.sum(cross_products(points, indices) * normals, axis=1) / sizes

    for _ in range(190):
        final = signed_ratio(current)
        half = signed_ratio((original + current) * .5)
        a = 2 * (1. + final - 2 * half)
        b = final - 1. - a
        weight = np.where(a > 1.e-9, np.clip(-b / (2 * np.maximum(1.e-10, a)), 0, 1), 1.)
        weight = np.where((weight > 1.e-4) & (weight < 1.), weight, 1.)
        minimum = 1. + weight * (b + a * weight)
        bad = np.flatnonzero(minimum < margin)
        if len(bad) == 0:
            return current[reverse]

        t = weight[bad, None, None]
        active = indices[bad]
        points = original[active] * (1 - t) + current[active] * t
        v1, v2, v3 = points.transpose(1, 0, 2)
        n = normals[bad]
        grad = np.stack([np.cross(v2 - v3, n), np.cross(v3 - v1, n), np.cross(v1 - v2, n)], axis=1)
        grad *= mobility[active]
        increase = (margin * 1.08 - minimum[bad]) * sizes[bad]
        norm = np.sum(grad * grad / np.maximum(mobility[active], 1.e-12), axis=(1, 2))
        corrections = grad * (increase / np.maximum(norm, 1.e-10))[:, None, None] / t
        steps = np.zeros_like(current)
        np.add.at(steps, active.ravel(), corrections.reshape(-1, 3))
        counts = np.bincount(active.ravel(), minlength=len(current))
        current += .84 * steps / np.maximum(1., counts)[:, None]
    raise ValueError('Signed-area correction did not converge')
