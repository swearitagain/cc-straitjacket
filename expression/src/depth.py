"""Depth-only, orthographic visibility sampling. Distance units in mm."""
import numpy as np


def depth(xyz,t,angle,rate=4):
    sa=np.sin(np.deg2rad(angle));ca=np.cos(np.deg2rad(angle))
    shape=(int(46*rate),int(175*rate))
    zbuf=np.full(shape,np.inf)
    p=xyz.astype(float)*1000
    p[:,2]-=38.
    p[:,[0,2]]=p[:,[0,2]]@np.array([[ca,sa],[-sa,ca]])
    p[:,:2]=(p[:,:2]-np.array([-87.5,1546]))*rate
    Y,X=shape
    points=p[t]
    filt=(points[:,:,1].max(1)>0)&(points[:,:,1].min(1)<Y)
    points=points[filt]
    for off in range(0,len(points),400):
        tri=points[off:off+400]
        lo=np.maximum(0,np.floor(tri[:,:,:2].min(1)).astype(int))
        hi=np.minimum(np.array([X-1,Y-1]),np.ceil(tri[:,:,:2].max(1)).astype(int))
        widths=np.maximum(hi-lo+1,0)
        counts=widths.prod(1)
        if not counts.sum():continue
        ind=np.repeat(np.arange(len(counts)),counts)
        pix=np.arange(len(ind))-np.repeat(counts.cumsum()-counts,counts)
        x,y=pix%widths[ind,0]+lo[ind,0],pix//widths[ind,0]+lo[ind,1]
        a,b,c=tri[ind].transpose(1,0,2)
        u,v=b-a,c-a
        D=u[:,0]*v[:,1]-u[:,1]*v[:,0]
        safe=np.abs(D)>1.e-10; D[~safe]=1
        i,j=x+.5-a[:,0],y+.5-a[:,1]
        bu=(v[:,1]*i-v[:,0]*j)/D; bv=(u[:,0]*j-u[:,1]*i)/D
        take=(bu>=0)&(bv>=0)&(bu+bv<=1)&safe
        z=a[:,2]+bu*u[:,2]+bv*v[:,2]
        np.minimum.at(zbuf,(y[take],x[take]),z[take])
    return zbuf
