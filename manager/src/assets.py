"""Stage the Windows runtime for the standalone manager, without player content."""

import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "python.exe",
    "python314.dll",
    "python3.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "LICENSE.txt",
    "_bz2.pyd",
    "_lzma.pyd",
    "_zstd.pyd",
    "select.pyd",
    "unicodedata.pyd",
    "_hashlib.pyd",
    "libcrypto-3-x64.dll",
    "_ctypes.pyd",
    "libffi-8.dll",
    "zlib1.dll",
    "_socket.pyd",
    "_queue.pyd",
    "_decimal.pyd",
)


def inputs(distribution, archive):
    zipped = distribution / "python314.zip"
    if zipped.is_file():
        with zipfile.ZipFile(zipped) as source:
            if {"os.py", "os.pyc"} & set(source.namelist()):
                shutil.copyfile(zipped, archive)
                return
    folder = distribution / "Lib"
    if not folder.is_dir():
        raise ValueError(
            "Supply a local Windows CPython 3.14 distribution with the standard library"
        )
    skip = {
        "site-packages",
        "test",
        "tests",
        "tkinter",
        "idlelib",
        "turtledemo",
        "venv",
        "ensurepip",
        "unittest",
        "pydoc_data",
        "distutils",
        "__pycache__",
    }
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob("*.py")):
            relative = path.relative_to(folder)
            if skip.isdisjoint(relative.parts):
                z.write(path, relative.as_posix())


def stage(distribution, output):
    if output == distribution or output.is_relative_to(distribution):
        raise ValueError("Choose a separate build directory")
    for name in ("Bridge.exe", "Import8.dll", "Import9.dll", "Import11.dll", "CC皮肤管理器.exe"):
        if not (output / name).is_file():
            raise ValueError("Compile the bridge and UI before staging the runtime")
    with tempfile.TemporaryDirectory(prefix="cc-runtime-") as td:
        temp = Path(td)
        for name in FILES:
            src = distribution / name
            if not src.is_file():
                src = distribution / "DLLs" / name
            shutil.copyfile(src, temp / name)
        inputs(distribution, temp / "python314.zip")
        (temp / "python314._pth").write_text("python314.zip\n.\n", encoding="ascii")
        with zipfile.ZipFile(temp / "python314.zip") as z:
            from_source = not any(name.endswith(".pyc") for name in z.namelist())
        if from_source:
            subprocess.run(
                [
                    str(temp / "python.exe"),
                    "-I",
                    "-B",
                    str(ROOT / "src/runtime.py"),
                    str(temp / "python314.zip"),
                    str(temp / "ready.zip"),
                ],
                check=True,
            )
            (temp / "ready.zip").replace(temp / "python314.zip")
        dest = output / "runtime"
        dest.mkdir(exist_ok=True)
        for name in (*FILES, "python314._pth", "python314.zip"):
            shutil.copyfile(temp / name, dest / name)
    for name in ("manager.py", "cc_stream.py"):
        shutil.copy2(ROOT / "src" / name, output / name)
    shutil.copy2(ROOT / "ui/检测姿态并启动基米.cmd", output)
    subprocess.run(
        [
            str(output / "runtime/python.exe"),
            "-I",
            "-B",
            str(output / "manager.py"),
            "--help",
        ],
        cwd=output,
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-home", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "dist/CC皮肤")
    args = parser.parse_args()
    stage(args.python_home.resolve(), args.out.resolve())
