using System;
using System.Text;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using SoulsFormats;
public static class Cut{
 public class Section{public string mesh,near,far;public int index;}
 public class Job{public string dst,near,far,outMesh,outNear,outFar;public Section[] selected;}
 static JavaScriptSerializer json=new JavaScriptSerializer(){MaxJsonLength=2000000};
 static string[] Names(FLVER2.Material m){return m.Textures.Select(t=>Path.GetFileNameWithoutExtension(t.Path)).Distinct().ToArray();}
 static FLVER2 Read(string f){return FLVER2.Read(File.ReadAllBytes(f));}
 static TPF Map(string f){return TPF.Read(File.ReadAllBytes(f));}
 static void Check(bool b,string why){if(!b)throw new InvalidDataException(why);}
 static void Stitch(Job j){
  var dst=Read(j.dst);
  var near=Map(j.near);var far=Map(j.far);
  var info=new List<object>();
  dst.Meshes.Clear();dst.Materials.Clear();dst.GXLists.Clear();dst.BufferLayouts.Clear();
  near.Textures.Clear();far.Textures.Clear();
  var positions=new Dictionary<string,int>();
  var profiles=new Dictionary<string,Tuple<FLVER2,TPF,TPF>>();
  foreach(var x in j.selected){
   if(!positions.ContainsKey(x.mesh)){
    var source=Read(x.mesh);
    Check(dst.Nodes.Select(n=>n.Name).SequenceEqual(source.Nodes.Select(n=>n.Name)),"rig mismatch");
    profiles.Add(x.mesh,Tuple.Create(source,Map(x.near),Map(x.far)));
    positions.Add(x.mesh,dst.BufferLayouts.Count);dst.BufferLayouts.AddRange(source.BufferLayouts);
   }
   var record=profiles[x.mesh];var src=record.Item1;
   var m=src.Meshes[x.index];var mat=src.Materials[m.MaterialIndex];
   Check(m.Vertices.Count==0&&m.FaceSets.All(t=>t.Indices.Count==0),"expected scaffold");
   foreach(var vb in m.VertexBuffers)vb.LayoutIndex+=positions[x.mesh];
   int existing=dst.Materials.IndexOf(mat);
   if(existing<0){
    if(mat.GXIndex>=0){var gx=src.GXLists[mat.GXIndex]; mat.GXIndex=dst.GXLists.Count;dst.GXLists.Add(gx);}
    existing=dst.Materials.Count;mat.Index=existing;dst.Materials.Add(mat);
   }
   m.MaterialIndex=existing;dst.Meshes.Add(m);
   var refs=Names(mat);
   info.Add(new{name=mat.Name,refs=refs});
   foreach(string name in refs){
    if(near.Textures.Any(t=>t.Name==name))continue;
    near.Textures.Add(record.Item2.Textures.Single(t=>t.Name==name));
    far.Textures.Add(record.Item3.Textures.Single(t=>t.Name==name));
   }
  }
  File.WriteAllBytes(j.outMesh,dst.Write()); File.WriteAllBytes(j.outNear,near.Write());File.WriteAllBytes(j.outFar,far.Write());
  Check(Read(j.outMesh).Meshes.Count==j.selected.Length,"slot lost mesh");
  Console.WriteLine(json.Serialize(new{bindings=info,names=near.Textures.Select(t=>t.Name).ToArray()}));
 }
 public class Remaps{public string input,output;public string[] tin,tout;public Dictionary<string,string> keys;}
 static void Rename(Remaps j){
  var f=Read(j.input);
  foreach(var m in f.Materials){
   foreach(var t in m.Textures){
    string key=Path.GetFileNameWithoutExtension(t.Path);
    if(j.keys.ContainsKey(key)){
     int offset=t.Path.LastIndexOf(key,StringComparison.Ordinal);
     Check(offset>=0,"unbound slot texture");
     t.Path=t.Path.Substring(0,offset)+j.keys[key]+t.Path.Substring(offset+key.Length);
    }
   }
  }
  var used=new HashSet<string>(f.Materials.SelectMany(Names));
  for(int i=0;i<j.tin.Length;i++){
   var t=Map(j.tin[i]);foreach(var q in t.Textures)if(j.keys.ContainsKey(q.Name))q.Name=j.keys[q.Name];
   Check(used.SetEquals(t.Textures.Select(q=>q.Name))&&t.Textures.Count==used.Count,"invalid texture remap");
   File.WriteAllBytes(j.tout[i],t.Write());
  }
  File.WriteAllBytes(j.output,f.Write());
  Check(Read(j.output).Meshes.Count==f.Meshes.Count,"invalid mesh output");
 }
 static void Guide(FLVER2 f,int n){
  var v=f.Nodes[n];var set=f.Skeletons;
  var all=set==null?null:set.AllSkeletons;
  Console.WriteLine(json.Serialize(new{name=v.Name,parent=v.ParentIndex,child=v.FirstChildIndex,next=v.NextSiblingIndex,prev=v.PreviousSiblingIndex,
    all=all==null?0:all.Count,bas=set==null?0:set.BaseSkeleton.Count,pairs=all==null?null:all.Where(x=>x.NodeIndex==n).Select(x=>new{parent=x.ParentIndex,ix=all.IndexOf(x),node=x.NodeIndex}).ToArray()}));
 }
 static void Anchors(string path,string output){
  var f=Read(path);
  var nodes=f.Nodes;int count=nodes.Count;
  int parent=nodes.FindIndex(n=>n.Name=="Spine2");Check(parent==15,"missing torso");
  foreach(var name in new[]{"PB_bone12","PB_bone17"}){
   int idx=nodes.FindIndex(t=>t.Name==name);
   Check(idx>=0&&nodes[nodes[idx].ParentIndex].Name=="Head","unexpected lock root");
   nodes[idx].ParentIndex=(short)parent;
  }
  int[] parents=nodes.Select(t=>(int)t.ParentIndex).ToArray();
  var skeleton=f.Skeletons;
  foreach(var bones in new[]{skeleton.AllSkeletons,skeleton.BaseSkeleton}){
   Check(bones.Count==count&&Enumerable.Range(0,count).All(i=>bones[i].NodeIndex==i),"palette order changed");
   for(int i=0;i<count;i++){
    var sib=Enumerable.Range(0,count).Where(k=>parents[k]==parents[i]).ToList();
    var child=Array.IndexOf(parents,i); int off=sib.IndexOf(i);
    short next=(short)(off+1<sib.Count?sib[off+1]:-1),prev=(short)(off>0?sib[off-1]:-1);
    nodes[i].FirstChildIndex=(short)child;nodes[i].NextSiblingIndex=next;nodes[i].PreviousSiblingIndex=prev;
    bones[i].ParentIndex=(short)parents[i];bones[i].FirstChildIndex=(short)child;
    bones[i].NextSiblingIndex=next;bones[i].PreviousSiblingIndex=prev;
   }
  }
  File.WriteAllBytes(output,f.Write());
  var refl=Read(output);Check(refl.Nodes.Select(z=>(int)z.ParentIndex).SequenceEqual(parents),"bad parent map");
 }
 public static int Main(string[] args){
  try{
   if(args[0]=="cut"){Stitch(json.Deserialize<Job>(File.ReadAllText(args[1],Encoding.UTF8)));return 0;}
   if(args[0]=="rename"){Rename(json.Deserialize<Remaps>(File.ReadAllText(args[1],Encoding.UTF8)));return 0;}
   if(args[0]=="vertex"){var f=Read(args[1]);Console.WriteLine(json.Serialize(f.BufferLayouts.Select(n=>n.Select(m=>new{semantic=m.Semantic.ToString(),t=m.Type.ToString()}).ToArray()).ToArray()));return 0;}
   if(args[0]=="inspect"){
    var ss=Read(args[1]);foreach(int num in args.Skip(2).Select(int.Parse))Guide(ss,num);return 0;
   }
   if(args[0]=="anchors"){for(int i=1;i<args.Length;i+=2) Anchors(args[i],args[i+1]);return 0;}
   foreach(var f in args){
    var source=Read(f);
    var info=source.Meshes.Select(m=>new{name=source.Materials[m.MaterialIndex].Name,
     refs=Names(source.Materials[m.MaterialIndex]),palette=m.BoneIndices.Count,
     sizes=m.VertexBuffers.Select(v=>v.LayoutIndex).ToArray(),material=m.MaterialIndex,gx=source.Materials[m.MaterialIndex].GXIndex,index=source.Materials[m.MaterialIndex].Index}).ToArray();
    Console.WriteLine(json.Serialize(info));
   }return 0;
  }catch(Exception e){Console.Error.WriteLine(e);return 2;}
 }
}
