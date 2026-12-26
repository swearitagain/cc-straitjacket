"""Build or verify reduced-mip distant parts for one four-piece C.C. skin ZIP.

The converter reads bytes only. No installer, plugin, user manifest or game
executable is launched. Existing ZIP entries other than _l DCX are preserved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import zipfile

HOME = Path(__file__).resolve().parent
BIN = HOME / ".local/bin"
WORK = HOME / "work"
PARTS = ("hd", "bd", "am", "lg")
PART_RE = re.compile(r"^parts/(hd|bd|am|lg)_m_([0-9]{4})(_l)?\.partsbnd\.dcx$", re.I)
MAX_MEMBER = 512 * 1024**2


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def file_hash(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def index(archive):
    mains, lows, names, models = {}, {}, set(), set()
    entries = archive.infolist()
    require(len(entries) <= 256 and sum(i.file_size for i in entries) <= 2 * MAX_MEMBER,
            "Expected a single skin ZIP")
    for entry in entries:
        name = entry.filename
        path = PurePosixPath(name)
        require(not path.is_absolute() and '..' not in path.parts and ':' not in name and '\\' not in name,
                f"Unsafe member {name!r}")
        require(name.casefold() not in names, f"Duplicate member {name!r}")
        names.add(name.casefold())
        require(entry.file_size <= MAX_MEMBER and not entry.flag_bits & 1, "Oversized or encrypted member")
        match = PART_RE.fullmatch(name)
        if not match:
            require(not name.lower().endswith(".partsbnd.dcx"), f"Unexpected part {name}")
            continue
        part, model, suffix = match.groups()
        models.add(model)
        (lows if suffix else mains)[part.lower()] = name
    require(set(mains) == set(PARTS) and len(models) == 1, "Need one model and four main parts")
    return mains, lows


def operation(mode, near, far, normal, fine):
    exe = BIN / 'MipTail.exe'
    require(exe.is_file(), "Run setup.ps1 to prepare the local converter")
    report = near.with_suffix(".readback.json")
    subprocess.run([exe, mode, near, far, report, str(normal), str(fine)], cwd=BIN, check=True)
    return json.loads(report.read_bytes())


def write_zip(src, target, low_paths, main, old):
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=4) as dest:
        for info in src.infolist():
            if info.filename in old.values():
                continue
            data = src.read(info)
            dest.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=4)
        for part in PARTS:
            name = main[part].replace('.partsbnd.dcx', '_l.partsbnd.dcx')
            if name == main[part]:
                name = main[part][:-len('.partsbnd.dcx')] + '_l.partsbnd.dcx'
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            dest.writestr(info, low_paths[part].read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=4)


def verify_zip(source, candidate, work, normal, fine):
    # Verify bytes from the final ZIP rather than assuming staging was copied correctly.
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(candidate) as out:
        main, previous = index(src)
        new_main, low = index(out)
        require(main == new_main and set(low) == set(PARTS), "Main or _l pieces missing")
        expected = set(src.namelist()) - set(previous.values())
        require(set(out.namelist()) - set(low.values()) == expected, "Ancillary ZIP members differ")
        retained = {}
        for key in sorted(expected):
            orig = digest(src.read(key))
            require(digest(out.read(key)) == orig, f"Input member changed: {key}")
            retained[key] = orig
        require(out.testzip() is None, "CRC failure")
        rows = {}
        high_bytes = low_bytes = 0
        for part in PARTS:
            a = work / PurePosixPath(main[part]).name
            b = work / PurePosixPath(low[part]).name
            a.write_bytes(out.read(main[part]))
            b.write_bytes(out.read(low[part]))
            report = operation("check", a, b, normal, fine)
            high_bytes += a.stat().st_size
            low_bytes += b.stat().st_size
            rows[part] = dict(report, high_bytes=a.stat().st_size, low_bytes=b.stat().st_size,
                              high_sha256=file_hash(a), low_sha256=file_hash(b))
    require(low_bytes < high_bytes, "No reduction in total bytes")
    textures = [t for row in rows.values() for t in row['textures']]
    seen = {}
    for t in textures:
        old = seen.setdefault(t['name'], (t['low_sha256'], t['low']))
        require(old == (t['low_sha256'], t['low']), f"Conflicting shared low texture: {t['name']}")
    return dict(input_sha256=file_hash(source), output_sha256=file_hash(candidate),
                preserved_members=retained, max_edge_other=normal, max_edge_face_hair=fine,
                main_bytes=high_bytes, lod_bytes=low_bytes,
                lod_reduction_pct=round(100 * (1 - low_bytes / high_bytes), 3),
                original_dds_bytes=sum(t['high_bytes'] for t in textures),
                lod_dds_bytes=sum(t['low_bytes'] for t in textures),
                texture_count=len(textures), reduced_count=sum(t['removed'] > 0 for t in textures),
                parts=rows)


def build(source, output, report=None, *, normal=512, fine=1024, verify_only=False):
    source = Path(source).resolve(strict=True)
    output = Path(output).resolve()
    audit = Path(report).resolve() if report else output.with_suffix('.lod.json')
    require(output.suffix.lower() == '.zip', "Output must be a ZIP path")
    require(source != output or verify_only, "Rebuilding input in place is not allowed")
    profile = source.with_suffix('.json')
    sidecar = output.with_suffix('.json')
    require(audit not in (source, output, profile, sidecar), "Report would overwrite input/output")
    require(normal in {256, 512, 1024} and fine in {512, 1024, 2048} and fine >= normal, "Invalid mip limits")
    if profile.exists() and sidecar.exists():
        require(file_hash(profile) == file_hash(sidecar), "Existing output pose differs; choose another path")
    output.parent.mkdir(parents=True, exist_ok=True)
    audit.parent.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK, prefix="readback-") as tempdir:
        work = Path(tempdir)
        candidate = output if verify_only else work/'candidate.zip'
        if not verify_only:
            with zipfile.ZipFile(source) as src:
                main, old = index(src)
                low_paths = {}
                for part in PARTS:
                    near = work / PurePosixPath(main[part]).name
                    near.write_bytes(src.read(main[part]))
                    low_paths[part] = work / (part + "_low.dcx")
                    operation("build", near, low_paths[part], normal, fine)
                write_zip(src, candidate, low_paths, main, old)
        result = verify_zip(source, candidate, work, normal, fine)
        if profile.exists():
            result['pose_template_sha256'] = file_hash(profile)
        if not verify_only:
            if profile.exists() and not sidecar.exists():
                shutil.copyfile(profile, sidecar)
            # copy then replace, even if calling from another drive
            with tempfile.NamedTemporaryFile(dir=output.parent, prefix='.lod-', delete=False) as stream:
                target = Path(stream.name)
            try:
                shutil.copyfile(candidate, target)
                require(file_hash(target) == result["output_sha256"], "Final write failed")
                os.replace(target, output)
            finally:
                target.unlink(missing_ok=True)
        audit.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--other-max", type=int, default=512)
    ap.add_argument("--face-hair-max", type=int, default=1024)
    ap.add_argument("--verify-only", action="store_true", help="Validate the existing output against the input")
    args = ap.parse_args()
    result = build(args.input, args.output, args.report, normal=args.other_max, fine=args.face_hair_max,
                   verify_only=args.verify_only)
    print(f"Main {result['main_bytes']/2**20:.3f} MiB, LOD {result['lod_bytes']/2**20:.3f} MiB "
          f"({result['lod_reduction_pct']}% smaller). {result['reduced_count']}/{result['texture_count']} textures trimmed.")
    for part, row in result['parts'].items():
        if row['geometry_decoder_error']:
            print(f"WARNING {part}: FLVER preserved exactly, but unable to read geometry: {row['geometry_decoder_error']}")
    print(f"Verified {args.output}, SHA-256 {result['output_sha256']}")


if __name__ == "__main__":
    main()

