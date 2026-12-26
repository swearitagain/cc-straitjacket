import json
import numpy as np

name = "CC_Straitjacket"


def j(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


dt = np.dtype(
    [("p", "<3f"), ("n", "<3f"), ("tg", "<4f"), ("uv", "<4f"), ("color", "4u1"), ("i", "4u1"), ("w", "<4f")]
)
assert dt.itemsize == 80


def meshes(folder, part, save=False):
    sp = j(folder / (part + "_spec.json"))
    path = folder / (part + "_geom.bin")
    raw = bytearray(path.read_bytes())
    pos = 0
    for m in sp["meshes"]:
        v = np.frombuffer(raw, dtype=dt, count=m["vert_count"], offset=pos)
        pos += v.nbytes
        idx = np.frombuffer(raw, dtype="<u4", count=m["idx_count"], offset=pos).reshape(-1, 3)
        pos += idx.nbytes
        yield sp["materials"][m["material_index"]]["name"], v, idx
    assert pos == len(raw)
    if save:
        path.write_bytes(raw)
