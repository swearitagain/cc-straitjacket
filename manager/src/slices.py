"""Lossless BND component boundaries. DDS chunks use complete authored mip levels."""
import struct

def offset(buf,item):
    p=item.header_offset
    return p + 30 + sum(struct.unpack_from('<HH',buf,p+26))

def intervals(a):
    assert a[:4]==b'BND4' and struct.unpack_from('<I',a,12)[0]==3
    parts={}
    for j in range(3):
        n,p=struct.unpack_from('<Q8xI',a,64+36*j+8)
        parts[a[p:p+4]]=(p,n)
    p,_=parts[b'TPF\0']
    count=struct.unpack_from('<I',a,p+8)[0]
    chunks=[]
    for j in range(count):
        rel,size,_,_,levels,_,_,_=struct.unpack_from('<IIBBBBII',a,p+16+20*j)
        b=p+rel
        assert a[b:b+4]==b'DDS '
        w,h=struct.unpack_from('<II',a,b+12)
        assert w==h and w<=2048 and levels==struct.unpack_from('<I',a,b+28)[0]
        assert struct.unpack_from('<I',a,b+128)[0] in (98,99)
        cursor=b+148
        for k in range(levels):
            dim=w>>k
            n=((dim+3)//4)**2*16
            chunks.append((cursor,n,'dds'))
            cursor+=n
        assert cursor==b+size
    for name,kind in [(b'FLVE','mesh'),(b'BND4','anim')]:
        i,n=parts[name]
        chunks.append((i,n,kind))
    p=0
    for i,n,role in sorted(chunks):
        assert i>=p
        if i>p:
            yield p,i-p,'header'
        yield i,n,role
        p=i+n
    if p<len(a):
        yield p,len(a)-p,'header'

def mesh_views(blob):
    """Keep full FLVER2 metadata and material tables. Share repeated index/vertex streams."""
    assert blob[:8]==b'FLVER\0L\0'
    d,_,nd,nm,nb,ns,nv=struct.unpack_from('<7I',blob,12)
    nf=struct.unpack_from('<I',blob,80)[0]
    cursor=128+nd*64+nm*32+nb*128+ns*48
    pieces=[]
    for j in range(nf+nv):
        _,_,u,v,w,_,size,addr=struct.unpack_from('<8I',blob,cursor+32*j)
        if j<nf:
            stride=size//8
            assert stride in (2,4) and u*stride==w
            pieces.append((d+v,w,'index',stride))
        else:
            assert u*v==size and u>0
            pieces.append((d+addr,size,'vertex',u))
    p=0
    for i,n,kind,stride in sorted(pieces):
        assert p<=i and i+n<=len(blob)
        if i>p:
            yield blob[p:i],'model',1
        yield blob[i:i+n],kind,stride
        p=i+n
    if p<len(blob):
        yield blob[p:],'model',1