"""Author portable glTF 2.0 morph targets in original mesh coordinates."""
import json, struct, zipfile
import numpy as np

def make_glb(meshes, names):
    binary=bytearray()
    gltf=dict(asset={"version":"2.0","generator":"C.C. face builder"},buffers=[],accessors=[],bufferViews=[],meshes=[],nodes=[],scenes=[dict(nodes=[])],scene=0)
    def add(a, index=False, position=False):
        a=np.ascontiguousarray(a,dtype='<u2' if index else '<f4')
        b=a.reshape(-1) if index else a
        item={"bufferView":len(gltf["bufferViews"]),"componentType":5123 if index else 5126,"count":len(b),"type":"SCALAR" if index else "VEC"+str(a.shape[1])}
        if position:
            item["min"]=a.min(0).tolist()
            item["max"]=a.max(0).tolist()
        gltf['bufferViews'].append(dict(buffer=0,byteOffset=len(binary),byteLength=a.nbytes,target=34963 if index else 34962))
        binary.extend(a.tobytes())
        binary.extend(b'\0'*(-len(binary)%4))
        gltf["accessors"].append(item)
        return len(gltf['accessors'])-1
    for n,v,t,deltas in meshes:
        attrs=dict(POSITION=add(v['p'],position=True),NORMAL=add(v['n']),TEXCOORD_0=add(v['uv'][:,:2]))
        p=dict(attributes=attrs,indices=add(t,index=True),mode=4,targets=[dict(POSITION=add(dp,position=True),NORMAL=add(dn)) for dp,dn in deltas])
        gltf['nodes'].append(dict(name=n,mesh=len(gltf['meshes'])))
        gltf['scenes'][0]['nodes'].append(len(gltf['meshes']))
        gltf['meshes'].append(dict(name=n,primitives=[p],extras=dict(targetNames=names),weights=[0.0]*len(names)))
    gltf['buffers'].append(dict(byteLength=len(binary)))
    h=json.dumps(gltf,separators=(',',':'),ensure_ascii=False).encode('utf8')
    h+=b' ' *(-len(h)%4)
    return struct.pack('<4sIII4s',b'glTF',2,len(h)+len(binary)+28,len(h),b'JSON')+h+struct.pack('<I4s',len(binary),b'BIN\x00')+binary

def package(base, out, raw, events):
    with zipfile.ZipFile(base) as src,zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
        assert "face.glb" not in src.namelist()
        doc=json.loads(src.read('skin.json')) if 'skin.json' in src.namelist() else {}
        doc['face']=events
        for e in src.infolist():
            if e.filename!='skin.json':
                z.writestr(e,src.read(e))
        # Fixed release metadata for byte-identical standalone rebuilds.
        for name,payload in [('skin.json',json.dumps(doc,ensure_ascii=False,indent=2).encode('utf8')), ('face.glb',raw)]:
            info=zipfile.ZipInfo(name,(2026,12,26,12,36,48))
            z.writestr(info,payload,compress_type=zipfile.ZIP_DEFLATED,compresslevel=2)
