"""Generate signed reference tables via the stock importer in an isolated directory."""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "dist" / "CC皮肤"
LAB = ROOT / "lab"
GAME_STUB = LAB / "Game"
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def js_bytes(d: object) -> bytes:
    return (json.dumps(d, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def fixture_doc(slot: int) -> bytes:
    rows = []
    for i in range(slot):
        h = sha256_bytes(str(i).encode())
        rows.append(
            dict(
                slot=i,
                model=7900 + i,
                name=f"Fixture{i:02d}",
                source=7000 + i,
                hero=-1,
                print=h[:32],
                parts=["bd"],
                imported="2026-12-25T06:00:00.0000000+00:00",
                files=[
                    {"name": f"bd_m_{7900 + i}{suf}.partsbnd.dcx", "length": 1024, "sha256": h}
                    for suf in ("", "_l")
                ],
                glow=False,
            )
        )
    obj: dict = {"schema": "EldenNR.UserSkins.v1", "skins": rows[:10]}
    if slot > 10:
        obj["more"] = rows[10:]
    return js_bytes(obj)


def verify_nrmorph2_header(face: bytes, slot: int) -> None:
    assert face[:8] == b"NRMORPH2", "bad NRMORPH2 magic"
    ver, n, s, m, nv, nd, ntr, blink = struct.unpack_from("<8I", face, 8)
    assert ver == 2 and n == 17 and s == 17 and ntr == 16, f"unexpected morph counts: {(ver, n, s, m, nv, nd, ntr, blink)}"
    assert struct.unpack_from("<10I", face, 144) == tuple(1720001 + slot + 100 * h for h in range(10)), "bad hero map ids"
    label = lambda i: face[i : i + 32].split(b"\0")[0].decode("utf-8")
    k0 = 184 + m * 20 + n * 4
    s0 = k0 + 136 * n
    events = "move idle attack hurt skill down revive dodge sprint drink empty gesture lowhp bored".split()
    mapping = {}
    for i, e in enumerate(events):
        p = len(face) - 464 + 33 * i
        mapping[e] = [label(s0 + 48 * j) for j in face[p + 1 : p + 1 + face[p]]]
    assert mapping["bored"] == ["PizzaBite"], f"bad bored map: {mapping['bored']}"
    assert mapping["gesture"] == ["Composed", "Aside"], f"bad gesture map: {mapping['gesture']}"


def run_one(job: tuple[dict, int, int, Path]) -> tuple[str, int, int]:
    spec, beta, slot, tmp_root = job
    app = spec.get("beta11App") if beta == 11 else None
    app = app or LAB / f"beta{beta}" / "Launcher" / "App"
    with tempfile.TemporaryDirectory(prefix=f"CC-stage-{spec['id'][:2]}-{beta}-{slot}-", dir=tmp_root) as td:
        data = Path(td) / "Data"
        user = data / "Skins" / "_user"
        user.mkdir(parents=True)
        (data / ".cc-stage").write_text("stage\n", encoding="utf-8")
        for rel in ("Runtime/release-version.json", "Runtime/Native/WardrobePanel/UserSkins.v2"):
            dst = data / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(app / "Data" / rel, dst)
        if slot:
            (user / "user-skins.json").write_bytes(fixture_doc(slot))
        cmd = [
            str(KIT / "Bridge.exe"),
            str(app),
            str(KIT / f"Import{beta}.dll"),
            str(data),
            str(spec["zip"]),
            str(GAME_STUB),
            str(slot),
        ]
        p = subprocess.run(
            cmd,
            cwd=KIT,
            capture_output=True,
            encoding="utf-8-sig",
            errors="replace",
            timeout=180,
            creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW,
        )
        if p.returncode != 0:
            raise RuntimeError(
                f"Import failed {spec['id']} beta{beta} slot {slot}: rc={p.returncode}\n{p.stdout}\n{p.stderr}"
            )
        j = json.loads((user / "user-skins.json").read_bytes())
        row = next(r for r in j["skins"] + j.get("more", []) if r["slot"] == slot)
        row.pop("imported", None)
        assert row["model"] == 7900 + slot and row["source"] == spec["source"] and row["name"] == spec["name"], row
        assert row["parts"] in (["hd","bd","am"],["hd","bd","am","lg"]) and len(row["files"]) == 2 * len(row["parts"]), row["files"]
        for rec in row["files"]:
            buf = (user / "content" / "parts" / rec["name"]).read_bytes()
            assert len(buf) == rec["length"] and sha256_bytes(buf) == rec["sha256"]
        for mat in row.get("materials") or []:
            mbuf = (user / "materials" / f"{mat['key']}.matbin").read_bytes()
            assert sha256_bytes(mbuf) == mat["sha256"]
        face_raw = (user / "faces" / f"{7900 + slot}.bin").read_bytes()
        verify_nrmorph2_header(face_raw, slot)
        out_file = spec["out"] / f"{beta}-{slot}.json"
        out_file.write_bytes(js_bytes({"face": sha256_bytes(face_raw), "row": row}))
        return (spec["id"], beta, slot)
