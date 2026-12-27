"""Havok 20180100 TAG0 hkaSkeleton reader & writer for Elden Ring Nightreign.

Uses the verified static TYPE chunk from a same-version Nightreign skeleton.hkx
and reconstructs DATA / ITEM / PTCH deterministically.
"""

import math
import struct
from pathlib import Path

# Adapted from the local cc-straitjacket authoring project.
# The supplied template contains only the common SDKV and TYPE sections.


def _chunk(tag: bytes, payload: bytes, is_leaf: bool) -> bytes:
    size = 8 + len(payload)
    hdr = size | (0x40000000 if is_leaf else 0)
    return struct.pack(">I4s", hdr, tag) + payload


def _parse_top_chunks(buf: bytes) -> dict[str, bytes]:
    hdr, tag = struct.unpack(">I4s", buf[:8])
    if tag != b"TAG0":
        raise ValueError(f"Expected TAG0, got {tag!r}")
    end = hdr & 0x3FFFFFFF
    pos = 8
    out = {}
    while pos + 8 <= end:
        ch, ctag = struct.unpack(">I4s", buf[pos : pos + 8])
        csz = ch & 0x3FFFFFFF
        out[ctag.decode("ascii")] = buf[pos : pos + csz]
        pos += csz
    return out


def _align(buf: bytearray, alignment: int) -> int:
    rem = len(buf) % alignment
    if rem:
        buf.extend(b"\x00" * (alignment - rem))
    return len(buf)


def read_skeleton_hkx(path: Path) -> list[dict]:
    """Read an Elden Ring Nightreign TAG0 hkaSkeleton .hkx into bone dicts."""
    buf = Path(path).read_bytes()
    top = _parse_top_chunks(buf)
    data = top["DATA"][8:]
    indx = top["INDX"][8:]

    # Parse ITEM table inside INDX
    pos = 0
    items = []
    while pos + 8 <= len(indx):
        ch, ctag = struct.unpack(">I4s", indx[pos : pos + 8])
        csz = ch & 0x3FFFFFFF
        body = indx[pos + 8 : pos + csz]
        if ctag == b"ITEM":
            for i in range(0, len(body), 12):
                tf, off, cnt = struct.unpack("<III", body[i : i + 12])
                items.append((tf & 0xFFFFFF, tf >> 24, off, cnt))
        pos += csz

    def read_str(item_idx: int) -> str:
        _, _, off, cnt = items[item_idx]
        raw = data[off : off + cnt]
        return raw.split(b"\x00", 1)[0].decode("utf-8")

    # Find hkaSkeleton item (type_idx == 61)
    skel_item = next(it for it in items if it[0] == 61)
    skel_off = skel_item[2]
    parents_idx = struct.unpack_from("<Q", data, skel_off + 0x20)[0]
    bones_idx = struct.unpack_from("<Q", data, skel_off + 0x30)[0]
    pose_idx = struct.unpack_from("<Q", data, skel_off + 0x40)[0]

    _, _, p_off, n_bones = items[parents_idx]
    _, _, b_off, b_cnt = items[bones_idx]
    _, _, r_off, r_cnt = items[pose_idx]
    if not (n_bones == b_cnt == r_cnt):
        raise ValueError(
            f"Mismatched bone counts: parents={n_bones}, bones={b_cnt}, pose={r_cnt}"
        )

    parents = struct.unpack_from(f"<{n_bones}h", data, p_off)
    out = []
    for i in range(n_bones):
        name_idx, lock_trans = struct.unpack_from("<QQ", data, b_off + i * 16)
        vals = struct.unpack_from("<12f", data, r_off + i * 48)
        out.append(
            {
                "name": read_str(name_idx),
                "parent": int(parents[i]),
                "translation": [float(vals[0]), float(vals[1]), float(vals[2])],
                "rotation": [
                    float(vals[4]),
                    float(vals[5]),
                    float(vals[6]),
                    float(vals[7]),
                ],
                "scale": [float(vals[8]), float(vals[9]), float(vals[10])],
                "lockTranslation": int(lock_trans),
            }
        )
    return out


