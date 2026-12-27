"""Build the bundled Python standard library. Product source remains readable next to the EXE.
Run using the same 3.14 interpreter as the distribution. No third party modules are needed.
"""
import argparse
import concurrent.futures
import ctypes
import hashlib
import importlib.util
import json
import logging
import lzma
import marshal
import struct
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

# These standard library components are development tools, demos and unused services.
# All codecs, including mbcs on localized Windows, are kept intact.
EXCLUDE = set("""
_pyrepl unittest asyncio multiprocessing idlelib tkinter turtledemo xml xmlrpc
http dbm mailbox email smtplib imaplib poplib socketserver wsgiref pydoc_data
profile cProfile pstats code codeop modulefinder doctest test trace
pdb bdb turtle antigravity this webbrowser venv ensurepip
compileall py_compile pyclbr pydoc zipapp
tabnanny filecmp fileinput
""".split())

def warm_imports():
    argparse.ArgumentParser(add_help=False)
    hashlib.sha256(b"").hexdigest()
    ctypes.create_string_buffer(12)
    datetime.now(timezone.utc)
    tempfile.gettempdir()
    tomllib.loads("schema=1")
    subprocess.list2cmdline(["test"])
    logging.getLogger()
    uuid.uuid4()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        list(pool.map(lzma.compress,[b"trial"]))
    return {str(getattr(m,"__file__","")).replace(chr(92),"/").split("python314.zip/")[-1] for m in sys.modules.copy().values()}

def build(input_zip,output):
    if sys.version_info[:2]!=(3,14):
        raise ValueError("Use the bundled Python 3.14 runtime")
    selected=warm_imports()
    count=0
    with zipfile.ZipFile(input_zip) as source, zipfile.ZipFile(output,"w") as dest:
        for path in source.namelist():
            raw=source.read(path)
            if path in selected and path.endswith(".py"):
                code=compile(raw,path,"exec",dont_inherit=True,optimize=0)
                raw=importlib.util.MAGIC_NUMBER+struct.pack("<III",0,0,0)+marshal.dumps(code)
                path+="c"
                count+=1
            elif path.split("/")[0].removesuffix(".py") in EXCLUDE:
                continue
            dest.writestr(zipfile.ZipInfo(path,(2026,12,28,0,0,0)),raw,zipfile.ZIP_DEFLATED,compresslevel=9)
    print(json.dumps(dict(files=len(dest.namelist()),precompiled=count,size=output.stat().st_size)))

if __name__=="__main__":
    build(Path(sys.argv[1]),Path(sys.argv[2]))
