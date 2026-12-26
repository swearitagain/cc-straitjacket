"""Sculpt animation in bind space. All distances in millimetres except GLB output."""
from pathlib import Path
import numpy as np
from mesh_io import meshes
def components(v,t,mode="idx"):
    ids=np.arange(len(v))
    def root(i):
        while ids[i]!=i: ids[i],i=ids[ids[i]],ids[i]
        return i
    if mode=="merged":
        seen={}
        for i,p in enumerate(v["p"]):
            k=tuple(np.round(p,6))
            ids[i]=seen.setdefault(k,i)
    for a,b,c in t:
        a=root(a);ids[root(b)]=a;ids[root(c)]=a
    from collections import defaultdict
    comp=defaultdict(list)
    for i in range(len(ids)):comp[root(i)].append(i)
    return [np.asarray(i) for i in sorted(comp.values(),key=len,reverse=True)]

def smooth(t):
    t = np.clip(t,0,1)
    return t*t*(3-2*t)

def weld_deltas(pos,d):
    # FLVER splits UV islands and hard normal boundaries. Do not shear across seams.
    _,ids,counts=np.unique(np.round(pos,5),axis=0,return_inverse=True,return_counts=True)
    total=np.zeros((len(counts),3))
    np.add.at(total,ids,d)
    return (total/counts[:,None])[ids]

