"""Build a signed, content-addressed offline package without modifying installed game data."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import io
import json
import lzma
import struct
import subprocess
import tempfile
import zipfile
import zlib

from slices import intervals, mesh_views, offset

def digest(data):
    return hashlib.sha256(data).hexdigest()

def binary_delta(a,b):
    assert len(a)==len(b)
    return (int.from_bytes(a,'little')^int.from_bytes(b,'little')).to_bytes(len(a),'little')

def compress(raw,kind,stride):
    if len(raw)<36:
        return 0,1,raw
    best=(0,1,raw)
    for s in (1,stride) if stride>1 and len(raw)>=16384 else (1,):
        data=b''.join(raw[i::s] for i in range(s)) if s!=1 else raw
        z=zlib.compress(data,9)
        if len(z)<len(best[2]):
            best=(1,s,z)
        if len(raw)>=4096 and len(z)>=65:
            z=lzma.compress(data,preset=6)
            if len(z)<len(best[2]):
                best=(2,s,z)
    return best

def encode(key,raw,kind,stride,cache):
    stored=cache/(key+'.'+str(stride)+'.blk')
    if stored.is_file():
        item=stored.read_bytes()
        if item[2:34]==hashlib.sha256(item[34:]).digest():
            return item[0],item[1],item[34:]
    codec,s,data=compress(raw,kind,stride)
    if len(data)>=128:
        stored.write_bytes(bytes((codec,s))+hashlib.sha256(data).digest()+data)
    return codec,s,data

class Library:
    def __init__(self,directory,exe,threads=5):
        self.dir=Path(directory)
        self.cache=self.dir/'objects'
        self.cache.mkdir(exist_ok=True,parents=True)
        self.native=Path(exe).resolve(strict=True)
        self.table={}
        self.rows=[]
        self.body=bytearray()
        self.jobs=ThreadPoolExecutor(max_workers=threads)
        self.pending=[]
        self.cost=Counter()
        self.face=None
        self.plans={}
    def queue(self,raw,kind,stride=1):
        key=digest(raw)
        if key not in self.table:
            self.table[key]=len(self.table)
            fut=self.jobs.submit(encode,key,raw,kind,stride,self.cache)
            self.pending.append((kind,len(raw),fut))
        return self.table[key]
    def flush(self):
        for kind,length,fut in self.pending:
            codec,stride,data=fut.result()
            self.rows.append([len(self.body),len(data),length,codec,stride])
            self.body.extend(data)
            self.cost[kind]+=len(data)
        self.pending.clear()
    def dcx(self,data):
        assert data[:4]==b'DCX\0' and data[40:44]==b'KRAK' and data[48]==6
        with tempfile.TemporaryDirectory(prefix='plain-',dir=self.dir) as td:
            start=Path(td)/'archive.dcx'
            dest=Path(td)/'data.bin'
            start.write_bytes(data)
            trace=subprocess.check_output([self.native,'plain',start,dest],cwd=self.native.parent,encoding='utf8')
            plain=dest.read_bytes()
        assert trace.split()[0].lower()==digest(plain)
        assert len(plain)==struct.unpack_from('>I',data,28)[0]
        refs=[]
        for start,length,kind in intervals(plain):
            part=plain[start:start+length]
            if kind=='mesh':
                refs.extend(self.queue(b,t,s) for b,t,s in mesh_views(part))
            else:
                refs.append(self.queue(part,kind,16 if kind=='dds' else 1))
        header=self.queue(data[:76],'dcx')
        self.flush()
        return [header,refs,digest(data)]
    def glb(self,body):
        data=zlib.decompress(body,-15)
        idx=28+struct.unpack_from('<I',data,12)[0]
        binary=data[idx:]
        if self.face is None:
            self.face=binary
            self.head=self.queue(binary,'face')
        return [self.queue(data[:idx],'face'),self.head,self.queue(binary_delta(binary,self.face),'face')]
    def skin(self,key,path):
        buf=path.read_bytes()
        seq=[]
        stop=0
        with zipfile.ZipFile(io.BytesIO(buf)) as z:
            assert z.testzip() is None
            for item in sorted(z.infolist(),key=lambda x:x.header_offset):
                if not item.filename.endswith(('.dcx','face.glb')):
                    continue
                i=offset(buf,item)
                assert stop<i
                seq.append(self.queue(buf[stop:i],'zip'))
                stop=i+item.compress_size
                raw=buf[i:stop]
                if item.filename.endswith('.dcx'):
                    assert item.compress_type==zipfile.ZIP_STORED
                    seq.append(self.dcx(raw))
                else:
                    assert item.compress_type==zipfile.ZIP_DEFLATED
                    seq.append(self.glb(raw))
        seq.append(self.queue(buf[stop:],'zip'))
        self.flush()
        self.plans[key]={'seq':seq,'sha':digest(buf),'size':len(buf)}
        print(key,len(self.table),round(len(self.body)/1048576,2),'MiB',flush=True)
    def finish(self):
        self.jobs.shutdown(wait=True)
        assert len(self.rows)==len(self.table)
        (self.dir/'library.bin').write_bytes(self.body)
        (self.dir/'library.json').write_text(json.dumps({'chunks':self.rows,'plans':self.plans},separators=(',',':')),encoding='utf8')
        (self.dir/'cost.json').write_text(json.dumps(self.cost,indent=2),encoding='utf8')
        print('Compressed MiB', {k:round(v/1048576,2)for k,v in self.cost.items()},flush=True)
