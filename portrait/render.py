"""Self-contained orthographic card renderer. Run using the CC expression environment."""
import os,sys,json,hashlib,math,struct,argparse
from pathlib import Path
from functools import lru_cache
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter,maximum_filter,minimum_filter
ROOT=Path(__file__).resolve().parent
OUT=ROOT/'dist'
SCR=ROOT/'scratch'
OUT.mkdir(exist_ok=True);SCR.mkdir(exist_ok=True)
SOURCE=ROOT.parent/'cc-straitjacket/build/revised/export'
REF=ROOT.parent/'cc-expression/base'
MORPH=ROOT.parent/'cc-expression/dist/face.glb'
from numpy import maximum as mx
def digest(path):
 with path.open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
layout=np.dtype([('p','<3f'),('n','<3f'),('t','<4f'),('uv','<4f'),('color','4u1'),('indices','4u1'),('weights','<4f')])
def morph_data():
 raw=MORPH.read_bytes()
 magic,ver,size,js,tag=struct.unpack_from('<4sIII4s',raw)
 assert magic==b'glTF' and size==len(raw)
 doc=json.loads(raw[20:20+js])
 def value(i):
  a=doc['accessors'][i];b=doc['bufferViews'][a['bufferView']]
  return np.frombuffer(raw,'<f4',count=a['count']*3,offset=b['byteOffset']+28+js).reshape(-1,3)
 out={}
 for m in doc['meshes']:
  pr=m['primitives'][0]
  shape={key:value(t['POSITION']) for key,t in zip(m['extras']['targetNames'],pr['targets'])}
  out[m['name']]=value(pr['attributes']['POSITION']),shape
 return out
@lru_cache(None)
def assets():
 morph=morph_data();out=[]
 for key in ['hd','bd','am']:
  spec=json.loads((SOURCE/(key+'_spec.json')).read_bytes())
  raw=(SOURCE/(key+'_geom.bin')).read_bytes();pos=0
  for m in spec['meshes']:
   name=spec['materials'][m['material_index']]['name']
   v=np.frombuffer(raw,dtype=layout,count=m['vert_count'],offset=pos)
   pos+=v.nbytes
   t=np.frombuffer(raw,dtype='<u4',count=m['idx_count'],offset=pos).reshape(-1,3)
   pos+=t.nbytes
   p=np.array(v['p'])
   if name in morph:
    rest,keys=morph[name]
    assert np.array_equal(rest,p)
    p+=.85*keys['Irony']+.28*keys['HalfSmile']+.20*keys['Composed']
   out.append((name[5:],key,p*1000,v['n'],v['uv'][:,:2],t))
  assert pos==len(raw)
 return out
@lru_cache(None)
def texture(name):
 fn='CCS3_'+{'Suit':'Body','Ornament':'Orn'}.get(name,name)+'_D.png'
 return np.asarray(Image.open(REF/fn).convert('RGB'))
def ramp(x):
 d=np.clip(x,0,1)
 return d*d*(3-2*d)
def rotation(a,b,c):
 x,y,z=np.radians([a,b,c])
 S,C=np.sin,np.cos
 return np.array([[C(z),-S(z),0],[S(z),C(z),0],[0,0,1]]) @ np.array([[1,0,0],[0,C(y),-S(y)],[0,S(y),C(y)]])@np.array([[C(x),0,S(x)],[0,1,0],[-S(x),0,C(x)]])
