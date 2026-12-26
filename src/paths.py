"""Project paths. All private inputs and third-party binaries stay untracked."""

import json
import os
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
LOCAL = WORKSPACE / ".local"
BUILD = WORKSPACE / "build"
DIST = WORKSPACE / "dist"
MASTER = BUILD / "master"
SEED = LOCAL / "seed"
MODEL = LOCAL / "model"
UPSCALES = LOCAL / "inputs"
REF_UNPACKED = LOCAL / "refs"
REF_PROFILE_JSON = REF_UNPACKED / "Hiro-7800.json"
BIN = LOCAL / "bin"
cfg = LOCAL / "paths.json"
paths = json.loads(cfg.read_text("utf-8-sig")) if cfg.is_file() else {}


def tool(key, default):
    return Path(os.environ.get(key) or paths.get(key) or BIN / default)


FLVER_BUILD_EXE = BIN / "cc_flver_build.exe"
FLVER_INSPECT_EXE = BIN / "nr_flver_inspect.exe"
TEXCONV_EXE = tool("CC_TEXCONV", "texconv.exe")
HAVOK_TOOLSET_EXE = tool("CC_HAVOK", "havok_toolset.exe")
WITCHY_EXE = tool("CC_WITCHY", "WitchyBND.exe")
SKIN_TOOL_PY = tool("CC_SKIN_TOOL", "skin_tool.py")
PYTHON_EXE = tool("CC_PYTHON", "python.exe")
