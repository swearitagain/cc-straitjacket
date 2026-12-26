"""Build self-contained glTF targets for the C.C. Straitjacket release."""
from pathlib import Path
from morph import Head
from gltf_export import make_glb, package
import json, hashlib, zipfile, argparse
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'base'
NAME='CC_Straitjacket'
# White straitjacket C.C. keeps a level stare. Give the combat states
# smaller movements than critical health and let rare gestures carry the irony.
SHAPES={
    'Blink':dict(shut=1),
    'Composed':dict(shut=.067,smile=-.06,brow=-.18,tilt=.32),
    'HalfSmile':dict(shut=.125,smile=1.28,smirk=.86,spread=.37,brow=.28,asym=.64),
    'Concentrate':dict(tilt=3.25,brow=-1.05,shut=.13,squint=.04,smile=-.46),
    'Strike':dict(tilt=4.35,brow=-1.45,gape=1.16,shut=.18,squint=.055,spread=.32),
    'Call':dict(tilt=3.15,brow=-.42,gape=4.4,smile=-.08,shut=.075,spread=-.28),
    'Pain':dict(shut=.415,tilt=-2.65,brow=-1.62,gape=1.85,smile=-.92,smirk=.38,asym=-.35,spread=.2),
    'Fall':dict(shut=1,tilt=-2.60,brow=-.65,gape=1.5,smile=-1.15),
    'Relief':dict(smile=.92,brow=.46,tilt=-.75,shut=.19,up=-.45,gape=.68),
    'Guard':dict(tilt=3.42,brow=-.77,smile=-.34,shut=.21,gaze=-.70),
    'Sip':dict(tilt=-.3,spread=-2.6,gape=2.36,shut=.24,brow=.35,up=-.8),
    'Doubt':dict(asym=2.25,brow=.7,tilt=-.62,smile=-1.08,smirk=-.52,gaze=-1.27,shut=.14),
    'Irony':dict(shut=.235,gaze=1.1,smile=.56,smirk=1.69,brow=.85,asym=1.67,up=-.19),
    'Kind':dict(shut=.135,smile=1.68,spread=.6,brow=.52,tilt=-1.12,up=-.25),
    'Strain':dict(shut=.595,tilt=-2.9,smile=-1.23,brow=-1.7,gape=3.36,up=-1.15),
    'Aside':dict(gaze=2.,up=-.76,smirk=.22,smile=-.42,asym=.86,tilt=-.72,shut=.205)
}
EVENTS={
 'blink':'Blink','idle':['Composed','Aside'],'move':'Composed',
 'attack':['Concentrate','Strike'],'skill':['Call','Concentrate'],'hurt':'Pain',
 'down':'Fall','revive':'Relief','dodge':'Guard','sprint':'Concentrate',
 'drink':'Sip','empty':'Doubt','gesture':['HalfSmile','Kind','Irony'],'lowhp':'Strain','bored':'Aside'
}

def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()

def unit(d):
    return d/np.maximum(np.linalg.norm(d,axis=1)[:,None],1.e-15)

def normals(p,t):
    accum=np.zeros_like(p,dtype=float)
    a,b,c=p[t].transpose(1,0,2)
    area=np.cross(b-a,c-a)
    for i in range(3):
        np.add.at(accum,t[:,i],area)
    return unit(accum)

def generate():
    head=Head(BASE)
    built=[]
    for n,(v,t) in head.original.items():
        basen=normals(v['p'],t)
        deltas=[]
        for key,params in SHAPES.items():
            delta=head.morph(n,**params)
            # Preserve the original toon normals. Blend geometric response only
            # where deformations are visible and damp the very thin lash strips.
            changed=np.linalg.norm(delta,axis=1)
            geom=normals(v['p'].astype(float)+delta,t)
            strength=np.minimum(changed*800,.3)[:,None]
            dn=unit(v['n']+(geom-basen)*strength)-v['n']
            dn[changed<1.e-6]=0
            assert np.all(np.isfinite(delta)) and np.all(np.isfinite(dn))
            deltas.append((delta,dn))
        built.append((n,v,t,deltas))
    return head,built

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--input',type=Path,default=BASE/(NAME+'.zip'))
    ap.add_argument('--compatible-head',action='store_true',help='Confirm prechecked replacement HD with identical UV/position correspondence')
    ap.add_argument('--out',type=Path,default=ROOT/'dist')
    a=ap.parse_args()
    with zipfile.ZipFile(a.input) as z:
        orig=json.loads((BASE/'audit.json').read_bytes())
        hd=z.read('parts/hd_m_7163.partsbnd.dcx')
        if hashlib.sha256(hd).hexdigest()!=orig['parts']['hd']['sha256'] and not a.compatible_head:
            raise ValueError('New HD must be independently checked for Face and Eye correspondence')
        if 'skin.json' in z.namelist() and 'face' in json.loads(z.read('skin.json')):
            raise ValueError('Input already has its own face binding')
    out=a.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    cfg=json.loads((BASE/'audit.json').read_bytes())
    assert digest(BASE/(NAME+'.zip'))==cfg['zip']
    head,built=generate()
    glb=make_glb(built,list(SHAPES))
    (out/'face.glb').write_bytes(glb)
    path=out/(NAME+'.zip')
    if path.resolve()==a.input.resolve():raise ValueError('choose separate output')
    package(a.input,path,glb,EVENTS)
    (out/(NAME+'.json')).write_bytes((BASE/(NAME+'.json')).read_bytes())
    with zipfile.ZipFile(a.input) as z1,zipfile.ZipFile(path) as z2:
        assert z2.testzip() is None
        assert len(set(z2.namelist()))==len(z2.namelist())
        for f in z1.namelist():
            if f!='skin.json':assert z1.read(f)==z2.read(f), f
        note=z2.read('skin.json')
        (out/'skin.json').write_bytes(note)
    audit=dict(zip=digest(path),base=digest(a.input),profile=digest(out/(NAME+'.json')),glb=digest(out/'face.glb'),
               vertices={n:len(v)for n,v,t,d in built},events=EVENTS,names=list(SHAPES),
               peak_mm={n:round(max(np.linalg.norm(d[i][0],axis=1).max() for _,v,t,d in built)*1000,3) for i,n in enumerate(SHAPES)})
    (out/'audit.json').write_text(json.dumps(audit,indent=2),encoding='utf8')
    print(path,audit['zip'],len(glb),audit['peak_mm'])
if __name__=='__main__':main()