def draw(name,p,n,u,t,S,origin,frame):
 img,depth,kind=frame
 C=p.copy()
 C[:,:2]=(C[:,:2]-np.array(origin))*[S,-S]+img.shape[0]/2
 SIZE=img.shape[0]
 idx_kind=['','Face','Eye','Ornament','Hair','Suit','Skin'].index(name)
 low=C[t,:2].min(1);high=C[t,:2].max(1)
 keep=((low[:,0]<SIZE)&(low[:,1]<SIZE)&(high[:,0]>0)&(high[:,1]>0))
 t=t[keep];trs=C[t]
 tex=texture(name) if len(t) else None
 for start in range(0,len(t),256):
  pt=trs[start:start+256]
  lo=np.maximum(pt[:,:,:2].min(1).astype(int),0)
  hi=np.minimum(pt[:,:,:2].max(1).astype(int),SIZE-1)
  dim=np.maximum(hi-lo+1,0)
  sz=dim[:,0]*dim[:,1]
  i=np.repeat(np.arange(len(pt)),sz)
  if not len(i):continue
  pix=np.arange(len(i))-np.repeat(np.cumsum(sz)-sz,sz)
  x=pix%dim[i,0]+lo[i,0];y=pix//dim[i,0]+lo[i,1]
  a,b,c=pt[i].transpose(1,0,2)
  ab,ac=b-a,c-a
  area=ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]
  x0=x+.5-a[:,0];y0=y+.5-a[:,1]
  use=np.abs(area)>1e-6
  area[~use]=1
  h=(ac[:,1]*x0-ac[:,0]*y0)/area
  k=(ab[:,0]*y0-ab[:,1]*x0)/area
  m=(h>=-1e-5)&(k>=-1e-5)&(h+k<=1.00001)&use
  x,y,i,h,k=x[m],y[m],i[m],h[m],k[m]
  z=(a[m,2]+ab[m,2]*h+ac[m,2]*k)
  np.minimum.at(depth,(y,x),z)
  m=z<=depth[y,x]+1.e-7
  x,y,i,h,k=x[m],y[m],i[m],h[m],k[m]
  w=np.stack([1-h-k,h,k],1)
  tri=t[i+start]
  uv=np.einsum('ij,ijk->ik',w,u[tri])
  rgb=tex[(uv[:,1]%1*tex.shape[0]).astype(int)%tex.shape[0],(uv[:,0]%1*tex.shape[1]).astype(int)%tex.shape[1],:3].astype(float)
  normal=np.einsum('ij,ijk->ik',w,n[tri])
  normal/=np.maximum(np.linalg.norm(normal,axis=1)[:,None],1.e-5)
  nx,ny,nz=normal.T
  fy=y/SIZE
  light=np.clip(-.56*nx+.66*ny-.51*nz,-1,1)
  rim=mx(0,1-np.abs(nz))**3
  if name=='Hair':
   rgb=(rgb-90)*1.36+88
   rgb=rgb*np.column_stack([.88+.32*light,.95+.21*light,1.33+.08*light])+np.array([3,7,10])
   rgb+=((.35+.65*mx(0,-nx))*rim)[:,None]*[95,100,60]
   hlt=mx(0,1-np.abs(ny-.42)*7)**2
   rgb+=hlt[:,None]*[25,21,9]
   # Broad anisotropic highlights track the hair's curvature.
   glint=mx(0,1-np.abs(ny-.32)*3.1)**1.5
   rgb+=glint[:,None]*[14,11,6]
   rgb+=(mx(0,-nx-.46)*np.clip(1-fy*1.5,.25,1))[:,None]*[62,59,21]
   rgb*=np.clip(1.06-fy*.23,.82,1.02)[:,None]
  elif name in ('Face','Skin'):
   rgb=rgb*(.956+.102*light[:,None])*[1.04,1.01,1.015]
  elif name=='Eye':
   rgb=(rgb-120)*1.16+120
   rgb*=np.array([1.025,1.0,.94])
  else:
   rgb=(rgb-95)*1.09+95
   rgb*=np.column_stack([.90+.27*light,.93+.24*light,1.0+.17*light])
  img[y,x,:]=np.clip(rgb,0,255)
  kind[y,x]=idx_kind
