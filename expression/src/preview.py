"""Offline orthographic rasterizer. Not an in-game rendering."""
import numpy as np
from PIL import Image

def raster(p,u,t,cm,texture,img,depth,S,origin):
    coord=p.copy()
    coord[:,:2]=(coord[:,:2]-np.array(origin))*[S,-S]+img.shape[0]/2
    points=coord[t]
    for start in range(0,len(t),1024):
        pt=points[start:start+1024]
        lo=np.maximum(pt[:,:,:2].min(axis=1).astype(int),0)
        hi=np.minimum(pt[:,:,:2].max(axis=1).astype(int),img.shape[0]-1)
        dim=np.maximum(hi-lo+1,0)
        size=dim[:,0]*dim[:,1]
        i=np.repeat(np.arange(len(pt)),size)
        if not len(i):continue
        pix=np.arange(len(i))-np.repeat(size.cumsum()-size,size)
        x=pix%dim[i,0]+lo[i,0]
        y=pix//dim[i,0]+lo[i,1]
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
        m=z<=depth[y,x]+1.e-8
        x,y,i,h,k=x[m],y[m],i[m],h[m],k[m]
        w=np.stack([1-h-k,h,k],1)
        idx=t[i+start]
        uv=np.einsum('ij,ijk->ik',w,u[idx])
        rgb=texture[(uv[:,1]%1*texture.shape[0]).astype(int)%texture.shape[0],(uv[:,0]%1*texture.shape[1]).astype(int)%texture.shape[1],:3]
        smooth=np.einsum('ij,ij->i',w,cm[idx])
        img[y,x,:]=np.clip(rgb*smooth[:,None],0,255).astype('u1')

def draw(assets, folder, size=520, yaw=0):
    img=np.zeros((size,size,3),dtype='u1')+[21,29,37]
    depth=np.full(img.shape[:2],1e5)
    for n,v,t in assets:
        uv=v['uv'][:,:2].copy()
        tex=np.asarray(Image.open(folder/(n.replace('Ornament','Orn')+'_D.png')).convert('RGB'))
        pos=v['p'].copy()*1000
        a=np.deg2rad(yaw);pos[:,2]-=38
        pos[:,[0,2]]=pos[:,[0,2]] @ np.array([[np.cos(a),np.sin(a)],[-np.sin(a),np.cos(a)]])
        cm=np.clip(.92 - v['n'][:,2]*.09 + v['n'][:,1]*.09,.74,1.05)
        raster(pos,uv,t,cm,tex,img,depth,size/170,(0.,1570.))
    return Image.fromarray(img.astype('u1'))

