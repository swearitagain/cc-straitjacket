using System;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using SoulsFormats;
class MountAudit {
    static string Bone(FLVER2 f,int k){return k>=0 && k<f.Nodes.Count ? f.Nodes[k].Name:"-";}
    static float[] vec(Vector3 v){return new float[]{v.X,v.Y,v.Z};}
    static void Main(string[] args){
        var list=new List<object>();
        foreach (string p in args.Skip(1)){
            var f=FLVER2.Read(p);
            var d=f.Dummies.Select((a,k)=>new {index=k,id=a.ReferenceID,parent=Bone(f,a.ParentBoneIndex),parentID=a.ParentBoneIndex,attach=Bone(f,a.AttachBoneIndex),attachID=a.AttachBoneIndex,pos=vec(a.Position),fw=vec(a.Forward),up=vec(a.Upward),useUp=a.UseUpwardVector,flag=a.Flag1}).ToList();
            list.Add(new{file=p,node=f.Nodes.Count,dummies=d});
        }
        File.WriteAllText(args[0],new JavaScriptSerializer().Serialize(list));
    }
}
