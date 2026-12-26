from pathlib import Path
import sys,os,hashlib,shutil,zipfile,struct,json,subprocess
w=Path(__file__).resolve().parents[1]
home=w.parent
out=w/'dist'/'CC皮肤'
out.mkdir(parents=True,exist_ok=True)
assets=w/'assets'
assets.mkdir(exist_ok=True)
def sha(b):return hashlib.sha256(b).hexdigest()
def encode(j):return (json.dumps(j,ensure_ascii=False,indent=2)+'\n').encode('utf8')
def runtime():
    rt=out/'runtime';rt.mkdir(exist_ok=True)
    python=Path(sys.base_prefix)
    assert sys.version_info[:2]==(3,14)
    for n in ('python.exe','python314.dll','python3.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt'):
        shutil.copy2(python/n,rt/n)
    for n in ('_bz2.pyd','_lzma.pyd','_zstd.pyd','select.pyd','unicodedata.pyd','_hashlib.pyd','libcrypto-3-x64.dll','_ctypes.pyd','libffi-8.dll','zlib1.dll','_socket.pyd','_queue.pyd','_decimal.pyd'):
        shutil.copy2(python/'DLLs'/n,rt/n)
    (rt/'python314._pth').write_text('python314.zip\n.\n','ascii')
    with zipfile.ZipFile(rt/'python314.zip','w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for f in (python/'Lib').rglob('*.py'):
            rel=f.relative_to(python/'Lib')
            if not set(rel.parts).intersection({'site-packages','test','tests','tkinter','idlelib','turtledemo','venv','ensurepip','unittest','pydoc_data','distutils','__pycache__'}):z.write(f,rel.as_posix())
def assets_build():
    src=home/'cc-release/out'
    pr=home/'cc-portrait/dist'
    shutil.copy2(pr/'CC皮肤.png',out/'CC皮肤.png')
    shutil.copy2(pr/'CC皮肤.png',assets/'portrait.png')
    shutil.copy2(pr/'CC皮肤-voice.png',assets/'27163.png')
    shutil.copy2(pr/'CC皮肤-512.png',out/'CC皮肤-大图.png')
    base=src/'glow-switch/CC_Straitjacket.zip'
    asm=json.loads((src/'glow-switch/assembly.json').read_bytes())
    assert sha(base.read_bytes())==asm['sha256']
    with zipfile.ZipFile(base) as z,zipfile.ZipFile(assets/'glow-switch.zip','w') as dst:
        for n in sorted(z.namelist()):
            b=z.read(n)
            if n=='skin.json':
                j=json.loads(b);j['name']='CC皮肤';b=encode(j)
            dst.writestr(zipfile.ZipInfo(n,(2026,12,26,0,0,0)),b,compress_type=zipfile.ZIP_DEFLATED,compresslevel=2)
    pose_src=src/'glow-switch/CC_Straitjacket.json'
    assert sha(pose_src.read_bytes())==asm['pose']
    pose_obj=json.loads(pose_src.read_bytes().decode('utf-8-sig'))
    assert pose_obj.get('facial')=={'enabled':True}
    (assets/'pose.json').write_bytes(encode(pose_obj))
    val=json.loads((src/'voice/validation.json').read_bytes())
    v_src=src/'voice/local/27163-1.0.0-full.nrvoice'
    assert sha(v_src.read_bytes())==val['sha256']['27163-1.0.0-full.nrvoice']
    raw=bytearray(v_src.read_bytes())
    assert raw[:8]==b'NRVOICE1' and raw[224:256]==hashlib.sha256(raw[:224]+raw[256:]).digest()
    label='CC皮肤'.encode('utf8')
    struct.pack_into('<I',raw,36,len(label))
    raw[40:224]=label.ljust(184,b'\0')
    raw[224:256]=hashlib.sha256(raw[:224]+raw[256:]).digest()
    (assets/'27163-1.0.0-full.nrvoice').write_bytes(raw)
    print('assets',[(f.name,f.stat().st_size) for f in sorted(assets.iterdir())])
if __name__=='__main__':
    if '--runtime' in sys.argv:runtime()
    if '--assets' in sys.argv:assets_build()

