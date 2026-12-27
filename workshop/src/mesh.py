"""CCM1 geometry access for garment authors. Positions are in metres, Y up, right-handed."""

from __future__ import annotations

import math
import struct

from workio import need, write


def frame_unit(vector):
    # These templates store normal and tangent directions as SNORM8.
    # Round once before attaching the mesh so source and engine readback agree exactly.
    return tuple(round(max(-1.0, min(1.0, v)) * 127.0) / 127.0 for v in vector)


class Garment:
    def __init__(self, path):
        self.path = path
        self.buf = bytearray(path.read_bytes())
        magic, n, s, t, u, c, f, flags = struct.unpack_from("<4s7I", self.buf)
        need(
            magic == b"CCM1"
            and 0 < n < 65535
            and flags == 0
            and s == 64 + 16 * t + 12 * u + 16 * c,
            "Bad CCM1 layout",
        )
        self.n, self.stride, self.nt, self.nu, self.nc = n, s, t, u, c
        index = 32 + n * s
        self.indices = []
        for _ in range(f):
            count = struct.unpack_from("<I", self.buf, index)[0]
            index += 4
            need(
                count % 3 == 0 and index + 4 * count <= len(self.buf),
                "Bad face set size",
            )
            self.indices.append((index, count))
            index += count * 4
        need(index == len(self.buf), "Bad CCM1 file size")

    def vertex(self, i):
        need(0 <= i < self.n, "Vertex index is outside the mesh")
        return 32 + self.stride * i

    def point(self, i):
        return struct.unpack_from("<3f", self.buf, self.vertex(i))

    def uv(self, i, layer=0):
        need(0 <= layer < self.nu, "No UV layer")
        return struct.unpack_from(
            "<3f", self.buf, self.vertex(i) + 64 + 16 * self.nt + 12 * layer
        )

    def weights(self, i):
        rec = struct.unpack_from("<4B4f", self.buf, self.vertex(i) + 44)
        return list(zip(rec[:4], rec[4:]))

    def triangles(self, level=0):
        start, count = self.indices[level]
        return struct.iter_unpack(
            "<3I", memoryview(self.buf)[start : start + count * 4]
        )

    def frame(self, i):
        pos = self.vertex(i)
        normal = struct.unpack_from("<3f", self.buf, pos + 12)
        tangents = [
            struct.unpack_from("<4f", self.buf, pos + 64 + j * 16)
            for j in range(self.nt)
        ]
        return normal, tangents

    def move(self, i, xyz, normal=None, tangents=None):
        pos = self.vertex(i)
        need(
            len(xyz) == 3 and all(math.isfinite(v) and abs(v) < 10 for v in xyz),
            "Unexpected bind coordinate",
        )
        struct.pack_into("<3f", self.buf, pos, *xyz)
        if normal is not None:
            need(abs(math.hypot(*normal) - 1) < 1e-4, "Normal must be a unit vector")
            struct.pack_into("<3f", self.buf, pos + 12, *frame_unit(normal))
        if tangents is not None:
            need(len(tangents) == self.nt, "Tangent count differs")
            for j, vec in enumerate(tangents):
                need(
                    abs(math.hypot(*vec[:3]) - 1) < 1e-4 and abs(vec[3]) == 1,
                    "Invalid tangent",
                )
                struct.pack_into(
                    "<4f", self.buf, pos + 64 + j * 16, *frame_unit(vec[:3]), vec[3]
                )

    def save(self, path=None):
        write(path or self.path, self.buf)


def unit(xyz):
    d = math.hypot(*xyz)
    need(d > 1.0e-8, "Zero vector")
    return tuple(v / d for v in xyz)


def lengthen_hem(mesh, millimetres):
    """A simple extension example: keep the attachment fixed and stretch just the lower end."""
    need(0 < millimetres <= 25, "Small positive hem extension required")
    ys = [mesh.point(i)[1] for i in range(mesh.n)]
    base = min(ys)
    reach = (max(ys) - base) * 0.45
    need(reach > 0.015, "Choose a taller panel")
    pivot = base + reach
    updated = 0
    for i, y in enumerate(ys):
        if y >= pivot:
            continue
        t = (pivot - y) / reach
        x, y, z = mesh.point(i)
        scale = 1 + 2 * 0.001 * millimetres * t / reach
        norm, tangents = mesh.frame(i)
        nx, ny, nz = norm
        n = unit((nx, ny / scale, nz))
        adjusted = []
        for a, b, c, w in tangents:
            t1 = (a, b * scale, c)
            d = sum(k * j for k, j in zip(n, t1))
            v = unit([j - d * k for j, k in zip(t1, n)])
            adjusted.append((*v, w))
        mesh.move(i, (x, y - 0.001 * millimetres * t * t, z), n, adjusted)
        updated += 1
    return updated
