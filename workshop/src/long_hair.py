"""Reshape the original six hair meshes in bind space, preserving UVs, seams and part topology.

Inputs are the author's external workshop sources and the unmodified assembled outfits.
Distances use millimetres. Front locks and seven rear chains share the existing skeleton.
"""

import copy
import hashlib
import json
from pathlib import Path
import struct
import tempfile

import numpy as np
from scipy.spatial.transform import Rotation
from scipy.interpolate import PchipInterpolator, CubicSpline
from scipy.ndimage import gaussian_filter1d


def J(p):
    return json.loads(Path(p).read_bytes())


def H(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(p, data):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
    )


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1.0e-9)


def mix(x, a, b):
    y = np.clip((x - a) / (b - a), 0.0, 1.0)
    return y * y * (3.0 - 2.0 * y)


def world(rows):
    mats = []
    for b in rows:
        a = np.eye(4)
        a[:3, :3] = Rotation.from_quat(b["rotation"]).as_matrix() @ np.diag(b["scale"])
        a[:3, 3] = np.array(b["translation"]) * 1000
        mats.append(a if b["parent"] < 0 else mats[b["parent"]] @ a)
    return np.array(mats)


class Piece:
    def __init__(self, path):
        self.path = path
        buf = self.buf = bytearray(path.read_bytes())
        magic, n, s, t, u, c, f, flags = struct.unpack_from("<4s7I", buf)
        assert magic == b"CCM1" and s == 64 + 16 * t + 12 * u + 16 * c
        self.n = n
        self.s = s
        self.nt = t
        v = lambda dt, count, o: np.ndarray(
            (n, count), dt, buf, 32 + o, (s, np.dtype(dt).itemsize)
        )
        self.raw = v("u1", s, 0)
        self.xyz = v("f4", 3, 0)
        self.norm = v("f4", 3, 12)
        self.ids = v("u1", 4, 44)
        self.weights = v("f4", 4, 48)
        self.tan = v("f4", 4, 64)
        self.uv0 = v("f4", 3, 64 + 16 * t)
        self.uv1 = v("f4", 3, 76 + 16 * t)
        j = 32 + s * n
        self.tris = []
        for a in range(f):
            cnt = struct.unpack_from("<I", buf, j)[0]
            j += 4
            self.tris.append(np.ndarray((cnt // 3, 3), "<u4", buf, j))
            j += cnt * 4
        assert j == len(buf)

    @property
    def x(self):
        return self.xyz.astype("f8") * 1000


class Outfit:
    def __init__(self, key, workspace):
        self.models = workspace / "models"
        motion = self.models / "motion"
        art = workspace / "artifacts"

        self.k = key
        self.folder = motion / "outfits" / key
        self.spec = J(self.folder / "outfit.json")
        self.src = art / "build/motion/outfits" / key
        self.rig = J(self.src / (self.spec["profile"] + ".json"))
        self.pose = J(art / "outfits" / key / "pose.json")
        self.target = self.rig["target"]
        self.order = [b["name"] for b in self.target]
        self.rest = world(self.target)
        assert self.order in self.pose["partBoneOrders"]
        self.sm = self.pose["secondaryMotion"]
        self.chains = [
            g for g in self.sm["chains"] if g["name"].startswith("CC_BackHair_")
        ]
        assert len(self.chains) == 7
        self.back = np.array(
            [[self.order.index(q["bone"]) for q in g["nodes"]] for g in self.chains]
        )
        self.parts = {
            t: J(self.folder / f"parts/{t}.json") for t in ["bd", "hd", "am", "lg"]
        }
        self.hair = next(m for name, m in self.pieces("hd") if name == "CCS3_Hair")
        self.panels = {}
        i = 0
        for name, n, tri in J(self.folder / "panels.json")["hd"][3]:
            self.panels[name] = slice(i, i + n)
            i += n
        assert i == self.hair.n, (key, i, self.hair.n)

    def pieces(self, part):
        for desc in self.parts[part]["geometry"]:
            src = desc["source"]
            if not src.startswith("@"):
                yield desc["name"], Piece(self.models / src)

    def vertices(self, parts=("bd", "lg")):
        return {
            part + "/" + name: m.x for part in parts for name, m in self.pieces(part)
        }


def strand(a, m, name):
    s = a.panels[name]
    n = s.stop - s.start
    if name.startswith("Crown"):
        return None
    nc = next(
        k
        for k in [11, 13, 15, 9, 17]
        if n % k == 0
        and np.linalg.norm(m.xyz[s.start] - m.xyz[s.start + k - 1]) < 1.0e-6
    )
    return np.arange(s.start, s.stop).reshape(-1, nc)


SHIFT = {  # correction to the outer silhouette at each 30 mm band from 1590 down to 930
    "straitjacket": [
        0,
        6,
        18,
        28,
        37,
        42,
        43,
        43,
        41,
        37,
        34,
        35,
        34,
        30,
        24,
        18,
        14,
        13,
        11,
        10,
        9,
        8,
        7,
    ],
    "pilot": [
        0,
        6,
        17,
        27,
        36,
        43,
        48,
        48,
        47,
        45,
        41,
        36,
        31,
        27,
        24,
        20,
        17,
        14,
        10,
        8,
        6,
        5,
        4,
    ],
    "ashford": [
        0,
        1,
        3,
        8,
        19,
        26,
        33,
        38,
        41,
        43,
        41,
        36,
        32,
        29,
        24,
        21,
        17,
        14,
        11,
        7,
        4,
        3,
        2,
    ],
    "traveler": [
        0,
        0,
        3,
        9,
        20,
        31,
        39,
        44,
        46,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
        47,
    ],
    "chess_gown": [
        0,
        6,
        13,
        22,
        32,
        40,
        46,
        48,
        50,
        51,
        50,
        44,
        37,
        28,
        20,
        12,
        5,
        1,
        0,
        0,
        0,
        0,
        0,
    ],
    "gothic_witch": [
        0,
        5,
        15,
        26,
        35,
        41,
        44,
        45,
        43,
        39,
        36,
        34,
        29,
        26,
        21,
        14,
        8,
        3,
        1,
        0,
        0,
        0,
        0,
    ],
}
EXTERIOR = {
    "straitjacket": [
        165,
        181,
        198,
        210,
        224,
        234,
        237,
        237,
        235,
        231,
        228,
        231,
        232,
        230,
        226,
        221,
        218,
        218,
        218,
        226,
        228,
        230,
        232,
    ],
    "pilot": [
        163,
        180,
        198,
        213,
        231,
        246,
        255,
        257,
        256,
        255,
        251,
        245,
        239,
        235,
        232,
        230,
        231,
        230,
        231,
        233,
        240,
        245,
        248,
    ],
    "ashford": [
        161,
        175,
        177,
        195,
        216,
        231,
        239,
        242,
        244,
        246,
        245,
        241,
        237,
        237,
        234,
        230,
        226,
        225,
        225,
        227,
        236,
        244,
        247,
    ],
    "traveler": [
        157,
        166,
        178,
        191,
        208,
        226,
        235,
        242,
        245,
        250,
        251,
        252,
        253,
        254,
        255,
        256,
        257,
        258,
        259,
        260,
        261,
        262,
        263,
    ],
    "chess_gown": [
        161,
        176,
        191,
        206,
        224,
        241,
        250,
        257,
        262,
        264,
        265,
        263,
        261,
        260,
        264,
        268,
        279,
        293,
        313,
        329,
        344,
        358,
        362,
    ],
    "gothic_witch": [
        161,
        176,
        190,
        207,
        225,
        239,
        247,
        250,
        248,
        244,
        240,
        239,
        237,
        236,
        236,
        238,
        239,
        249,
        257,
        263,
        268,
        272,
        275,
    ],
}
LATERAL = {
    "straitjacket": [
        0,
        0,
        0,
        0,
        0,
        0,
        -1,
        0,
        2,
        3,
        4,
        5,
        5,
        3,
        0,
        -2,
        -4,
        -5,
        -6,
        -5,
        -3,
        -2,
        -1,
    ],
    "pilot": [
        0,
        0,
        0,
        0,
        0,
        0,
        -1,
        -2,
        -3,
        -4,
        -3,
        -2,
        0,
        3,
        5,
        6,
        8,
        8,
        6,
        4,
        4,
        2,
        1,
    ],
    "ashford": [
        0,
        0,
        0,
        0,
        0,
        2,
        6,
        10,
        12,
        11,
        8,
        4,
        1,
        -4,
        -9,
        -13,
        -15,
        -16,
        -16,
        -15,
        -13,
        -8,
        -5,
    ],
    "traveler": [0] * 23,
    "chess_gown": [
        0,
        0,
        1,
        3,
        5,
        9,
        13,
        17,
        20,
        23,
        26,
        27,
        26,
        23,
        19,
        13,
        7,
        4,
        3,
        2,
        1,
        0,
        0,
    ],
    "gothic_witch": [
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        -1,
        -2,
        -4,
        -6,
        -6,
        -6,
        -3,
        0,
        3,
        4,
        4,
        4,
        4,
        3,
        2,
    ],
}


def rear(name):
    return name.startswith(("Back ", "Nape ", "Fine ", "Comb ", "Sidecomb "))


def guide(vals):
    a = np.arange(1590, 929, -30)[::-1]
    assert len(a) == len(vals)
    return CubicSpline(
        a,
        gaussian_filter1d(np.asarray(vals[::-1], dtype=float), 0.65, mode="nearest"),
        bc_type="natural",
    )


def octread(encoded):
    xy = encoded[:, :2].astype(float) * 16 - 1
    z = 1.0 - abs(xy).sum(1)
    return unit(np.column_stack((xy - np.copysign(np.maximum(-z, 0)[:, None], xy), z)))


def octwrite(v):
    p = v / np.maximum(1.0e-10, np.abs(v).sum(1)[:, None])
    o = p[:, :2].copy()
    mask = p[:, 2] < 0
    o[mask] = np.copysign(1.0 - abs(o[mask, ::-1]), o[mask])
    return np.round(np.clip(128 * (o + 1), 0, 255)) / 2048


def map_band(key):
    exterior, correct, skew = [guide(q[key]) for q in (EXTERIOR, SHIFT, LATERAL)]

    def curve(xyz):
        x, y, z = xyz.T
        h = np.clip(y, 930.0, 1590.0)
        fac = mix(y, 1590, 1536)
        maxdepth = exterior(h)
        # Ashford has a real tied ribbon up to the nape. Preserve the exact socket and flow out from under it.
        if key == "ashford":
            fac *= mix(y, 1479, 1383)
        requested = np.maximum(0.0, correct(h)) * fac
        # Stop progressively on the inside. The positive depth derivative retains lock order even at the fold.
        A = {
            "gothic_witch": 0.61,
            "pilot": 0.61,
            "chess_gown": 0.56,
            "ashford": 0.53,
            "traveler": 0.56,
        }.get(key, 0.49)
        focus = z - maxdepth - 3.0
        t = 10.5
        warp = (
            A
            * t
            * (
                np.logaddexp(0, (focus + requested / A) / t)
                - np.logaddexp(0, focus / t)
            )
        )
        moved = xyz.copy()
        moved[:, 2] -= warp
        moved[:, 0] += skew(h) * mix(z, 85, 174) * fac
        if key == "gothic_witch":
            # Clear the stitched rear flounce, especially the fine left lock at the waist.
            moved[:, 2] += (
                14.0
                * mix(y, 1082.0, 969.0)
                * np.exp(-(((x + 92.0) / 53.0) ** 2))
                * mix(z, 140, 222)
            )
        return moved

    return curve


def distribute(a, m, src, mask):
    # Soft transfer of old thorax influence to the two local guide joints. Keep the skull, crown and temples intact.
    orig = m.weights.astype(float)
    b = m.ids.copy()
    strand = np.isin(b, a.back)
    ratio = (orig * strand).sum(1)
    spine = (orig * (b == 15)).sum(1)
    f = mix(src[:, 1], 1528.0, 1260.0)
    share = (0.50 + 0.43 * f) * mix(src[:, 2], 88.0, 168.0) * mix(ratio, 0.01, 0.46)
    share *= mask
    if a.k == "ashford":
        share *= 0.48 + 0.52 * mix(src[:, 1], 1495, 1368)
    if a.k == "chess_gown":
        share *= 1 - 0.37 * mix(src[:, 1], 1240, 1080)
    slack = spine * share
    weights = (
        orig
        + strand * orig * (slack / np.maximum(ratio, 1.0e-7))[:, None]
        - (b == 15) * slack[:, None]
    )
    weights = np.clip(weights, 0, 1)
    weights /= weights.sum(1)[:, None]
    # Same 8-bit normalized skinning layout as the original exported pieces.
    scaled = weights * 255
    q = np.floor(scaled + 1.0e-7).astype(int)
    count = 255 - q.sum(1)
    assert count.min() >= 0 and count.max() <= 3
    ranks = (scaled - q).argsort(axis=1)[:, ::-1]
    for i in range(3):
        use = count > i
        q[use, ranks[use, i]] += 1
    assert np.all(q.sum(1) == 255)
    changed = (slack > 0.00001) & mask
    m.weights[changed] = q[changed].astype("f4") / 255.0
    b[q == 0] = 0
    m.ids[changed] = b[changed]
    return orig


def tune(key, hair):
    data = copy.deepcopy(hair)
    for guide in data["physics"]["chains"]:
        if not guide["name"].startswith("CC_BackHair_"):
            continue
        i = int(guide["name"][-2:])
        wing = abs(i - 3) / 3.0
        # Stable roots and light, slightly asynchronous tips give the different layers their own timing.
        bias = [-0.06, 0.025, 0.06, -0.025, 0.032, 0.018, -0.038][i]
        guide["immobileVertical"] = 0.30 if key != "traveler" else 0.21
        guide["collisionIterations"] = 6
        for j, node in enumerate(guide["nodes"]):
            node["pull"] = round(
                [0.223, 0.181, 0.137, 0.108, 0.088, 0.076, 0.068][j]
                * (1 + bias - 0.06 * wing),
                6,
            )
            node["spring"] = round(
                [0.328, 0.367, 0.411, 0.447, 0.481, 0.508, 0.521][j]
                * (1 - 0.69 * bias + 0.035 * wing),
                6,
            )
            node["stiffness"] = round(
                [0.093, 0.068, 0.048, 0.036, 0.025, 0.019, 0.014][j]
                * (1 + 0.40 * bias),
                6,
            )
            node["gravity"] = round(
                [0.151, 0.202, 0.237, 0.260, 0.278, 0.283, 0.274][j]
                * (1 - 0.32 * bias),
                6,
            )
            node["immobile"] = round(
                [0.52, 0.42, 0.335, 0.259, 0.204, 0.153, 0.128][j] * (1 + 0.55 * bias),
                6,
            )
            margin = [0.82, 0.79, 0.84, 0.92, 0.98, 0.98, 0.91][j]
            node["maxAngle"] = [
                [16, 20],
                [19, 23],
                [22, 26],
                [24, 28],
                [27, 30],
                [30, 33],
                [33, 36],
            ][j]
            if key == "traveler":
                node["gravity"] = round(node["gravity"] * 1.10, 6)
                node["immobile"] = round(node["immobile"] * 0.83, 6)
                node["spring"] = round(node["spring"] * 1.08, 6)
                node["pull"] = round(node["pull"] * 0.85, 6)
            if key == "ashford" and j == 0:
                node["stiffness"] = 0.153
                node["pull"] = 0.31
                node["immobile"] = 0.64
            if key in ["gothic_witch", "chess_gown", "ashford"] and j >= 4:
                # Keep the bottom layer clear of the existing overskirt or raised bustle.
                margin = 1.035
                node["pull"] = round(node["pull"] * 1.24, 6)
                node["immobile"] = round(node["immobile"] * 1.24, 6)
                node["gravity"] = round(node["gravity"] * 0.80, 6)
            for fld in ("radiusBegin", "radiusEnd"):
                node[fld] = round(node[fld] * margin, 8)
    return data


def clear_shoulders(k, dest, workspace):
    a = Outfit(k, workspace)
    m = a.hair
    x = m.x
    z = bytearray(m.buf)
    cmask = np.zeros(m.n, dtype=bool)
    for name, ix in a.panels.items():
        if rear(name):
            cmask[ix] = True
    move = map_band(k)
    nx = move(x)
    nx[~cmask] = x[~cmask]
    sel = np.linalg.norm(nx - x, axis=1) > 1.0e-5
    # Differential of the same continuous 3-D map for every section, including the UV split.
    vv = x[sel]
    step = 0.012
    ds = np.stack(
        [(move(vv + v * step) - move(vv - v * step)) / (2 * step) for v in np.eye(3)],
        axis=2,
    )
    jac = np.linalg.det(ds)
    assert min(jac) > 0.23 and np.isfinite(ds).all()
    inv = np.swapaxes(np.linalg.inv(ds), 1, 2)
    norm = lambda x: unit((inv @ x[:, :, None])[:, :, 0])
    no = norm(m.norm[sel])
    ta = (ds @ m.tan[sel, :3, None])[:, :, 0]
    ta = unit(ta - no * (ta * no).sum(1)[:, None])
    uv = octread(m.uv1[sel])
    m.uv1[sel, :2] = octwrite(norm(uv))
    m.norm[sel] = np.round(no * 127) / 127
    m.tan[sel, :3] = np.round(ta * 127) / 127
    m.xyz[sel] = nx[sel] / 1000.0
    orig = distribute(a, m, x, cmask)
    old = np.ndarray((m.n, m.s), np.uint8, z, 32)
    assert (old[~cmask] == m.raw[~cmask]).all()
    assert (old[:, 80:92] == m.raw[:, 80:92]).all() and (
        old[:, 100:] == m.raw[:, 100:]
    ).all()
    assert np.isfinite(m.x).all() and (abs(m.weights.sum(1) - 1) < 1.0e-5).all()
    assert (m.ids < len(a.order)).all()
    assert (np.abs(x[:, 1] - m.x[:, 1]) < 1.0e-4).all()
    oldhair = J(a.folder / "hair.json")
    new = tune(k, oldhair)
    assert oldhair["bones"] == new["bones"]
    dest = Path(dest) / k
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "hd-3.ccmesh").write_bytes(m.buf)
    save(dest / "hair.json", new)
    prof = copy.deepcopy(a.pose)
    replacements = {
        c["name"]: c
        for c in new["physics"]["chains"]
        if c["name"].startswith("CC_BackHair_")
    }
    assert len(replacements) == 7
    prof["secondaryMotion"]["chains"] = [
        replacements.get(v["name"], v) for v in a.pose["secondaryMotion"]["chains"]
    ]
    assert len(prof["secondaryMotion"]["chains"]) == len(
        a.pose["secondaryMotion"]["chains"]
    )
    save(dest / "pose.json", prof)
    ix = cmask & (x[:, 1] < 1250) & (x[:, 2] > 116)
    mets = dict(
        outfit=k,
        vertices=m.n,
        rearVertices=int(cmask.sum()),
        changedPoints=int(sel.sum()),
        minJacobian=float(jac.min()),
        minZDelta=float((nx - x)[:, 2].min()),
        backShapeMM={},
        oldHead=H(m.path),
        newHead=H(dest / "hd-3.ccmesh"),
        maskSHA=hashlib.sha256(m.raw[~cmask].tobytes()).hexdigest(),
        tipChestWeight=None
        if not ix.any()
        else [
            float((ww * (m.ids == 15))[ix].sum(1).mean()) for ww in (orig, m.weights)
        ],
    )
    for yy in [1560, 1500, 1450, 1410, 1380, 1320, 1250, 1200, 1120, 1040, 1000]:
        ix = cmask & (abs(x[:, 1] - yy) < 15)
        if ix.any():
            mets["backShapeMM"][yy] = [
                np.percentile(q[ix, 2], [5, 50, 95]).round().astype(int).tolist()
                for q in (x, nx)
            ]
    save(dest / "shape.json", mets)
    print(
        k,
        "vertices",
        m.n,
        "moved",
        int(sel.sum()),
        round(float((nx - x)[:, 2].min()), 1),
        "mm",
        "upper",
        mets["backShapeMM"][1380],
        "tip",
        mets["backShapeMM"].get(1120),
        flush=True,
    )
    return a


# Heights and depths follow the clearance of each real collar and sleeve. -Z is forward in bind space.
# The lowest three guide points have nearly constant depth, even as the hair turns inward in front view.
FRONT = {
    "straitjacket": (
        [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        [-1, -9, -24, -43, -54, -60, -64, -67, -68, -69, -70, -71],
        1126,
    ),
    "pilot": (
        [0, 0, 1, 3, 3, 5, 5, 4, 2, 1, 0, 0],
        [-4, -16, -35, -53, -65, -73, -78, -80, -81, -82, -82, -83],
        1118,
    ),
    "ashford": (
        [0, 0, 2, 4, 6, 8, 8, 7, 3, 2, 1, 0],
        [-11, -27, -47, -69, -84, -94, -101, -103, -104, -104, -105, -105],
        1137,
    ),
    "traveler": (
        [2, 4, 7, 9, 9, 10, 9, 8, 6, 4, 2, 0],
        [-16, -28, -43, -60, -72, -80, -84, -86, -88, -90, -92, -92],
        1170,
    ),
    "chess_gown": (
        [0, 0, 1, 3, 4, 5, 5, 4, 3, 2, 1, 0],
        [-11, -22, -38, -53, -64, -71, -75, -78, -79, -79, -80, -80],
        1143,
    ),
    "gothic_witch": (
        [2, 3, 5, 6, 8, 10, 10, 8, 6, 3, 2, 0],
        [-17, -33, -59, -85, -102, -111, -114, -116, -116, -116, -116, -115],
        1132,
    ),
}
TIPS = {
    "straitjacket": 952.0,
    "pilot": 902.0,
    "ashford": 942.0,
    "chess_gown": 1005.0,
    "gothic_witch": 1032.0,
    "traveler": 1315.0,
}


def guide_front(k, side):
    offsets, depth, tip = FRONT[k]
    end = tip + (4 if side > 0 else -4)
    yy = np.array(
        [1494, 1465, 1436, 1405, 1378, 1350, 1313, 1276, 1241, 1214, 1170, 1128], float
    )
    yy[-3:] = np.array([1241, 1241, 1241]) + np.array([0.28, 0.67, 1.0]) * (end - 1241)
    # A straight, hanging lock clears the outer edge of the bust. Only the free point arcs inward.
    xx = np.array(
        [78, 83, 90, 99, 106, 112, 117, 120, 119, 114, 98, 68], float
    ) + np.asarray(offsets)
    xx += np.sin(np.linspace(0.1, 4.5, len(xx))) * side * 2.2
    zz = np.array(depth, float) + np.linspace(0, side * 2.3, len(xx))
    yy = np.r_[1635, 1570, 1531, yy]
    xx = np.r_[67, 72, 74.5, xx]
    zz = np.r_[34, 27, 13 if k != "gothic_witch" else 9, zz]
    assert np.all(np.diff(yy) < 0)
    fun = CubicSpline(yy[::-1], np.stack((xx * side, zz), 1)[::-1], bc_type="natural")

    def at(y):
        x, z = fun(np.clip(y, yy[-1], yy[0])).T
        return np.stack([x, y, z], axis=-1)

    return at, end


def frame_change(src, candidate, mesh, indices, scale):
    # A differentiable 3D map of each section. Recompute inverse-transpose normals, tangents and octahedral outlines.
    # Include the non-horizontal cross section, ensuring its plane remains square to the new guide.
    cc = src[:, :-1, :].mean(1)
    tang0 = unit(np.gradient(cc, axis=0))
    tang1 = unit(np.gradient(candidate, axis=0))
    w = np.cross(tang0, tang1)
    s = np.linalg.norm(w, axis=1)
    c = np.sum(tang0 * tang1, axis=1)
    assert np.all(c > 0.35), c.min()
    spin = Rotation.from_rotvec(unit(w) * np.arctan2(s, c)[:, None]).as_matrix()
    rel = src - cc[:, None, :]
    hrel = np.einsum("nij,nkj->nki", spin, rel) * scale[:, None, :]
    out = candidate[:, None] + hrel
    ii = indices.reshape(-1)
    # The section is rotated into the new normal plane; tangent scaling along the lock is measured locally.
    oldspeed = np.maximum(np.linalg.norm(np.gradient(cc, axis=0), axis=1), 0.00001)
    gain = np.linalg.norm(np.gradient(candidate, axis=0), axis=1) / oldspeed
    assert gain.min() > 0.18 and gain.max() < 4, (gain.min(), gain.max())
    shear = np.eye(3)[None] + (gain[:, None, None] - 1.0) * (
        tang0[:, :, None] * tang0[:, None, :]
    )
    jac = (spin @ shear) * scale[:, :, None]
    inv = np.swapaxes(np.linalg.inv(jac), 1, 2)

    def rotated(z, r):
        return unit(np.einsum("nij,nkj->nki", r, z.reshape(*indices.shape, 3))).reshape(
            -1, 3
        )

    nm = rotated(mesh.norm[ii], inv)
    tx = rotated(mesh.tan[ii, :3], jac)
    tx = unit(tx - (tx * nm).sum(1)[:, None] * nm)
    uv = octwrite(rotated(octread(mesh.uv1[ii]), inv))
    diff = np.linalg.norm((out - src), axis=2).ravel() > 1.0e-4
    # Keep the original seams. Quantization here is the actual FLVER layout.
    jj = ii[diff]
    mesh.xyz[jj] = out.reshape(-1, 3)[diff] * 0.001
    mesh.norm[jj] = np.round(nm[diff] * 127) / 127
    mesh.tan[jj, :3] = np.round(tx[diff] * 127) / 127
    mesh.uv1[jj, :2] = uv[diff]
    return out


def bind(mesh, ix, nodes, y0, ys, slot, side):
    # At the temples the root follows the head. Further down, both side strips and the primary lock follow
    # the same two adjacent hair joints. Preserve the UV seam and use the engine's four influences per vertex.
    x = np.interp(-ys, -y0, np.arange(len(nodes)))
    j = np.clip(np.floor(x).astype(int), 0, len(nodes) - 2)
    ratio = x - j
    hg = mix(ys, 1401.0, 1551.0)
    chest = (0.055 * mix(ys, 1530.0, 1446.0) * (1 - 0.92 * mix(ys, 1446.0, 1265.0))) * (
        1.0 - hg
    )
    total = 1 - hg - chest
    mass = np.stack([hg, chest, (1 - ratio) * total, ratio * total], axis=1)
    ids = np.column_stack(
        (np.full(len(ys), 38), np.full(len(ys), 15), nodes[j], nodes[j + 1])
    )
    q = mass * 255
    t = np.floor(q).astype(int)
    order = (q - t).argsort(axis=1)[:, ::-1]
    diff = 255 - t.sum(1)
    for j in range(3):
        mask = diff > j
        t[mask, order[mask, j]] += 1
    assert np.all(t.sum(1) == 255)
    order = (-t).argsort(axis=1)
    ids = np.take_along_axis(ids, order, axis=1)
    t = np.take_along_axis(t, order, axis=1)
    ids[t == 0] = 0
    sel = ys < 1535
    mesh.ids[ix[sel]] = ids[sel, None, :]
    mesh.weights[ix[sel]] = t[sel, None, :].astype("f4") / 255.0


def rehang(a, mesh, hair, profile):
    bounds = {}
    for side, letter, bone in ((1, "L", 12), (-1, "R", 17)):
        curve, end = guide_front(a.k, side)
        heights = np.linspace(1492, end + 8, 6)
        # More resolution around the collar, which moves differently to the free length.
        heights[1] -= 1.0
        heights[2] += 1.0
        guides = curve(heights)
        chain = next(
            q
            for q in hair["physics"]["chains"]
            if q["name"].endswith("_PB_bone" + str(bone))
            and q["name"].startswith("side_hair")
        )
        joints = np.array([a.order.index(n["bone"]) for n in chain["nodes"]])
        assert len(joints) == 5
        chain["immobileType"] = 1
        chain["immobileVertical"] = 0.24
        chain["collisionIterations"] = 6
        for j, n in enumerate(chain["nodes"]):
            i = joints[j]
            old = a.target[i]
            nm = n["bone"]
            par = old["parent"]
            pm = a.rest[par]
            parpt = pm[:3, 3] if j == 0 else guides[j - 1]
            newpos = (np.linalg.solve(pm[:3, :3], guides[j] - parpt) * 0.001).tolist()
            hair["bones"][nm]["translation"] = newpos
            next(t for t in profile["target"] if t["name"] == nm)["translation"] = (
                newpos
            )
            v = np.linalg.solve(a.rest[i, :3, :3], guides[j + 1] - guides[j]) * 0.001
            axisY = unit(v)
            x0 = np.array(n["limitAxisX"])
            axisX = unit(x0 - axisY * (x0 @ axisY))
            n.update(
                vector=v.tolist(), limitAxisY=axisY.tolist(), limitAxisX=axisX.tolist()
            )
            # Give the ends time to follow on a turn. Lower lengths respond independently on L and R.
            n["pull"] = round(
                [0.245, 0.171, 0.115, 0.082, 0.064][j] * (1 + 0.041 * side), 6
            )
            n["spring"] = round(
                [0.343, 0.400, 0.456, 0.501, 0.530][j] * (1 - 0.029 * side), 6
            )
            n["stiffness"] = round(
                [0.116, 0.086, 0.059, 0.039, 0.024][j] * (1 + 0.023 * side), 6
            )
            n["gravity"] = round(
                [0.079, 0.121, 0.162, 0.197, 0.204][j] * (1 - 0.035 * side), 6
            )
            n["immobile"] = [0.54, 0.39, 0.28, 0.19, 0.145][j]
            n["maxAngle"] = [[13, 17], [18, 23], [23, 26], [26, 31], [30, 35]][j]
            radii = [0.0085, 0.0100, 0.0105, 0.0086, 0.0062, 0.0032]
            n["radiusBegin"], n["radiusEnd"] = radii[j : j + 2]
        for index in [0, 1, 2, 4]:
            sl = a.panels[f"Temple {letter}-{index}"]
            cols = 17 if index == 0 else 13
            ix = np.arange(sl.start, sl.stop).reshape(-1, cols)
            src = mesh.x[ix]
            ctr = src[:, :-1].mean(1)
            y = ctr[:, 1]
            t = np.linspace(0.0, 1.0, len(ix))
            blend = mix(y, 1540.0, 1430.0)
            # The two smaller strands are folded into the main shape instead of stopping across the chest.
            ends = {0: end, 1: end + 45.0, 2: end + 14.0, 4: end + 90.0}
            goal = ends[index]
            dy = goal - y[-1]
            y1 = (
                y
                + dy * mix(y, 1490.0, y[-1]) * 0.34
                + dy
                * np.clip((1490.0 - y) / (1490.0 - y[-1]), 0, 1)
                * 0.66
                * mix(y, 1515, 1450)
            )
            target = curve(y1)
            spread = 1 - 0.48 * mix(t, 0.85, 1)
            lateral = {0: 0.0, 1: -5.5, 2: 6.4, 4: 9.2}[index] * spread
            thinZ = {0: 0.0, 1: -2.4, 2: 1.8, 4: 0.3}[index]
            target[:, 0] += side * (
                lateral
                + (np.sin(4.8 * t + index) * [1.5, 2.0, 2.6, 0.0, 2.5][index])
                * mix(y, 1480.0, 1290.0)
            )
            target[:, 2] += thinZ + np.sin(t * 5.2 + index + 0.8) * 1.4
            target[:, 0] += side * [0.0, -4.0, 3.0, 0.0, 3.0][index] * mix(t, 0.79, 1.0)
            target[:, 2] += [0.0, 0.8, 2.0, 0.0, -1.6][index] * mix(t, 0.74, 1.0)
            candidate = ctr * (1.0 - blend[:, None]) + target * blend[:, None]
            thick = np.ones((len(ix), 3))
            thick[:, 0] += blend * (
                [0.23, 0.09, 0.04, 0.0, -0.04][index] + 0.20 * mix(t, 0.56, 0.89)
            )
            thick[:, 2] -= 0.16 * blend
            frame_change(src, candidate, mesh, ix, thick)
            bind(mesh, ix, joints, heights[:5], candidate[:, 1], index, side)
        bounds[letter] = guides.round(2).tolist()
    # Keep guides coincident with their own rest skeleton and verify the full ancestry.
    m = world(profile["target"])
    for nm in ("L", "R"):
        for j, pt in enumerate(bounds[nm][:-1]):
            name = "PB_bone" + str((12 if nm == "L" else 17) + j)
            assert (
                np.max(
                    np.abs(
                        m[[b["name"] for b in profile["target"]].index(name), :3, 3]
                        - pt
                    )
                )
                < 0.011
            )
    return bounds


def tidy_rear(a, m, hair):
    k = a.k
    short = k == "traveler"
    gown = k == "chess_gown"
    ash = k == "ashford"
    witch = k == "gothic_witch"
    for name, sl in a.panels.items():
        if not name.startswith(("Back ", "Fine ")):
            continue
        cols = {780: 13, 1035: 15, 671: 11, 666: 9}[sl.stop - sl.start]
        ix = np.arange(sl.start, sl.stop).reshape(-1, cols)
        src = m.x[ix]
        ctr = src[:, :-1].mean(1)
        x, y, z = ctr.T
        t = np.linspace(0.0, 1.0, len(ix))
        # Recover the painted long grouped locks. A few shorter accents define their outside edges.
        primary = name.startswith("Back")
        if primary:
            d, j = map(int, name.split()[1].split("-"))
            size = [8, 7, 6][d]
            lane = j / (size - 1) * 2.0 - 1.0
            accent = np.sin(1.8 * j + d * 1.1)
            layer = [-10.0, 3.0, 10.0][d]
            offset = [51.0, 7.0, 24.0][d] + abs(lane) ** 1.65 * 75 + accent * 12
            if short:
                offset = [25.0, 8.0, 13.0][d] + abs(lane) * 24 + accent * 6
        else:
            if name.startswith("Fine flow"):
                j = int(name.split()[2])
                lane = [
                    -1.09,
                    -0.97,
                    -0.85,
                    -0.47,
                    -0.20,
                    -0.12,
                    0.02,
                    0.24,
                    0.54,
                    0.78,
                    0.91,
                    1.08,
                    -0.87,
                    0.42,
                ][j]
                accent = np.sin(j * 2.5 + 0.5)
                layer = 13.0 + accent * 2.0
                offset = [99, 140, 35, 138, 64, 30, 95, 56, 66, 98, 50, 121, 57, 33][j]
            else:
                sd, j = map(int, name.split()[1].rsplit("-", 1))
                lane = sd * [1.08, 0.93, 0.46, 0.17][j]
                accent = np.cos(2.4 * j + sd)
                layer = [1.0, 12.0, 8.0, 5.0][j]
                offset = [48.0, 62.0, 1.0, 92.0][j] + accent * 6
            if short:
                offset = offset * 0.38 + 4.0
        if witch:
            offset *= 0.70
        desired = TIPS[k] + offset
        # Do not push a lock into the skirt to make the length look more even.
        if gown or witch:
            desired = max(desired, y[-1] - 10.0)
        if short:
            desired = max(desired, y[-1] - 18.0)
        tipdelta = np.clip(desired - y[-1], -90.0, 65.0) * (0.92 if primary else 0.84)
        ynew = y + tipdelta * mix(y, 1435 if short else 1385, y[-1])
        ynew = np.where(y > 1468, y, ynew)
        if short:
            ynew = y + tipdelta * mix(t, 0.52, 1.0)
        join = mix(y, 1480.0 if ash else 1518.0, 1365.0 if short else 1310.0)
        phase = mix(ynew, 1405.0, TIPS[k] + 32.0)
        # Simplify long changes of direction across the central mass; reserve a soft flick for the last 15 percent.
        if gown:
            center = np.interp(
                ynew,
                [960, 1100, 1200, 1330, 1510, 1600],
                [-159, -152, -107, -50, -5, 0],
            )
        elif ash:
            center = -11.0 + 18.0 * phase
        elif short:
            center = -3.0 + 3.0 * phase
        elif k == "pilot":
            center = 5.0 - 12.0 * phase
        else:
            center = 1.0 + (-6.0 if witch else 2.0) * phase
        width = [101.0, 99.0, 109.0][d] if primary else 110.0
        if gown:
            width *= 1.03
        if short:
            width *= 0.91
        if ash:
            width = width * (0.79 + 0.24 * mix(ynew, 1440, 1140))
        fan = width * (0.97 + 0.095 * np.sin(phase * np.pi) + 0.035 * phase)
        lx = center + lane * fan + accent * 5.4 * np.sin(phase * 2.2)
        lx += mix(t, 0.78, 1.0) * (
            accent * 12.0 - lane * 9.0 + (5.0 if not primary else 0.0)
        )
        # Simplify shoulder break. Preserve clearance at flared bases.
        heights = [970, 1050, 1130, 1220, 1320, 1410, 1470, 1530, 1590]
        depths = {
            "straitjacket": [198, 193, 189, 186, 184, 182, 180, 174, 152],
            "pilot": [213, 203, 200, 197, 197, 193, 188, 177, 152],
            "ashford": [218, 199, 193, 188, 186, 191, 191, 166, 150],
            "traveler": [213, 208, 202, 200, 194, 188, 178, 166, 148],
            "gothic_witch": [271, 234, 213, 202, 198, 193, 185, 172, 151],
            "chess_gown": [343, 292, 245, 218, 208, 193, 183, 172, 151],
        }[k]
        cz = PchipInterpolator(heights, depths)(np.clip(ynew, 970, 1590))
        lz = (
            cz + layer + (1.7 + 1.5 * phase) * accent - (15.0 - 9.0 * phase) * (lane**2)
        )
        path = ctr.copy()
        fx = join * (0.74 if primary else 0.59)
        if gown:
            fx *= 0.85 - 0.63 * mix(ynew, 1220, 1050)
        if short:
            fx *= 0.42
        path[:, 0] = x + (lx - x) * fx
        fz = join * (0.56 if primary else 0.52)
        if gown or witch:
            fz *= 1 - mix(ynew, 1220 if gown else 1180, 1085)
        if ash:
            fz *= 1 - 0.70 * mix(ynew, 1130, 1050)
        if short:
            fz *= 0.45
        path[:, 2] = z + (lz - z) * fz
        path[:, 1] = ynew
        # A soft tangent from the back of the skull straight down to the shoulders.
        top = 0.0 if ash or short else 1.0
        path[:, 2] += (
            top
            * (
                9.5 * np.exp(-(((y - 1530) / 47.0) ** 2))
                - 3.0 * np.exp(-(((y - 1410) / 57.0) ** 2))
            )
            * mix(y, 1615, 1560)
            * mix(z, 85.0, 160.0)
        )
        # A small number of wider primary locks carry the outline farther into the lower third.
        widthChange = (
            (0.105 + 0.25 * mix(t, 0.57, 0.90))
            if primary and d == 1
            else ((0.055 + 0.125 * mix(t, 0.55, 0.90)) if primary and d == 0 else -0.10)
        )
        scale = np.ones((len(ix), 3))
        scale[:, 0] += join * widthChange
        scale[:, 2] -= join * (0.036 if primary else 0.115)
        frame_change(src, path, m, ix, scale)
    for ch in hair["physics"]["chains"]:
        if not ch["name"].startswith("CC_BackHair_"):
            continue
        idx = int(ch["name"][-2:])
        tempo = [0.87, 1.06, 0.96, 1.09, 0.93, 1.04, 0.90][idx]
        for j, nd in enumerate(ch["nodes"]):
            f = mix(j, 0.0, 4.0)
            nd["pull"] = round(nd["pull"] * (1 + (tempo - 1) * f), 6)
            nd["immobile"] = round(nd["immobile"] * (1.0 + f * (tempo - 0.92)), 6)
            nd["spring"] = round(nd["spring"] * (1.0 + f * (1.0 - tempo) * 0.55), 6)
            if j >= 4:
                nd["stiffness"] = round(nd["stiffness"] * 0.92, 6)


def hang_front(k, workspace, work):
    a = Outfit(k, workspace)
    v = work / "front" / k
    v.mkdir(parents=True, exist_ok=True)
    m = Piece(work / "clearance" / k / "hd-3.ccmesh")
    base = a.hair
    hh = J(work / "clearance" / k / "hair.json")
    pr = J(work / "clearance" / k / "pose.json")
    guides = rehang(a, m, hh, pr)
    tidy_rear(a, m, hh)
    # Native signed-byte decoding canonicalises -0.0 to +0.0. Store the same representation.
    for buf in (m.norm, m.tan):
        buf[buf == 0.0] = 0.0
    rr = {c["name"]: c for c in hh["physics"]["chains"]}
    pr["secondaryMotion"]["chains"] = [
        rr.get(c["name"], c) for c in pr["secondaryMotion"]["chains"]
    ]
    # Keep the skull, bangs, short temple wisps, eye area, UV and the exact render topology.
    for nm in ["Crown with original bangs", "Temple L-3", "Temple R-3"]:
        sl = a.panels[nm]
        assert np.array_equal(m.raw[sl], base.raw[sl]), nm
    for sl in (slice(80, 92), slice(100, 120)):
        assert np.array_equal(base.raw[:, sl], m.raw[:, sl])
    for g, f in zip(m.tris, base.tris, strict=True):
        assert np.array_equal(g, f)
    assert (
        np.all(m.ids < len(a.order)) and np.max(abs(m.weights.sum(1) - 1.0)) < 0.00001
    )
    assert np.isfinite(m.xyz).all()
    # Check UV seams on every section.
    maxgap = []
    for name, sl in a.panels.items():
        if name.startswith("Crown"):
            continue
        n = sl.stop - sl.start
        if name.startswith("Temple"):
            nc = 17 if n == 1292 else 13
        elif name.startswith(("Back", "Fine ")):
            nc = {780: 13, 1035: 15, 671: 11, 666: 9}[n]
        else:
            continue
        sec = m.x[sl].reshape(-1, nc, 3)
        maxgap.append(float(np.max(np.linalg.norm(sec[:, 0] - sec[:, -1], axis=1))))
    assert max(maxgap) < 0.01, max(maxgap)
    (v / "hd-3.ccmesh").write_bytes(m.buf)
    save(v / "pose.json", pr)
    save(v / "hair.json", hh)
    changed = np.linalg.norm(m.x - base.x, axis=1) > 0.0005
    save(
        v / "shape.json",
        dict(
            id=k,
            guides=guides,
            changed=int(changed.sum()),
            hairHash=H(v / "hd-3.ccmesh"),
            maxEdgeGapMM=max(maxgap),
            joints=[
                n["name"] for n, b in zip(pr["target"], a.pose["target"]) if n != b
            ],
        ),
    )
    print(
        k,
        int(changed.sum()),
        "front ends",
        guides["L"][-1],
        guides["R"][-1],
        round(max(maxgap), 6),
        flush=True,
    )


HEIGHTS = [
    1710,
    1660,
    1630,
    1600,
    1580,
    1560,
    1520,
    1480,
    1440,
    1400,
    1350,
    1300,
    1250,
    1200,
    1150,
    1100,
    1050,
    1000,
    940,
]
DEPTHS = {
    "straitjacket": [
        111,
        150,
        159,
        163,
        164,
        165,
        167,
        169,
        171,
        173,
        175,
        177,
        179,
        181,
        183,
        186,
        190,
        195,
        201,
    ],
    "pilot": [
        111,
        150,
        159,
        163,
        166,
        169,
        174,
        179,
        183,
        186,
        189,
        192,
        195,
        198,
        201,
        204,
        209,
        214,
        223,
    ],
    "ashford": [
        111,
        150,
        159,
        163,
        167,
        171,
        179,
        185,
        187,
        189,
        191,
        193,
        196,
        198,
        200,
        203,
        211,
        225,
        234,
    ],
    "traveler": [
        111,
        150,
        159,
        164,
        167,
        170,
        176,
        182,
        186,
        190,
        194,
        198,
        201,
        206,
        208,
        210,
        215,
        220,
        225,
    ],
    "chess_gown": [
        111,
        150,
        159,
        163,
        166,
        169,
        175,
        181,
        187,
        193,
        201,
        210,
        221,
        234,
        248,
        264,
        278,
        289,
        305,
    ],
    "gothic_witch": [
        111,
        150,
        159,
        163,
        166,
        170,
        178,
        185,
        191,
        196,
        199,
        201,
        204,
        209,
        217,
        234,
        256,
        271,
        286,
    ],
}
HEAD = [
    1.0,
    1.0,
    0.99,
    0.95,
    0.90,
    0.85,
    0.745,
    0.642,
    0.54,
    0.432,
    0.305,
    0.195,
    0.109,
    0.055,
    0.022,
    0.004,
    0.0,
    0.0,
    0.0,
]


def curve(vals):
    return PchipInterpolator(HEIGHTS[::-1], np.array(vals)[::-1])


def at(vals, y):
    return curve(vals)(np.clip(y, HEIGHTS[-1], HEIGHTS[0]))


def depth(k, y):
    return at(DEPTHS[k], y)


def lane_info(name):
    if name.startswith("Back "):
        d, j = map(int, name.split()[1].split("-"))
        n = [8, 7, 6][d]
        return (
            (j / (n - 1) * 2.0 - 1.0) * [0.95, 0.94, 1.04][d],
            [-13.0, -4.0, 1.8][d],
            np.sin(1.8 * j + d * 1.1),
            d,
        )
    if name.startswith("Fine flow "):
        j = int(name.split()[2])
        lane = [
            -0.78,
            -1.026,
            -0.53,
            -0.45,
            -0.235,
            0.05,
            0.266,
            0.515,
            0.585,
            0.71,
            0.914,
            0.827,
            -0.682,
            0.164,
        ][j]
        return lane, 5.4 + np.sin(j * 1.25) * 1.3, np.sin(j * 2.5 + 0.5), 3
    sd, j = map(int, name.split()[1].rsplit("-", 1))
    return (
        sd * [1.085, 0.98, 0.225, -0.396][j],
        [0.0, 2.0, 1.0, 1.0][j],
        np.cos(2.4 * j + sd),
        4,
    )


def weight_head(y):
    return at(HEAD, y)


def straighten(a, m, key, name, ix, hand=False):
    src = m.x[ix]
    ctr = src[:, :-1].mean(1)
    x, y, z = ctr.T
    v = ctr.copy()
    lane, layer, bias, d = lane_info(name)
    wing = abs(lane)
    short = key == "traveler"
    gown = key == "chess_gown"
    ash = key == "ashford"
    witch = key == "gothic_witch"
    ex = key in ("ashford", "traveler", "chess_gown", "gothic_witch")
    root = mix(y, 1650, 1510)
    # The original fine ribbons travel sideways underneath the large locks, then
    # surface abruptly. Keep their order from the nape right down to the ends.
    top = 0.5 + 0.5 * np.cos(np.pi * np.clip((y - 1440.0) / 200.0, 0, 1))
    width = 78.0 + top * 21.0 + 10.0 * mix(y, 1470, 1110)
    width *= 1.0 + 0.012 * bias
    if ash:
        width *= 0.77 + 0.23 * mix(y, 1440, 1200)
    if short:
        width *= 0.86
    if gown:
        width *= 1.0 - 0.06 * mix(y, 1470, 1130)
    off = np.zeros_like(y)
    if gown:
        off = at(
            [
                0,
                0,
                0,
                0,
                0,
                0,
                -2,
                -4,
                -6,
                -8,
                -11,
                -14,
                -17,
                -20,
                -23,
                -26,
                -29,
                -32,
                -35,
            ],
            y,
        )
    if ash:
        off = -9 * mix(y, 1610, 1470) + 12 * mix(y, 1460, 1100)
    if short:
        off = -2 * mix(y, 1600, 1440)
    s = np.linspace(0, 1, len(y))
    endFlare = mix(s, 0.79, 1.0) * (bias * (9.0 if d < 3 else 13.0) - lane * 6.0)
    tx = off + lane * width + bias * 4.6 * mix(y, 1580, 1220) + endFlare
    tx += 2.6 * np.sin(np.pi * mix(y, 1540, 1050)) * np.cos(5.0 * lane + 1.9 * d)
    # Maintain a rounded crown and let it descend into a narrow sheet.
    bow = at([78, 69, 64, 56, 51, 43, 31, 22, 16, 13, 12, 11, 10, 9, 8, 7, 6, 6, 6], y)
    tz = (
        depth(key, y)
        + layer
        - bow * min(1.08, wing * wing)
        + bias * (1.3 + 2.6 * mix(y, 1400, 1060))
    )
    if d == 2:
        tz += 1.4
    if d >= 3:
        tz -= 11.0 * mix(s, 0.18, 0.0)
    if key == "straitjacket":
        tz += (
            13.8
            * mix(wing, 0.52, 1.0)
            * mix(y, 1545, 1440)
            * (1.0 - mix(y, 1280, 1120))
        )
    if witch:
        tz += (
            5.0 * mix(wing, 0.55, 1.0) * mix(y, 1545, 1440) * (1.0 - mix(y, 1300, 1180))
        )
    if key == "pilot":
        tz += 3 * mix(y, 1510, 1420) * (1 - mix(y, 1250, 1120))
    # Keep the tied school ribbon, scarf and the fitted clearance above wide skirts.
    blendZ = mix(y, 1644, 1550)
    blendX = root
    if ash:
        blendZ *= mix(y, 1498, 1427)
        blendX *= mix(y, 1494, 1380)
    if short:
        blendZ *= mix(y, 1494, 1370)
        blendX *= mix(y, 1500, 1405)
    if witch:
        f = mix(y, 1240, 1086)
        blendZ *= 1.0 - f
        blendX *= 1.0 - f
    if ash:
        blendZ *= 1.0 - mix(y, 1190, 1070)
    if d >= 3 and not ex:
        blendX = mix(y, 1660, 1530)
    v[:, 0] += blendX * (tx - x)
    v[:, 2] += blendZ * (tz - z)
    scale = np.ones_like(v)
    scale[:, 0] -= 0.023 * blendX
    scale[:, 2] -= 0.11 * blendZ
    frame_change(src, v, m, ix, scale)


def short_shapes(a, m, key, name, ix):
    # Remain tangent to the scalp. Compress the ridges in the short and long
    # sections together so the highlights do not draw a step where they meet.
    src = m.x[ix]
    ctr = src[:, :-1].mean(1)
    x, y, z = ctr.T
    if name == "Comb 01":
        if key == "traveler":
            v = ctr.copy()
            v[:, 0] += 11.0 * np.exp(-(((y - 1558.0) / 39.0) ** 2))
            frame_change(src, v, m, ix, np.ones_like(v))
            return
        v = ctr.copy()
        w = mix(y, 1572, 1541)
        v[:, 0] += w * (-96 + 16 * mix(y, 1558, 1473) - x)
        v[:, 2] += w * (75 + 30 * mix(y, 1558, 1473) - z)
        frame_change(src, v, m, ix, np.ones_like(v))
        return
    if key in ("ashford", "traveler"):
        return
    if key == "gothic_witch" and name == "Comb 04":
        return
    pressure = mix(z, 86, 151) * mix(y, 1640, 1550)
    tgt = (
        depth(key, y)
        - 3.0
        - (x / 98.0) ** 2
        * at(
            [
                58.0,
                54,
                52,
                47,
                41,
                38,
                27,
                20,
                14,
                13,
                12,
                11,
                11,
                11,
                11,
                11,
                11,
                11,
                11,
            ],
            y,
        )
    )
    q = 8.0 * np.logaddexp(0, (z - tgt) / 8)
    v = ctr.copy()
    v[:, 2] -= q * pressure * 0.95
    v[:, 0] -= pressure * 0.05 * x
    if name.startswith("Comb ") and name not in ("Comb 00", "Comb 12"):
        f = mix(y, 1610, 1515) * mix(abs(x), 72.0, 100.0)
        v[:, 0] += f * (np.sign(x) * (90.0 + 1.6 * mix(y, 1560, 1500)) - v[:, 0])
        v[:, 2] += f * (111.0 + 19.0 * mix(y, 1560, 1490) - v[:, 2]) * 0.78
    scale = np.ones_like(v)
    scale[:, 2] -= 0.139 * pressure
    frame_change(src, v, m, ix, scale)


def reweight(a, m, key, nm, ix):
    if nm == "Comb 01":
        return
    y = m.x[ix][:, :-1, 1].mean(1)
    if nm.startswith(("Nape", "Sidecomb")):
        return
    shorter = nm.startswith("Comb ")
    if shorter and key in ("ashford", "traveler"):
        return
    head = weight_head(y)
    if key == "ashford":
        head = head * (1.0 - 0.36 * mix(y, 1550, 1460))
    if key == "traveler":
        head *= 1.0 - 0.18 * mix(y, 1550, 1460)
    if key == "chess_gown":
        head *= 1.0 - mix(y, 1440, 1210)
    if shorter:
        # Just the descending sections of the back cap, never the fringe.
        if nm in ("Comb 00", "Comb 12"):
            return
        neck = 1.0 - head
        ids = np.column_stack(
            (
                np.full(len(y), 38),
                np.full(len(y), 15),
                np.zeros(len(y)),
                np.zeros(len(y)),
            )
        )
        mass = np.stack([head, neck, np.zeros(len(y)), np.zeros(len(y))], 1)
    else:
        lane, layer, bias, d = lane_info(nm)
        ids_chain = a.back[int(np.clip(np.rint(3 + lane * 3), 0, 6))]
        node_y = a.rest[ids_chain, 1, 3]
        v = np.interp(-y, -node_y, np.arange(7))
        j = np.minimum(v.astype(int), 5)
        v -= j
        f = mix(y, 1560, 1430)
        body = (1 - head) * ((1 - f) + f * 0.033 * (1 - mix(y, 1390, 1150)))
        rest = 1 - head - body
        mass = np.stack([head, body, rest * (1 - v), rest * v], axis=1)
        ids = np.column_stack(
            (np.full(len(y), 38), np.full(len(y), 15), ids_chain[j], ids_chain[j + 1])
        )
    mass = np.maximum(mass, 0.0)
    mass /= mass.sum(1)[:, None]
    q = mass * 255
    t = np.floor(q).astype(int)
    order = (q - t).argsort(axis=1)[:, ::-1]
    diff = 255 - t.sum(1)
    assert np.all((diff <= 3) & (diff >= 0))
    for j in range(3):
        mask = diff > j
        t[mask, order[mask, j]] += 1
    assert np.all(t.sum(1) == 255)
    order = (-t).argsort(axis=1)
    ids = np.take_along_axis(ids, order, axis=1)
    t = np.take_along_axis(t, order, axis=1)
    ids[t == 0] = 0
    m.weights[ix] = t[:, None, :].astype("f4") / 255.0
    m.ids[ix] = ids[:, None, :]


def rerig(a, hair, pose):
    """Align the seven physical guides and angular constraints with the fall of the model."""
    k = a.k
    byname = {b["name"]: i for i, b in enumerate(pose["target"])}
    chains = [
        c for c in hair["physics"]["chains"] if c["name"].startswith("CC_BackHair_")
    ]
    assert len(chains) == 7
    labels = {b["name"]: b for b in pose["target"]}
    data = {}
    for c in chains:
        col = int(c["name"][-2:])
        lane = (col - 3) / 3.0
        idx = a.back[col]
        pts = a.rest[idx, :3, 3].copy()
        assert [a.order[n] for n in idx] == [node["bone"] for node in c["nodes"]]
        length = np.linalg.norm(c["nodes"][-1]["vector"]) * 1000.0
        y = np.r_[pts[:, 1], pts[-1, 1] - length]
        width = 98.0 + 10.0 * mix(y, 1490, 1170)
        if k == "ashford":
            width *= 0.72 + 0.28 * mix(y, 1480, 1190)
        if k == "traveler":
            width *= 0.87
        x = width * lane
        if k == "chess_gown":
            x += at(
                [
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    -2,
                    -4,
                    -6,
                    -8,
                    -11,
                    -14,
                    -17,
                    -20,
                    -23,
                    -26,
                    -29,
                    -32,
                    -35,
                ],
                y,
            )
        if k == "ashford":
            x += -8.0 + 12 * mix(y, 1460, 1100)
        if k != "traveler":
            x += mix(y, 1260.0, 960.0) * np.sin(1.4 * col + 0.6) * 4.8
        z = depth(k, y) - 4.0 - lane**2 * (8.5 + 7.0 * mix(y, 1430, 1505))
        if k == "straitjacket":
            z += lane**2 * (8.0 * mix(y, 1500, 1440))
        if k == "traveler":
            z += 4.0
        p = np.column_stack((x, y, z))
        data[c["name"]] = p.round(2).tolist()
        for j, node in enumerate(c["nodes"]):
            nm = node["bone"]
            b = labels[nm]
            parent = a.target[idx[j]]["parent"]
            anchor = pts[j - 1] if j else a.rest[parent, :3, 3]
            assert a.order[parent] == hair["bones"][nm]["parent"]
            rotation = a.rest[parent, :3, :3]
            local = (
                np.linalg.solve(rotation, (p[j] - (p[j - 1] if j else anchor))) * 0.001
            )
            assert (
                np.max(
                    abs(
                        np.linalg.solve(rotation, pts[j] - anchor) * 0.001
                        - b["translation"]
                    )
                )
                < 0.000001
            )
            b["translation"] = hair["bones"][nm]["translation"] = local.tolist()
            vec = np.linalg.solve(a.rest[idx[j], :3, :3], p[j + 1] - p[j]) * 0.001
            ny = unit(vec)
            nx = unit(np.array([ny[1], -ny[0], 0.0]))
            assert float(nx @ np.array(node["limitAxisX"])) > 0.6
            node.update(
                vector=vec.tolist(), limitAxisX=nx.tolist(), limitAxisY=ny.tolist()
            )
            # Keep the ends free. Limit only the sharp bend at the first segment.
            if j < 2:
                node["stiffness"] = round(
                    node["stiffness"] * (1.38 if j == 0 else 1.17), 6
                )
                node["pull"] = round(node["pull"] * (1.23 if j == 0 else 1.12), 6)
        for i, n in enumerate(c["nodes"][:-1]):
            assert (
                np.max(
                    abs(
                        np.asarray(n["vector"])
                        - hair["bones"][n["child"]]["translation"]
                    )
                )
                < 1.0e-6
            )
        mat = world(pose["target"])
        assert (
            np.max(abs(mat[[byname[n["bone"]] for n in c["nodes"]], :3, 3] - p[:-1]))
            < 0.01
        )
    cmap = {q["name"]: q for q in chains}
    pose["secondaryMotion"]["chains"] = [
        cmap.get(q["name"], q) for q in pose["secondaryMotion"]["chains"]
    ]
    return data


def shape_back(k, dest, workspace, work):
    a = Outfit(k, workspace)
    old = work / "front" / k
    src = Piece(old / "hd-3.ccmesh")
    m = Piece(old / "hd-3.ccmesh")
    hh = J(old / "hair.json")
    pr = J(old / "pose.json")
    paths = rerig(a, hh, pr)
    n = 0
    for nm, sl in a.panels.items():
        if not rear(nm):
            continue
        ix = strand(a, m, nm)
        if nm.startswith(("Back ", "Fine ")):
            straighten(a, m, k, nm, ix)
        elif nm.startswith(("Comb ", "Nape ", "Sidecomb ")):
            short_shapes(a, m, k, nm, ix)
        reweight(a, m, k, nm, ix)
        n += 1
    for buf in (m.norm, m.tan):
        buf[buf == 0.0] = 0.0
    for name, sl in a.panels.items():
        if not rear(name):
            assert np.array_equal(m.raw[sl], src.raw[sl]), name
        else:
            ix = strand(a, m, name)
            assert (
                np.max(np.linalg.norm(m.xyz[ix[:, 0]] - m.xyz[ix[:, -1]], axis=1))
                < 0.00001
            )
    for sl in (slice(80, 92), slice(100, 120)):
        assert np.array_equal(src.raw[:, sl], m.raw[:, sl])
    for g, f in zip(m.tris, src.tris, strict=True):
        assert np.array_equal(g, f)
    assert (
        np.all(m.ids < len(a.order)) and np.max(abs(m.weights.sum(1) - 1.0)) < 0.00001
    )
    assert np.isfinite(m.raw).all() and np.isfinite(m.xyz).all()
    out = dest / k
    out.mkdir(parents=True, exist_ok=True)
    (out / "hd-3.ccmesh").write_bytes(m.buf)
    save(out / "pose.json", pr)
    save(out / "hair.json", hh)
    changed = np.linalg.norm(m.x - src.x, axis=1) > 0.001
    save(
        out / "shape.json",
        dict(
            id=k,
            panels=n,
            changed=int(changed.sum()),
            hairHash=H(out / "hd-3.ccmesh"),
            frontUnchanged=True,
            guides=paths,
        ),
    )
    print(k, int(changed.sum()), flush=True)


def build(key, workspace, destination):
    if not __debug__:
        raise RuntimeError("Enable geometry validation")
    with tempfile.TemporaryDirectory(prefix="cc-hair-") as tmp:
        work = Path(tmp)
        clear_shoulders(key, work / "clearance", workspace)
        hang_front(key, workspace, work)
        shape_back(key, destination, workspace, work)
    return destination / key


def rebuild_parts(k, workspace, destination):
    """Rebuild every binding to the adjusted hair bones, with a single shared physics skeleton."""
    import assembly, character, outfits
    import os, shutil, time, zipfile
    from concurrent.futures import ThreadPoolExecutor
    from workio import mkdir, sha, unpack_file
    from inspect_part import inspect_part

    start = time.monotonic()
    a = Outfit(k, workspace)
    models = workspace / "models"
    base = workspace / "artifacts/outfits" / k
    archive = base / (a.spec["profile"] + ".zip")
    _, core, entries = assembly.collection("motion", model=models)
    origdir, o = entries[k]
    old = J(a.src / "build.json")
    assert old["sourceHash"] == assembly.source_hash(models, core, origdir, o)
    assert H(a.src / "portrait.png") == old["portrait"]
    stage = build(k, workspace, destination)
    cand = stage / archive.name
    before = J(base / "pose.json")
    after = J(stage / "pose.json")
    assert not before["skinIds"] and not after["skinIds"]
    diffnames = [
        i["name"]
        for i, j in zip(before["target"], after["target"], strict=True)
        if i != j
    ]
    expected = {"PB_bone" + str(i) for i in range(12, 22)}
    if (
        "guides" in J(stage / "shape.json")
        and "CC_BackHair_03" in J(stage / "shape.json")["guides"]
    ):
        expected.update(a.order[j] for j in a.back.ravel())
    assert set(diffnames) == expected, set(diffnames) ^ expected
    for oldb, newb in zip(before["target"], after["target"], strict=True):
        assert all(v == newb[f] for f, v in oldb.items() if f != "translation")
    assert all(
        before[f] == after[f] for f in before if f not in ("target", "secondaryMotion")
    )
    assert all(
        before["secondaryMotion"][f] == after["secondaryMotion"][f]
        for f in before["secondaryMotion"]
        if f != "chains"
    )
    x, y = [t["secondaryMotion"]["chains"] for t in (before, after)]
    assert [c["name"] for c in x] == [c["name"] for c in y]
    changed = [g["name"] for g, w in zip(x, y, strict=True) if g != w]
    assert len(changed) == 9 and all(
        n.startswith(("side_hair_", "CC_BackHair_")) for n in changed
    )
    with tempfile.TemporaryDirectory(prefix="hair-native-", dir=destination) as tmp:
        td = Path(tmp)
        parts = assembly.load_parts(models, origdir, o)
        # The old and new heads must agree both on the vertex layout and the portions belonging to the face.
        recipe = mkdir(td / "source")
        for leaf in ["physics", "outfitRig"]:
            shutil.copyfile(origdir / o[leaf], recipe / o[leaf])
        shutil.copyfile(stage / "hair.json", recipe / o["hairRig"])

        def build_character(model, core, root, desc, work):
            assert model == models and root == origdir and desc == o
            profile = character.build_character(core, recipe, desc, work)
            assert profile["secondaryMotion"] == after["secondaryMotion"]
            target = {r["name"]: r for r in after["target"]}
            for row in profile["target"]:
                q = target[row["name"]]
                assert all(v == q[f] for f, v in row.items() if f != "parent")
            shutil.copyfile(stage / "hd-3.ccmesh", work / "generated/hd-3.ccmesh")
            return profile

        jobs = {}
        reports = {}
        if o["parts"].get("lg", {}).get("removable", False):
            raw = build_character(models, core, origdir, o, td)
        else:
            jobs = outfits.merge_clothing(
                origdir, o, td, character_builder=build_character
            )
            raw = J(td / "pose.json")
        jointset = set(diffnames)
        for p in ("am", "bd", "lg"):
            for label, geom in a.pieces(p):
                referenced = {
                    a.order[i] for i in np.unique(geom.ids[geom.weights > 0.000001])
                }
                assert not referenced & jointset, (k, label, referenced & jointset)

        def emit(slot, level):
            name = f"{slot}_m_{o['sourceModel']}" + ("_l" if level == "far" else "")
            job = assembly.native_job(models, td, o, parts[slot], level, raw)
            if slot == "hd":
                assert job["materials"][3] == "CCS3_Hair" and sha(
                    Path(job["geometry"][3])
                ) == sha(stage / "hd-3.ccmesh")
                job["extendBounds"] = True
            result = assembly.build_part(td, name, job)
            src = old["parts"][name]
            for field in ("maps", "hands", "attachments", "tpf", "textures"):
                assert result[field] == src[field], field
            assert result["flver"] != src["flver"] and result["hkx"] != src["hkx"]
            assert [
                i
                for i, (x, y) in enumerate(
                    zip(src["geometry"], result["geometry"], strict=True)
                )
                if x != y
            ] == ([3] if slot == "hd" else [])
            jobs["parts/" + name + ".partsbnd.dcx"] = job

        todo = [s for s in (["hd", "bd", "am", "lg"] if not jobs else ["hd", "am"])]
        with ThreadPoolExecutor(3) as pool:
            pending = [
                pool.submit(emit, slot, level)
                for slot in todo
                for level in ("near", "far")
            ]
            for fut in pending:
                fut.result()
        with (
            zipfile.ZipFile(archive) as src,
            zipfile.ZipFile(td / archive.name, "w") as out,
        ):
            assert sha(td / "face.glb") == sha(src.read("face.glb"))
            assert json.loads((td / "skin.json").read_bytes()) == json.loads(
                src.read("skin.json")
            )
            assert set(jobs) == {q for q in src.namelist() if q.startswith("parts/")}
            for entry in src.infolist():
                name = entry.filename
                buf = (td / name).read_bytes() if name in jobs else src.read(entry)
                out.writestr(entry, buf)
        with zipfile.ZipFile(archive) as src, zipfile.ZipFile(td / archive.name) as out:
            assert out.testzip() is None and src.namelist() == out.namelist()
            delta = [e for e in out.namelist() if sha(src.read(e)) != sha(out.read(e))]
            assert set(delta) == set(jobs)
            for path, job in jobs.items():
                decoded = unpack_file(out, path, mkdir(td / "recheck"))
                part = Path(path).name[:2]
                inspect_part(decoded, part, None, job)
                f = J(decoded / "part.json")
                reports[path] = dict(
                    geometry=[q["sha256"] for q in f["meshes"]],
                    flver=f["flver"],
                    maps=[q["sha256"] for q in f["textures"]],
                    hkx=f["hkx"],
                )
            assert len(set(p["hkx"] for p in reports.values())) == 1
            for name, item in reports.items():
                if "_l." in name:
                    assert item["flver"] == reports[name.replace("_l.", ".")]["flver"]
        assert not cand.exists() or H(cand) == H(td / archive.name)
        if not cand.exists():
            os.replace(td / archive.name, cand)
        save(
            stage / "build.json",
            dict(
                id=k,
                changes=delta,
                geometry="CCS3_Hair",
                jointTranslations=diffnames,
                changedChains=changed,
                inputs=old["sourceHash"],
                base=H(archive),
                skin=H(cand),
                pose=H(stage / "pose.json"),
                parts=reports,
            ),
        )
        print(
            k,
            "verified",
            len(jobs),
            "parts",
            H(cand)[:12],
            round(time.monotonic() - start, 1),
            flush=True,
        )
