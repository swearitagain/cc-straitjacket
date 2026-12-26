"""Read and compare the shipped GLB, then depth-test blink geometry."""
from pathlib import Path
import json,sys,struct,hashlib
import numpy as np
wd=Path(__file__).resolve().parent
orig=wd.parents[1]/'cc-expression/dist'
out=wd.parent/'out/face'
sys.path.insert(0,str(wd/'src'))
from validate import read_glb
def parse(f):
    d,a=read_glb(f.read_bytes())
    return {m['name']: dict(p=a(m['primitives'][0]['attributes']['POSITION']),uv=a(m['primitives'][0]['attributes']['TEXCOORD_0']),n=a(m['primitives'][0]['attributes']['NORMAL']),t=a(m['primitives'][0]['indices']).astype(int).reshape(-1,3),targets={name:(a(t['POSITION']),a(t['NORMAL'])) for name,t in zip(m['extras']['targetNames'],m['primitives'][0]['targets'])}) for m in d['meshes']}
old=parse(orig/'face.glb')
new=parse(out/'face.glb')
read=lambda p:json.loads(p.read_bytes())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert read(out/'skin.json')==read(orig/'skin.json')
assert sha(out/'face.glb')==sha(wd/'dist/face.glb')
report={'original':sha(orig/'face.glb'),'candidate':sha(out/'face.glb'),'events_unchanged':True,'meshes':{}}
def area(x,t):
    a,b,c=x[t].transpose(1,0,2)
    return np.cross(b-a,c-a)*.5
def mag(x):return np.linalg.norm(x,axis=-1)
def inspect(m,key):
    x=m['p'].astype(float)*1000
    t=m['t'];di=m['targets'][key][0];d=di.astype(float)*1000
    pos=(m['p']+di).astype(float)*1000
    A=area(x,t);B=area(pos,t)
    scale=mag(A)
    # Exact continuous extrema over [0,1] of the quadratic signed area projected on bind normals.
    def rel(y):return np.sum(A*area(y,t),axis=1)/(scale**2)
    f1=rel(x+d);fh=rel(x+.5*d)
    a=2*(1+f1-2*fh); b=f1-a-1
    u=np.where(a>1.e-12,np.clip(-b/(2*np.maximum(1.e-12,a)),0,1),1.)
    ratio=np.minimum(1,1+u*(b+a*u))
    _,first,idx=np.unique(x,axis=0,return_index=True,return_inverse=True)
    err=mag(d-d[first[idx]])
    f32min=min(rel((m['p']+np.float32(u)*di).astype(float)*1000).min() for u in np.linspace(0,1,33))
    return dict(peak_mm=float(mag(d).max()),seam_error_mm=float(err.max()),normal_error=float(abs(mag(m['n']+m['targets'][key][1])-1).max()),min_signed_ratio_over_full_interpolation=float(ratio.min()),min_signed_ratio_float32_33_steps=float(f32min),final_orientation_change=int((rel(pos)<0).sum()),final_near_degenerate=int((mag(area(x+d,t))<1.e-7).sum()),min_area_ratio_float32=float((mag(B)/scale).min()),min_area_mm2=float(mag(B).min()))
for name,m in new.items():
    q=old[name]
    assert all(np.array_equal(q[k],m[k]) for k in ('p','n','t','uv'))
    assert list(m['targets'])==list(q['targets']) and len(q['targets'])==16
    changed=[key for key in m['targets'] if any(not np.array_equal(x,y) for x,y in zip(m['targets'][key],q['targets'][key]))]
    assert changed==['Blink','Fall']
    t=report['meshes'][name]=dict(vertices=len(m['p']),triangles=len(m['t']),changed=changed,other_targets_byte_identical=True)
    for k in changed:
        t[k]={'before':inspect(q,k),'after':inspect(m,k)}
        cur=t[k]['after']
        assert cur['seam_error_mm']==0 and cur['normal_error']<1e-4 and cur['peak_mm']<20
        assert cur['min_signed_ratio_over_full_interpolation']>.075 and cur['min_signed_ratio_float32_33_steps']>.075
    print(name,t['Blink']['after'],flush=True)
    if name.endswith('Eye'):assert np.array_equal(*[m['targets'][key][0] for key in changed])
from depth import depth
report['depth_test']=[]
def visible(models,name,yaw,rate,pitch=0,key='Blink'):
    depthmaps=[]
    for m in models.values():
        pos=m['p']+m['targets'][key][0]
        if pitch:
            pos=pos.astype(float)
            sa=np.sin(np.radians(pitch));ca=np.cos(np.radians(pitch))
            pos[:,1]-=1.570
            pos[:,[1,2]]=pos[:,[1,2]]@np.array([[ca,sa],[-sa,ca]])
            pos[:,1]+=1.57
        depthmaps.append(depth(pos,m['t'],yaw,rate))
    f,e=depthmaps
    visible=e<f-1.e-4
    row=dict(key=key,build=name,yaw=yaw,pitch=pitch,rate=rate,visible_area_mm2=float(visible.sum()/rate**2),samples=int(visible.sum()))
    report['depth_test'].append(row);print(row,flush=True)
    (wd/'verification.json').write_text(json.dumps(report,indent=2),'utf8')
for key in ('Blink','Fall'):
    for yaw in [0,-25,25,-45,45,65,-65]:
        visible(new,'new',yaw,16 if yaw==0 else 6,key=key)
    for pitch in (-20,20):
        for yaw in (-35,0,35):visible(new,'new',yaw,6,pitch,key=key)
    visible(old,'old',0,16,key=key)
assert all(r['samples']==0 for r in report['depth_test'] if r['build']=='new')
from PIL import Image
a=np.asarray(Image.open(out/'expressions.png'))
b=np.asarray(Image.open(orig/'expressions.png'))
assert a.shape==b.shape==(1431,1216,3)
assert Image.open(out/'blink.png').size==Image.open(orig/'blink.png').size==(1512,775)
changed_tiles=[]
for index,key in enumerate(new['CCS3_Face']['targets']):
    i=95+(index//4)*328
    j=20+(index%4)*296
    if np.any(a[i:i+286,j:j+286] != b[i:i+286,j:j+286]):changed_tiles.append(key)
assert changed_tiles==['Blink','Fall']
report['changed_preview_tiles']=changed_tiles
report['previews']={k:sha(out/k) for k in ('expressions.png','blink.png')}
(wd/'verification.json').write_text(json.dumps(report,indent=2),'utf8')
print('Passed',len(report['depth_test']),'conditions, preview changes',changed_tiles)