def render(size,yaw=15,pitch=-4,roll=-2,span=315,ox=-5,oy=1563):
 y,x=np.mgrid[:size,:size]/size
 glow=np.exp(-((x-.68)**2+(y-.39)**2)*3.7)
 rgb=np.array([24,30,44])+glow[...,None]*np.array([35,44,51])
 depth=np.full((size,size),1100.)
 kind=np.zeros((size,size),np.uint8)
 R=rotation(yaw,pitch,roll)
 for name,part,p,n,u,t in assets():
  center=np.array([0.,1560.,54.])
  pos=(p-center)@R.T+center
  draw(name,pos,n@R.T,u,t,size/span,(ox,oy),(rgb,depth,kind))
 # Contact ink at depth steps; warm light from upper-left.
 mask=kind>0
 local=minimum_filter(depth,size=2*max(1,round(size/650))+1)
 behind=depth-local
 edge=np.clip(behind/14,0,1)
 rgb*=1.-edge[...,None]*np.where(mask[...,None],.55,.32)
 rim=mask&(maximum_filter(depth,size=2*max(1,round(size/250))+1)>900)
 rgb+=rim[...,None]*np.clip((.8-x)*1.45+.05,0,1)[...,None]*[60,50,24]
 # Receive soft occlusion on face, hair and collar each time the rays emerge beyond the fringe.
 dy,dx=int(size*.018),int(size*.009)
 behind=depth-np.pad(depth,((dy,0),(dx,0)),mode='edge')[:size,:size]
 projected=gaussian_filter(((behind>4)&mask).astype('f4'),max(1,size*.008))
 rgb*=1.-projected[...,None]*np.where((kind==1)[...,None],[.055,.123,.125],[.11,.106,.09])
 aog=gaussian_filter((kind==4).astype('f4'),size*.017)
 rgb*=1.-(aog*(kind==1))[...,None]*[.085,.23,.215]
 ruby=(kind==3)&(rgb[...,0]>100)&(rgb[...,0]>rgb[...,1]*1.8)
 rgb[ruby]=rgb[ruby]*[1.42,1.15,1.25]+[27,7,8]
 fire=gaussian_filter(ruby.astype(float),max(.4,size/96))
 rgb+=fire[...,None]*[84,21,12]
 return np.clip(rgb,0,255).astype('u1'),mask

def release(size):
 outputs={}
 variants={256:"CC皮肤",512:"CC皮肤-512",128:"CC皮肤-128",160:"CC皮肤-160",64:"CC皮肤-64"}
 pixels,mask=render(size,15,-4,-2,315,-4,1563)
 bg=Image.fromarray(pixels)
 alpha=Image.fromarray(np.dstack([pixels,mask.astype(np.uint8)*255]))
 for width,stem in variants.items():
  for transparent,source in ((False,bg),(True,alpha)):
   name=(stem+('.png' if not transparent else '-voice.png'))
   dest=OUT/name
   target=source.resize((width,width),Image.Resampling.LANCZOS)
   target.save(dest,compress_level=9)
   with Image.open(dest) as check:
    check.load()
    assert check.size==(width,width)
    assert check.mode==('RGBA' if transparent else 'RGB')
    assert np.array_equal(np.asarray(target),np.asarray(check))
    if transparent:
     assert check.getchannel('A').getextrema()==(0,255)
   outputs[name]={'size':[width,width],'mode':target.mode,'sha256':digest(dest),'bytes':dest.stat().st_size}
 info={'model':'CC皮肤','render':'orthographic direct mesh rasterization','camera':{'yaw':15,'pitch':-4,'roll':-2,'span_mm':315,'offset_mm':[-4,1563]},'samples':size,
       'morph':{'Irony':.85,'HalfSmile':.28,'Composed':.20},'files':outputs,
       'inputs':{str(p.relative_to(ROOT.parent)):digest(p) for p in [MORPH,*[SOURCE/f'{p}_{ext}' for p in ('hd','bd','am') for ext in ('geom.bin','spec.json')],*sorted(REF.glob('CCS3_*_D.png'))]}}
 (ROOT/'audit.json').write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print(json.dumps(outputs,ensure_ascii=False,indent=2))
if __name__=='__main__':
 ap=argparse.ArgumentParser()
 ap.add_argument('--size',type=int,default=1536,choices=[1024,1536,2048])
 release(ap.parse_args().size)

