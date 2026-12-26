"""Read back the shipped GLB and render rasterized vertex interpolation at bind pose."""
from collections import OrderedDict
import json, struct, zipfile
import numpy as np
from PIL import Image,ImageFont,ImageDraw
from build import ROOT, BASE, SHAPES, EVENTS, NAME, digest, Head
from mesh_io import meshes
from preview import draw

DIST=ROOT/'dist'
LABELS=['眨眼','淡然','浅笑','凝神','短促发力','低声施令','忍痛','倒地','放松警惕','闪避','喝药','狐疑','讥诮','温和回应','濒危','侧目']
def read_glb(raw):
    magic,version,length,jlen,kind=struct.unpack_from('<4sIII4s',raw)
    assert (magic,version,length,kind)==(b'glTF',2,len(raw),b'JSON')
    doc=json.loads(raw[20:20+jlen])
    blen,tag=struct.unpack_from('<I4s',raw,20+jlen)
    buf=raw[28+jlen:]
    assert tag==b'BIN\0' and len(buf)==blen
    def field(index):
        a=doc['accessors'][index]
        b=doc['bufferViews'][a['bufferView']]
        dim={'VEC3':3,'VEC2':2,'SCALAR':1}[a['type']]
        arr=np.frombuffer(buf,offset=b['byteOffset'],dtype={5123:'<u2',5126:'<f4'}[a['componentType']], count=dim*a['count'])
        assert np.all(np.isfinite(arr)) and arr.nbytes==b['byteLength']
        return arr.reshape(-1,dim)
    return doc,field

def get_targets():
    H=Head(BASE)
    with zipfile.ZipFile(DIST/(NAME+'.zip')) as z, zipfile.ZipFile(BASE/(NAME+'.zip')) as ground:
        assert all(z.read(f)==ground.read(f) for f in ground.namelist())
        assert z.read('face.glb')==(DIST/'face.glb').read_bytes()
        assert z.read('skin.json')==(DIST/'skin.json').read_bytes()
        assert json.loads(z.read('skin.json'))['face']==EVENTS
        assert set(z.namelist())==set(ground.namelist())|{'skin.json','face.glb'}
        assert z.testzip() is None
        doc,field=read_glb(z.read('face.glb'))
    assert digest(BASE/(NAME+'.json'))==digest(DIST/(NAME+'.json'))
    delta={}
    for mesh in doc['meshes']:
        n=mesh['name']
        v,t=H.original[n]
        prim=mesh['primitives'][0]
        for semantic,key in [('POSITION','p'),('NORMAL','n'),('TEXCOORD_0','uv')]:
            src=v[key][:,:2] if key=='uv' else v[key]
            assert np.array_equal(src,field(prim['attributes'][semantic]))
        assert np.array_equal(t,field(prim['indices']).reshape(-1,3))
        names=mesh['extras']['targetNames']
        assert names==list(SHAPES)
        delta[n]={}
        for name,tr in zip(names,prim['targets'],strict=True):
            d,dn=field(tr['POSITION']),field(tr['NORMAL'])
            assert d.shape==dn.shape==v['p'].shape
            assert np.max(np.abs(np.linalg.norm(v['n']+dn,axis=1)-1))<1.e-4
            assert np.max(np.linalg.norm(d,axis=1))<.020
            delta[n][name]=(d,dn)
    assert set(delta)==set(H.original)
    return H,delta

def blend(h,d,key,weight=1):
    out=[]
    for n,v,t in meshes(BASE,'hd'):
        if n in d:
            p,normal=d[n][key]
            v=v.copy()
            v['p']+=weight*p
            v['n']+=weight*normal
        out.append((n,v,t))
    return out

