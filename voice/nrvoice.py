"""Small NRVOICE1 reader and writer. All PCM frames use 48 kHz, one channel."""
from pathlib import Path
import struct, io, math, hashlib
import numpy as np
import soundfile as sf
from struct import pack, unpack_from
RATE=48000
PRE=312
DUR=960
VHEADER=struct.Struct('<8sIIIIIfII')
RECORD=struct.Struct('<6I')
def need(value,msg):
    if not value:raise ValueError(msg)
def digest(b):
    return hashlib.sha256(b).digest()
def packets(ogg):
    cur=bytearray(); i=0
    while i<len(ogg):
        need(ogg[i:i+4]==b'OggS','bad Ogg stream')
        n=ogg[i+26]; segments=ogg[i+27:i+27+n]; i+=27+n
        for size in segments:
            cur.extend(ogg[i:i+size]);i+=size
            if size!=255:
                yield bytes(cur)
                cur.clear()
    need(not cur and i==len(ogg),'broken page')
def encode(x):
    bio=io.BytesIO()
    sf.write(bio,x,RATE,format='OGG',subtype='OPUS')
    header,tags,*block=packets(bio.getvalue())
    need(header[:10]==b'OpusHead\x01\x01' and unpack_from('<H',header,10)[0]==PRE and tags.startswith(b'OpusTags'),'unexpected header')
    need(len(block)==math.ceil((len(x)+PRE)/DUR),'unexpected packet duration')
    need(all(0<len(b)<=1275 for b in block),'invalid compressed frame')
    return b''.join(pack('<H',len(b))+b for b in block)
def dechunk(b):
    i=0;frames=[]
    while i<len(b):
        l=unpack_from('<H',b,i)[0]; i+=2
        need(0<l<=1275 and i+l<=len(b),'bad OPUS frame size')
        frames.append(b[i:i+l]);i+=l
    return frames
def _table(k):
    v=k<<24
    for _ in range(8):
        v=((v<<1) ^ (0x04c11db7 if v>>31 else 0))&0xffffffff
    return v
_table=[_table(k) for k in range(256)]
def page(k,flag,granule,chunks):
    laces=b''.join(b'\xff'*(len(x)//255)+bytes([len(x)%255]) for x in chunks)
    need(len(laces)<=255,'page too large')
    buf=bytearray(pack('<4sBBQIIIB',b'OggS',0,flag,granule,7163,k,0,len(laces))+laces+b''.join(chunks))
    # Ogg page CRC, distinct from the index hashes.
    v=0
    for b in buf:v=((v<<8)&0xffffffff)^_table[b^(v>>24)]
    struct.pack_into('<I',buf,22,v)
    return bytes(buf)
def decode(b,n):
    pk=dechunk(b); outs=[]
    need(len(pk)==math.ceil((n+PRE)/DUR),'bad packet or PCM frame count')
    outs.append(page(0,2,0,[pack('<8sBBHIhB',b'OpusHead',1,1,PRE,RATE,0,0)]))
    outs.append(page(1,0,0,[b'OpusTags'+pack('<I',2)+b'cc'+pack('<I',0)]))
    for i in range(0,len(pk),30):
        last=i+30>=len(pk)
        outs.append(page(len(outs),4 if last else 0,n+PRE if last else (i+30)*DUR,pk[i:i+30]))
    pcm,rate=sf.read(io.BytesIO(b''.join(outs)),dtype='float32')
    need(rate==RATE and pcm.ndim==1 and len(pcm)==n and np.isfinite(pcm).all(),'Opus decode failed')
    return pcm
def build(ident,name,rows,gain=1.,icon=None):
    need(0<=ident<=999999 and 0<gain<=2.5 and 0<len(rows)<1000,'header')
    name=name.encode('utf8')
    need(0<len(name)<=182,'name')
    seen={};records=[];data=bytearray()
    for media,cat,n,payload in rows:
        need(0<=cat<18 and n>0,'entry')
        if media in seen:
            offset,frames,old=seen[media]
            need(old==payload and n==frames,'inconsistent duplicate ID')
        else:
            offset=256+24*len(rows)+len(data);data.extend(payload)
            seen[media]=(offset,n,payload)
        records.append(RECORD.pack(media,cat,offset,len(payload),n,int.from_bytes(digest(payload)[:4],'little')))
    body=b''.join(records)+data
    hdr=VHEADER.pack(b'NRVOICE1',ident,0,ident if icon is None else icon,len(rows),256+len(body),gain,PRE,len(name))
    hdr=(hdr+name).ljust(224,b'\0')
    return hdr+digest(hdr+body)+body
def parse(raw):
    mag,ident,kind,icon,ct,sz,gain,delay,ln=VHEADER.unpack_from(raw)
    need(mag==b'NRVOICE1' and kind in [0,1] and 0<ct<=1024 and 0<ln<=184 and 0<gain<12 and sz==len(raw) and delay==PRE,'unsupported header')
    need(digest(raw[:224]+raw[256:])==raw[224:256],'file checksum')
    head=dict(id=ident,kind=kind,icon=icon,name=raw[40:40+ln].decode('utf8'),gain=gain,count=ct)
    out=[];by_id={};seen=set();spans=set()
    for i in range(ct):
        mid,cat,off,l,n,c=RECORD.unpack_from(raw,256+i*24);b=raw[off:off+l]
        need(256+ct*24<=off and off+l<=sz and l>0 and cat<18 and n>0,'out of range')
        need(digest(b)[:4]==c.to_bytes(4,'little'),'entry checksum')
        need((mid,cat) not in seen,'repeated entry')
        need(by_id.setdefault(mid,(off,l,n))==(off,l,n),'inconsistent media ID')
        seen.add((mid,cat));spans.add((off,off+l))
        out.append((mid,cat,n,b))
    pos=256+ct*24
    for a,c in sorted(spans):
        need(a==pos,'gaps in stream');pos=c
    need(pos==sz,'trailing data')
    return head,out
