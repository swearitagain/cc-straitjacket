"""File operations and determinate serialization shared by the workshop and tests."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
ART = BASE / "artifacts"
EXE = ART / "tools" / "NativeParts.exe"
MODEL = BASE / "models"
SLOTS = ("hd", "bd", "am", "lg")


class WorkshopError(ValueError):
    pass


def need(test, reason):
    if not test:
        raise WorkshopError(str(reason))


def token(s):
    need(
        isinstance(s, str) and re.fullmatch("[a-z][a-z0-9_-]{0,62}", s),
        f"Invalid identifier {s!r}",
    )
    need(
        s.lower()
        not in {
            "prn",
            "nul",
            "con",
            "aux",
            *(f"com{i}" for i in range(10)),
            *(f"lpt{i}" for i in range(10)),
        },
        f"Device name {s}",
    )
    return s


def child(root, sub):
    """Only accept descendants, including when a path traverses a junction."""
    root = Path(root).resolve()
    need(
        isinstance(sub, str)
        and sub
        and not re.search(r"(^[\\/]|(^|[\\/])\.\.?([\\/]|$)|[:\x00])", sub),
        f"Unsafe relative path {sub!r}",
    )
    p = (root / sub).resolve()
    need(p != root and p.is_relative_to(root), f"Out of root {sub!r}")
    return p


def mkdir(p):
    p.mkdir(parents=True, exist_ok=True)
    return p


def write(p, raw):
    mkdir(p.parent)
    fd, name = tempfile.mkstemp(prefix="." + p.name + ".", suffix=".part", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(name, p)
    finally:
        Path(name).unlink(missing_ok=True)


def load(p):
    return json.loads(p.read_bytes())


def encode(x, *, eol="\n", pretty=True):
    result = json.dumps(
        x,
        ensure_ascii=False,
        allow_nan=False,
        **({"indent": 2} if pretty else {"separators": (",", ":")}),
    )
    return (result + ("\n" if pretty else "")).replace("\n", eol).encode("utf8")


def dump(p, x):
    write(p, encode(x))


def sha(x):
    if isinstance(x, (bytes, bytearray, memoryview)):
        return hashlib.sha256(x).hexdigest()
    with Path(x).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def same_id(label, original, built):
    need(
        original == built, f"{label} differs ({str(original)[:92]} / {str(built)[:92]})"
    )


def run(*args, timeout=500):
    cp = subprocess.run(
        [str(a) for a in args],
        cwd=BASE,
        timeout=timeout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if cp.returncode:
        raise WorkshopError(
            f"{Path(args[0]).name} failed ({cp.returncode}) "
            + (cp.stderr or cp.stdout).decode("utf-8", "replace")[-1550:]
        )
    return cp.stdout.decode("utf-8-sig")


def unpack_file(skin, entry, directory):
    """Extract *only* checked part names. Do not trust paths from an archive."""
    need(
        re.fullmatch(r"parts/(hd|bd|am|lg)_m_[0-9]{4}(_l)?\.partsbnd\.dcx", entry),
        entry,
    )
    raw = skin.read(entry)
    need(raw.startswith(b"DCX\0"), "Missing DCX header")
    path = directory / Path(entry).name
    write(path, raw)
    output = directory / path.name.split(".")[0]
    try:
        run(EXE, "split", path, output)
        rec = load(output / "part.json")
        same_id(entry, sha(raw), rec["original"])
        return output
    finally:
        path.unlink(missing_ok=True)


def structure(info):
    need(
        not info.is_dir() and not info.extra and not info.comment,
        f"Non-portable entry {info.filename}",
    )
    return {
        "path": info.filename,
        "stamp": list(info.date_time),
        "deflate": info.compress_type,
        "os": info.create_system,
        "mode": info.external_attr,
        "internal": info.internal_attr,
        "madeBy": info.create_version,
        "extract": info.extract_version,
    }


def write_entry(z, spec, payload):
    rec = zipfile.ZipInfo(spec["path"], tuple(spec["stamp"]))
    rec.compress_type = spec["deflate"]
    need(
        rec.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
        "Unsupported compression",
    )
    rec.create_system, rec.external_attr = spec["os"], spec["mode"]
    rec.internal_attr = spec["internal"]
    rec.create_version = spec["madeBy"]
    rec.extract_version = spec["extract"]
    z.writestr(rec, payload)


def names(items, key="name"):
    result = {v[key]: v for v in items}
    need(len(result) == len(items), "Duplicate entries in named table")
    return result


def locktree(root, exclude=()):
    return {
        p.relative_to(root).as_posix(): sha(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.relative_to(root).as_posix() not in exclude
    }