def write_skeleton_hkx(bones: list[dict], out_path: Path, template_path: Path) -> None:
    """Write a Nightreign Havok 20180100 TAG0 hkaSkeleton .hkx file."""
    if not bones:
        raise ValueError("bones must not be empty")
    n = len(bones)
    tpl = _parse_top_chunks(Path(template_path).read_bytes())
    sdkv_chunk = tpl["SDKV"]
    type_chunk = tpl["TYPE"]

    data = bytearray()
    # 0x0000: hkRootLevelContainer (16 bytes): m_namedVariants ptr -> item 2
    data.extend(struct.pack("<QQ", 2, 0))
    # 0x0010: NamedVariant[1] (24 bytes): name=item 3, className=item 4, variant=item 5
    data.extend(struct.pack("<QQQ", 3, 4, 5))
    # 0x0028: "Animation Container\0" (20 bytes)
    s_anim_cont_off = len(data)
    s_anim_cont = b"Animation Container\x00"
    data.extend(s_anim_cont)
    # 0x003c: "hkaAnimationContainer\0" (22 bytes)
    s_cls_off = len(data)
    s_cls = b"hkaAnimationContainer\x00"
    data.extend(s_cls)
    _align(data, 8)  # -> 0x0058

    # 0x0058: hkaAnimationContainer (104 bytes -> ends at 0x00c0)
    anim_cont_off = len(data)
    assert anim_cont_off == 0x58
    anim_cont = bytearray(0x68)
    struct.pack_into("<Q", anim_cont, 0x18, 6)  # m_skeletons at +0x18 -> 0x70
    data.extend(anim_cont)

    # 0x00c0: hkaSkeleton*[1] (8 bytes) -> item 7
    skel_arr_off = len(data)
    assert skel_arr_off == 0xC0
    data.extend(struct.pack("<Q", 7))

    # 0x00c8: hkaSkeleton (144 bytes -> ends at 0x0158)
    skel_off = len(data)
    assert skel_off == 0xC8
    skel = bytearray(0x90)
    struct.pack_into("<Q", skel, 0x18, 8)  # m_name at +0x18 -> 0xe0
    struct.pack_into("<Q", skel, 0x20, 9)  # m_parentIndices at +0x20 -> 0xe8
    struct.pack_into("<Q", skel, 0x30, 10)  # m_bones at +0x30 -> 0xf8
    struct.pack_into("<Q", skel, 0x40, 11)  # m_referencePose at +0x40 -> 0x108
    data.extend(skel)

    # 0x0158: skeleton name string (same as bone[0].name, typically "Master\0")
    skel_name_off = len(data)
    assert skel_name_off == 0x158
    b0_name_raw = bones[0]["name"].encode("utf-8") + b"\x00"
    data.extend(b0_name_raw)
    _align(data, 8)

    # parentIndices: int16[n]
    parents_off = len(data)
    for b in bones:
        data.extend(struct.pack("<h", int(b["parent"])))
    _align(data, 8)

    # bones: hkaBone[n] (16 bytes each: uint64 name_item_idx, uint64 lockTranslation)
    bones_off = len(data)
    # Build name -> item index deduplicating bone[0] with item 8 (matching reference)
    name_to_item: dict[str, int] = {bones[0]["name"]: 8}
    extra_strings: list[tuple[str, bytes]] = []
    bone_name_item_indices: list[int] = []
    for i, b in enumerate(bones):
        nm = b["name"]
        if nm in name_to_item:
            idx = name_to_item[nm]
        else:
            idx = 12 + len(extra_strings)
            name_to_item[nm] = idx
            extra_strings.append((nm, nm.encode("utf-8") + b"\x00"))
        bone_name_item_indices.append(idx)
        lock = b.get("lockTranslation", 0 if i == 0 else 1)
        data.extend(struct.pack("<QQ", idx, int(lock)))
    _align(data, 16)

    # referencePose: hkQsTransformf[n] (48 bytes each)
    pose_off = len(data)
    for b in bones:
        t = b["translation"]
        r = b["rotation"]
        s = b["scale"]
        # Normalize quaternion defensively
        qn = math.sqrt(sum(c * c for c in r))
        if qn > 1e-8 and abs(qn - 1.0) > 1e-5:
            r = [c / qn for c in r]
        data.extend(
            struct.pack(
                "<12f",
                float(t[0]),
                float(t[1]),
                float(t[2]),
                0.0,
                float(r[0]),
                float(r[1]),
                float(r[2]),
                float(r[3]),
                float(s[0]),
                float(s[1]),
                float(s[2]),
                0.0,
            )
        )

    # Extra bone name strings (each 2-byte aligned)
    extra_str_entries: list[tuple[int, int]] = []
    for _, raw in extra_strings:
        _align(data, 2)
        off = len(data)
        data.extend(raw)
        extra_str_entries.append((off, len(raw)))
    _align(data, 4)

    # Build ITEM chunk
    items = [
        (0, 0x00, 0, 0),
        (1, 0x10, 0, 1),
        (3, 0x20, 0x10, 1),
        (44, 0x20, s_anim_cont_off, len(s_anim_cont)),
        (44, 0x20, s_cls_off, len(s_cls)),
        (45, 0x10, anim_cont_off, 1),
        (51, 0x20, skel_arr_off, 1),
        (61, 0x10, skel_off, 1),
        (44, 0x20, skel_name_off, len(b0_name_raw)),
        (84, 0x20, parents_off, n),
        (89, 0x20, bones_off, n),
        (91, 0x20, pose_off, n),
    ]
    for off, cnt in extra_str_entries:
        items.append((44, 0x20, off, cnt))

    item_payload = bytearray()
    for tidx, flg, off, cnt in items:
        item_payload.extend(struct.pack("<III", tidx | (flg << 24), off, cnt))

    # Build PTCH chunk
    str_ptr_offsets = [0x10, 0x18, skel_off + 0x18] + [
        bones_off + i * 16 for i in range(n)
    ]
    patches = [
        (2, [0x00]),
        (7, str_ptr_offsets),
        (8, [0x20]),
        (46, [anim_cont_off + 0x18]),
        (51, [skel_arr_off]),
        (71, [skel_off + 0x20]),
        (72, [skel_off + 0x30]),
        (73, [skel_off + 0x40]),
    ]
    ptch_payload = bytearray()
    for tidx, offs in patches:
        ptch_payload.extend(struct.pack("<II", tidx, len(offs)))
        for o in offs:
            ptch_payload.extend(struct.pack("<I", o))

    data_chunk = _chunk(b"DATA", bytes(data), True)
    indx_chunk = _chunk(
        b"INDX",
        _chunk(b"ITEM", bytes(item_payload), True)
        + _chunk(b"PTCH", bytes(ptch_payload), True),
        False,
    )
    tag0 = _chunk(b"TAG0", sdkv_chunk + data_chunk + type_chunk + indx_chunk, False)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(tag0)
