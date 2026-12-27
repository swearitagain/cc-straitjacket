"""CCSkin.Pack.v4 reader. Operates entirely in memory on signed data."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import ctypes as ct
import hashlib
import json
import lzma
import os
import struct
import zlib

GAME_DLL = "01301592c8e51660bfdd8785ed1ad762fd103033c85414c925fc3dd4b8b6e999"
ZLIB_DLL = "76828f023f90a417632519c8f24f5af8999b4e598ffd5ddf4a1eae04a5744231"
STEP = 256 * 1024

def digest(data):
    return hashlib.sha256(data).hexdigest()

def load_verified(path, expected):
    if not path.is_file() or path.is_symlink() or digest(path.read_bytes()) != expected:
        raise ValueError(f"{path.name} 版本不匹配。请使用完整管理器和受支持的游戏原版文件。")
    return ct.CDLL(str(path.resolve(strict=True)), winmode=0x800)

class ZStream(ct.Structure):
    _fields_ = [
        (key, ct.c_void_p if mode == "p" else ct.c_uint32)
        for key, mode in zip(
            "next_in avail_in total_in next_out avail_out total_out msg state zalloc zfree opaque data_type adler reserved".split(),
            "puupuupppppuuu", strict=True
        )
    ]

def deflate(data, runtime):
    # Python 3.14 uses zlib-ng. The signed original ZIP was built using the
    # standard zlib bitstream, so use the matching library already in runtime.
    lib = load_verified(runtime / "zlib1.dll", ZLIB_DLL)
    lib.zlibVersion.restype = ct.c_char_p
    stream = ZStream()
    source = ct.c_char_p(data)
    target = ct.create_string_buffer(len(data) + len(data)//100 + 4096)
    stream.next_in = ct.cast(source,ct.c_void_p).value
    stream.avail_in = len(data)
    stream.next_out = ct.addressof(target)
    stream.avail_out = len(target)
    ptr = ct.byref(stream)
    if lib.deflateInit2_(ptr,6,8,-15,8,0,lib.zlibVersion(),ct.sizeof(stream)):
        raise ValueError("表情压缩库初始化失败。")
    try:
        if lib.deflate(ptr,4) != 1 or stream.total_in != len(data):
            raise ValueError("表情文件还原失败。")
        return target.raw[:stream.total_out]
    finally:
        lib.deflateEnd(ptr)

class Library:
    """Create only the selected outfits, one part at a time. Never write to the game here."""
    def __init__(self, zf, manifest, game, runtime, progress):
        def member(name):
            meta = manifest["files"][name]
            data = zf.read(name)
            if len(data) != meta["size"] or digest(data) != meta["sha256"]:
                raise ValueError("离线包发生变化，请重新选择完整的安装包。")
            return data
        meta = json.loads(member("payload/library.json"))
        self.rows = meta["chunks"]
        self.plans = meta["plans"]
        self.data = member("payload/library.bin")
        self.runtime = Path(runtime)
        self.progress = progress
        self.dll = load_verified(game / "oo2core_9_win64.dll", GAME_DLL)
        self.encode = self.dll.OodleLZ_Compress
        self.encode.argtypes = [ct.c_int,ct.c_char_p,ct.c_int64,ct.c_void_p,ct.c_int,ct.c_void_p,
                                ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_int64]
        self.encode.restype = ct.c_int64
        self.workers = min(6, max(1,(os.cpu_count() or 2)//2))

    def chunk(self, index):
        offset, size, length, codec, stride = self.rows[index]
        if not (0 <= offset < offset+size <= len(self.data) and
                0 < length <= 40*1024*1024 and 1 <= stride <= 64 and length % stride == 0):
            raise ValueError("素材索引越界。")
        block = self.data[offset:offset+size]
        if codec == 2:
            block = lzma.decompress(block,memlimit=96*1024*1024)
        elif codec == 1:
            block = zlib.decompress(block)
        if len(block) != length or codec not in (0,1,2):
            raise ValueError("素材解码长度异常。")
        if stride == 1:
            return block
        restored = bytearray(length)
        n = length // stride
        for i in range(stride):
            restored[i::stride] = block[i*n:(i+1)*n]
        return restored

    def compress_block(self, block):
        target = ct.create_string_buffer(STEP+8192)
        n = self.encode(8,block,len(block),target,6,None,None,None,None,0)
        if not 0 < n < len(target):
            raise ValueError("游戏部件还原失败。")
        return target.raw[:n]

    def part(self, spec, pool):
        header, refs, expected = spec
        output = bytearray(self.chunk(header))
        if len(output)!=76 or output[40:44]!=b"KRAK" or output[48]!=6:
            raise ValueError("不支持的部件格式。")
        plain = b"".join(pool.map(self.chunk, refs))
        if len(plain) != struct.unpack_from(">I",output,28)[0]:
            raise ValueError("游戏部件长度错误。")
        blocks = (plain[j:j+STEP] for j in range(0,len(plain),STEP))
        for data in pool.map(self.compress_block, blocks):
            output.extend(data)
        output.extend(bytes((-len(output))%16))
        if digest(output) != expected:
            raise ValueError("游戏压缩库还原的部件与制作时不一致。已停止写入。")
        return output

    def skin(self, entry):
        outfit = self.plans[entry["id"]]
        if outfit["sha"] != entry["skin"]["zipSha256"] or outfit["size"] != entry["skin"]["zipSize"]:
            raise ValueError("套装内容与索引不符。")
        parts = outfit["seq"]
        count = sum(isinstance(s,list) and isinstance(s[1],list) for s in parts)
        completed = 0
        data = bytearray()
        with ThreadPoolExecutor(self.workers) as pool:
            for item in parts:
                if isinstance(item,int):
                    data.extend(self.chunk(item))
                elif isinstance(item[1],list):
                    self.progress(entry["label"],completed,count)
                    data.extend(self.part(item,pool))
                    completed += 1
                else:
                    header,source,delta = (self.chunk(i) for i in item)
                    if len(source)!=len(delta):
                        raise ValueError("表情数据长度错误。")
                    mask = int.from_bytes(source,"little") ^ int.from_bytes(delta,"little")
                    data.extend(deflate(header + mask.to_bytes(len(source),"little"), self.runtime))
        if len(data) != outfit["size"] or digest(data) != outfit["sha"]:
            raise ValueError("外观还原结果与已签名文件不一致。")
        self.progress(entry["label"],count,count)
        return data