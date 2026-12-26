"""Read an existing installation or staging copy without changing any game files."""

import argparse
import json
import tempfile
from pathlib import Path
from build_lod import PARTS, WORK, HOME, file_hash, operation, require


def verify(parts, model, reference, normal=512, fine=1024):
    parts = Path(parts).resolve(strict=True)
    require(7900 <= model <= 7929, "Expected a beta8 all-hero custom model")
    manifest = parts.parent.parent / "user-skins.json"
    records = {}
    if manifest.exists():
        m = json.loads(manifest.read_bytes())
        require(m.get("schema") == "EldenNR.UserSkins.v1", "Unexpected manifest")
        entries = [r for r in m["skins"] + m.get("more", []) if r["model"] == model]
        require(len(entries) == 1 and entries[0]['slot'] == model - 7900, "Missing or duplicated model")
        records = {r["name"]: r for r in entries[0]["files"]}
        require(len(records) == 8, "Not a four-part skin")
    expected = json.loads(reference.read_bytes()) if reference else None
    rows = {}
    WORK.mkdir(exist_ok=True)
    # The helper writes its audit beside the first argument. Keep that argument local to this tool.
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        for part in PARTS:
            a = parts / f"{part}_m_{model}.partsbnd.dcx"
            b = parts / f"{part}_m_{model}_l.partsbnd.dcx"
            for f in (a,b):
                if manifest.exists():
                    require(records[f.name]["length"] == f.stat().st_size and
                            records[f.name]["sha256"].lower() == file_hash(f),
                            f"{f.name} does not match the manifest")
            near = Path(tmp) / a.name
            near.write_bytes(a.read_bytes())
            report = operation("check", near, b, normal, fine)
            if expected:
                for field in ("textures", "skeleton_sha256", "geometry"):
                    require(expected["parts"][part][field] == report[field],
                            f"Installed {field} differs for {part}")
            rows[part] = dict(report, high_bytes=a.stat().st_size, low_bytes=b.stat().st_size,
                              high_sha256=file_hash(a), low_sha256=file_hash(b))
    return dict(model=model, manifest_checked=manifest.is_file(),
                reference_checked=expected is not None,
                main_bytes=sum(r['high_bytes'] for r in rows.values()),
                lod_bytes=sum(r['low_bytes'] for r in rows.values()), parts=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts", required=True, type=Path)
    parser.add_argument("--model", required=True, type=int)
    parser.add_argument("--reference", type=Path, help="Generated .lod.json before installation")
    parser.add_argument("--other-max", type=int, default=512)
    parser.add_argument("--face-hair-max", type=int, default=1024)
    parser.add_argument("--report-name", default="installed.lod.json")
    args = parser.parse_args()
    require(Path(args.report_name).name == args.report_name and args.report_name.endswith(".json"),
            "Expected a report file name, not a path")
    result = verify(args.parts, args.model, args.reference, args.other_max, args.face_hair_max)
    report = HOME / 'checks' / args.report_name
    report.parent.mkdir(exist_ok=True)
    report.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    print(f"Model {args.model} verified. Main {result['main_bytes']/2**20:.3f} MiB, "
          f"LOD {result['lod_bytes']/2**20:.3f} MiB. Report: {report}")


if __name__ == "__main__":
    main()