def clearance(h,points,side):
    v=h.original['CCS3_Face'][0]
    def ids(indices):
        if side==1:return indices
        # Mirror edge vertices while ignoring split UV seam duplicates.
        from scipy.spatial import cKDTree
        sel=np.where(h.islands['CCS3_Face']==0)[0]
        tree=cKDTree(v['p'][sel])
        dist,idx=tree.query(v['p'][indices]*[-1,1,1])
        assert np.max(dist)<.0001
        return sel[idx]
    xx=np.linspace(22.1,55.2,141)
    up,bottom=ids(h.top),ids(h.bottom)
    gap=np.interp(xx,points[up,0]*side,points[up,1])-np.interp(xx,points[bottom,0]*side,points[bottom,1])
    return {'center_mm':round(float(gap[70]),3),'max_gap_mm':round(float(gap.max()),3),
            'max_abs_mm':round(float(np.abs(gap).max()),3)}

def check(h,delta):
    results=OrderedDict()
    v=h.original['CCS3_Face'][0]
    for key in SHAPES:
        points=(v['p'].astype(float)+delta['CCS3_Face'][key][0])*1000
        lhs,rhs=clearance(h,points,1),clearance(h,points,-1)
        if key in ('Blink','Fall'):assert max(lhs['max_abs_mm'],rhs['max_abs_mm'])<.55
        if key in ('Strike','Concentrate'): assert 0.0 <= SHAPES[key].get('gape',0) < 1.5
        mouth=round(float(points[1835,1]-points[1846,1]),3)
        if key=='Call':assert 3.5<mouth<4.5
        if key=='Pain': assert mouth<2.0
        if key=='Strain': assert mouth>3.0
        results[key]=dict(positiveX=lhs,negativeX=rhs,mouth_opening_mm=mouth)
    report={'note':'Distances in bind space. Signed gap below zero means a small projected overlap, not a hole.',
            'events':EVENTS,'keys':results,'sha256':digest(DIST/(NAME+'.zip'))}
    (DIST/'geometry-check.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    print('Verified all input members, HD topology, normals, GLB data,',len(results),'targets')
    print('Blink',results['Blink'],'  Call mouth',results['Call']['mouth_opening_mm'])

def font(n,bold=False):
    return ImageFont.truetype('C:/Windows/Fonts/msyh'+('bd' if bold else '')+'.ttc',n)

def page(keys,labels,cols,title,note,yaw=False):
    unit=286
    stride=unit+10
    h,w=95+((len(keys)+cols-1)//cols)*(unit+42)+24,cols*stride+32
    canvas=Image.new('RGB',(w,h),'#121a24')
    painter=ImageDraw.Draw(canvas)
    painter.text((22,14),title,fill='#eef5f8',font=font(25,True))
    painter.text((22,57),note,fill='#afc1cc',font=font(15))
    for i,((key,v),label) in enumerate(zip(keys,labels,strict=True)):
        models=blend(H,d,key,v)
        tile=draw(models,BASE,unit*2,yaw=25 if yaw and i>=cols else 0)
        tx,ty=(i%cols)*stride+20,95+(i//cols)*(unit+42)
        canvas.paste(tile.resize((unit,unit),Image.Resampling.LANCZOS),(tx,ty))
        painter.text((tx+4,ty+unit+5),label,font=font(17,True),fill='#b5e5da')
        text=key if not yaw else str(round(v*100))+'%'
        painter.text((tx+unit-5,ty+unit+7),text,anchor='ra',font=font(15),fill='#a6bac8')
    return canvas

if __name__=='__main__':
    H,d=get_targets()
    check(H,d)
    page([(k,1) for k in SHAPES],LABELS,4,'C.C. 白色拘束服   /   16 组面部形变',
         '离线网格预览　·　从成品 face.glb 读回　·　正面近景，不含游戏着色、光晕与动态发丝').save(DIST/'expressions.png')
    keys=[('Blink',v) for v in (0,.25,.5,.75,1)]*2
    page(keys,['正面']*5+['转头 25°']*5,5,'C.C. 白色拘束服   /   眨眼闭合',
         '离线线性插值　·　相同镜头与纹理　·　实际眨眼节奏由游戏控制',True).save(DIST/'blink.png')