class Head:
    def __init__(self,source):
        hd={n:(v,t) for n,v,t in meshes(Path(source),'hd') if n in ('CCS3_Face','CCS3_Eye')}
        self.original=hd
        self.islands={}
        for n,(v,t) in hd.items():
            cp=components(v,t)
            labels=np.full(len(v),-1,dtype=int)
            for i,idx in enumerate(cp):
                labels[idx]=i
            self.islands[n]=labels
        v,t=hd['CCS3_Face']
        assert len(v)==8594 and len(hd['CCS3_Eye'][0])==1270
        # Piecewise linear curves from the positive-side eyelid stitch loop (mirrored).
        upper=[4200,4189,4187,4177,4175,4166,4164,4155,4153,4129,4127,4106,4104,4095,4093,4084,4086,4062,4069,4066,4077,4074,4083,4080,4091,4088]
        lower=[4200,4202,6974,4217,4220,4222,4228,4230,4240,4242,4247,967,971,973,979,981,4141,4136,4139,4115,4118,4088]
        self.lids=[v['p'][idx].astype(float)*1000 for idx in (upper,lower)]
        self.terminal=(self.lids[0][0,0],self.lids[0][-1,0])
        assert all(np.min(np.diff(a[:,0]))>0 for a in self.lids)
        self.top=upper
        self.bottom=lower
    def morph(self,n,*,shut=0,squint=0,arch=0,brow=0,tilt=0,asym=0,smile=0,gape=0,spread=0,left=0,right=0,gaze=0,smirk=0,up=0):
        v,t=self.original[n]
        pos=v['p'].astype(float)*1000
        x,y,z=pos.T
        ax=np.abs(x)
        face=n=='CCS3_Face'
        island=self.islands[n]
        d=np.zeros_like(pos)
        closed=np.clip(shut+np.where(x>0,left,right),0.,1.)
        lo,hi=self.terminal
        u=np.clip((ax-lo)/(hi-lo),0,1)
        # Reconstruct upper/lower rim positions along X at the vertex, and join at
        # a common curved crease during blinks. The eyeball and pupil sink back.
        (ty,tz),(by,bz)=[(np.interp(ax,edge[:,0],edge[:,1]),np.interp(ax,edge[:,0],edge[:,2])) for edge in self.lids]
        mid=(ty+by)*.5
        delta=ty-by
        arc=np.sin(np.pi*u)
        crease=1567.22 + 6.08*u - (4.25-arch*8.4)*arc
        cz=tz*.55+bz*.45-1.1*arc
        if face:
            lid=np.isin(island,[2,3,13,14])
            skin=(island==0)
            isTop=y>mid
            # Keep lashes readable through the blink. Control heaviness separately
            # from brow rotation and preserve the inner and outer corner.
            fall=(1-smooth(np.maximum(0,lo-ax)/12))*(1-smooth(np.maximum(0,ax-hi)/12))
            faceWeight=fall*(1-smooth(np.maximum(y-ty,by-y)/17))*(1-smooth((z-10)/13))
            w=np.where(lid,1,np.where(skin,faceWeight,0))
            lashDist=np.where(isTop,y-ty,y-by)
            relativeShift=np.where(lid, -.33*lashDist,0)
            shift=(crease-np.where(isTop,ty,by)+relativeShift)
            d[:,1]+=w*(closed*shift+np.where(isTop,-squint*.73,squint*.27)*delta*arc)
            d[:,2]+=w*(closed*(cz-np.where(isTop,tz,bz))-np.abs(squint)*.45*arc)
            # Keep slight relief of eyelid crease and avoid flickering overlays.
            # Smooth corner lashes using a full-width reference, not the rim's
            # vertical tangent at x_lo/x_hi. Sink the second line behind skin.
            a0=np.clip((ax-14.5)/47.,0,1)
            tangent=(6.08-(4.25-arch*8.4)*np.pi*np.cos(u*np.pi))/(hi-lo)
            lash_y=crease+tangent*np.clip(ax-np.clip(ax,lo,hi),-5.,4.)
            normal_y=np.interp(ax,[14.,20.,26.,32.,38.,46.,51.,56.,61.],[1573.,1576.,1578.3,1579.,1579.7,1580.,1579.,1576.,1574.])
            line_top=smooth((y-mid+2.)/4.)
            height=(np.clip((y-normal_y)*.61,-1.5,2.35)*line_top+np.clip((y-by)*.17,-.55,0)*(1-line_top))
            lashY=lash_y+height
            # Slight paired relief along the central eyelid and tapered corners.
            dd=np.where(np.isin(island,[13,14]),5.,0.)
            smoothEdges=np.interp(ax,[14.,17.,22.,31.,39.,46.,51.,56.,61.],[-7.8,-5.4,-2.,-1.9,-.9,.9,4.4,8.,11.])
            lashZ=smoothEdges-.90+dd-(height+1)*.20
            d[:,1]=np.where(lid,closed*(lashY-y)-squint*np.where(isTop,.73,-.27)*np.where(ax<26,np.sin(np.pi*a0)*4.,delta*arc),d[:,1])
            d[:,2]=np.where(lid,closed*(lashZ-z)-np.abs(squint)*.6,d[:,2])
            d[:,2]-=closed*lid*.21
            # Brow is its own pair of components. Pin to a shallow brow curve.
            bk=np.isin(island,[11,12])
            brow_u=np.clip((ax-10)/53,0,1)
            db=brow+tilt*(brow_u-.64)*1.48+asym*np.sign(x)*(1-brow_u)
            d[:,1]+=bk*db
            d[:,2]+=bk*(db*.04-.35*np.abs(db/6))
            # Mouth corners move together, jaws/lip seam part vertically. Use the
            # UV side for the two lips (they cross very slightly in bind position).
            local=(1-smooth((ax-13.1)/13))*(1-smooth((np.abs(y-1526)-.8)/11))*(1-smooth((z+5)/10))
            corner=np.minimum(1,(ax/13.2)**1.65)
            bow=(corner-.19)*(smile+smirk*np.tanh(x/4.))
            q=np.clip(ax/13.3,0,1)
            gap=(1-q*q)**.80
            # Top lip maps to smaller texture v. Split inner cavity by texture u.
            lower=np.where(island==1,v['uv'][:,0]>.435,v['uv'][:,1]>.5665)
            lip=gap*gape*np.where(lower,-.71,.29)
            skinmask=(island==0)
            cavity=(island==1)
            outside=skinmask*local
            lining=cavity*local
            jaw=(1-smooth((y-1519)/6))*(1-smooth((ax-10)/31))*(1-smooth((z+3)/25))
            d[:,1]+=(outside+lining)*(bow+lip)
            d[:,1]-=.36*gape*jaw*(1-local)*skinmask
            d[:,0]+=(outside+lining)*spread*np.clip(x/13.,-1,1)
            d[:,2]+=(outside+lining)*(.13*gape*lower+.16*smile*corner)
            # Teeth and tongue sit inside the mouth cavity.
            d[:,1]+=np.isin(island,[5,7,10])*(-.50*gape)
            d[:,1]+=(island==6)*(.14*gape)
        else:
            # All eyeball islands retract behind the closed slit.
            d[:,1]+=closed*(crease-y)*.22
            d[:,2]+=closed*(cz+6.1-z)
            moving=np.isin(island,[2,3,4,5,6,7])
            d[:,0]+=moving*gaze
            d[:,1]+=moving*up
            d[:,2]+=moving*(.35*gaze*np.sign(x)+.025*up)
        displacement=weld_deltas(pos,d)
        if shut==1:
            from refine import cage,project
            if face:
                displacement=cage(self,pos,pos+displacement,t)-pos
            else:
                displacement=project(pos,pos+displacement,t,np.ones(len(pos),bool),[],margin=.12)-pos
        return displacement/1000

