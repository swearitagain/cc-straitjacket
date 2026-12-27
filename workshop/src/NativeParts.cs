// Offline import/export of user-authored wardrobe parts. No game process or launcher access.
using System;
using System.Linq;
using System.Numerics;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using SoulsFormats;

public static class NativeParts {
 static readonly JavaScriptSerializer Json=new JavaScriptSerializer { MaxJsonLength=67108864 };
 static readonly UTF8Encoding Utf=new UTF8Encoding(false);
 static string Hash(byte[] bytes) {using(var h=SHA256.Create())return BitConverter.ToString(h.ComputeHash(bytes)).Replace("-","").ToLowerInvariant();}
 static void Require(bool ok,string msg) {if(!ok)throw new InvalidDataException(msg);}
 static string At(string dir,string file) {return Path.Combine(dir,file);}
 static void Put(string dest,string file,byte[] bytes){File.WriteAllBytes(At(dest,file),bytes);}
 static void Describe(string dir,string f,object x){File.WriteAllText(At(dir,f),Json.Serialize(x),Utf);}
 static BinderFile Member(BND4 b,string ext){return b.Files.Single(f=>f.Name.EndsWith(ext,StringComparison.OrdinalIgnoreCase));}
 static byte[] Header(BND4 b) {foreach(var f in b.Files)f.Bytes=new byte[]{0};return b.Write(DCX.Type.None);}
 static void V(BinaryWriter b,Vector3 v){b.Write(v.X);b.Write(v.Y);b.Write(v.Z);}
 static void V(BinaryWriter b,Vector4 v){b.Write(v.X);b.Write(v.Y);b.Write(v.Z);b.Write(v.W);}
 static Vector3 V3(BinaryReader b){return new Vector3(b.ReadSingle(),b.ReadSingle(),b.ReadSingle());}
 static Vector4 V4(BinaryReader b){return new Vector4(b.ReadSingle(),b.ReadSingle(),b.ReadSingle(),b.ReadSingle());}
 static byte[] Geometry(FLVER2.Mesh m) {
  var v0=m.Vertices.First();
  int nt=v0.Tangents.Count,nu=v0.UVs.Count,nc=v0.Colors.Count;
  int stride=64+16*nt+12*nu+16*nc;
  using(var mem=new MemoryStream()){
   using(var b=new BinaryWriter(mem,Utf,true)){
    b.Write(0x314d4343);b.Write(m.Vertices.Count);b.Write(stride);b.Write(nt);b.Write(nu);b.Write(nc);b.Write(m.FaceSets.Count);b.Write(0);
    foreach(var x in m.Vertices){
     Require(x.Colors.Count==nc && x.Tangents.Count==nt && x.UVs.Count==nu,"irregular vertex layout");
     V(b,x.Position);V(b,x.Normal);b.Write(x.NormalW);V(b,x.Bitangent);
     for(int i=0;i<4;i++)b.Write(checked((byte)x.BoneIndices[i]));
     for(int i=0;i<4;i++)b.Write(x.BoneWeights[i]);
     foreach(var t in x.Tangents)V(b,t);
     foreach(var u in x.UVs)V(b,u);
     foreach(var c in x.Colors){b.Write(c.A);b.Write(c.R);b.Write(c.G);b.Write(c.B);}
    }
    Require(mem.Position==32+stride*m.Vertices.Count,"vertex byte count");
    foreach(var f in m.FaceSets){
     b.Write(f.Indices.Count);
     foreach(int i in f.Indices)b.Write(i);
    }
   }
   return mem.ToArray();
  }
 }
 static bool Finite(Vector3 q){return !(Single.IsNaN(q.X+q.Y+q.Z) || Single.IsInfinity(q.X+q.Y+q.Z));}
 static bool Finite(Vector4 q){return !(Single.IsNaN(q.X+q.Y+q.Z+q.W) || Single.IsInfinity(q.X+q.Y+q.Z+q.W));}
 static void ExtendBounds(FLVER2 f,FLVER2.Mesh m){
  var lo=m.Vertices[0].Position;var hi=lo;
  foreach(var v in m.Vertices){lo=Vector3.Min(v.Position,lo);hi=Vector3.Max(v.Position,hi);}
  if(m.BoundingBox!=null){
   m.BoundingBox.Min=Vector3.Min(m.BoundingBox.Min,lo);
   m.BoundingBox.Max=Vector3.Max(m.BoundingBox.Max,hi);
  }
  f.Header.BoundingBoxMin=Vector3.Min(f.Header.BoundingBoxMin,lo);
  f.Header.BoundingBoxMax=Vector3.Max(f.Header.BoundingBoxMax,hi);
 }
 static void ValidateDds(byte[] d){
  int width=BitConverter.ToInt32(d,16),height=BitConverter.ToInt32(d,12),count=BitConverter.ToInt32(d,28);
  int format=BitConverter.ToInt32(d,128);
  Require((format==98||format==99) && width>0&&height>0&&width<=16384&&height<=16384,"expected single BC7 surface");
  Require(BitConverter.ToInt32(d,4)==124&&BitConverter.ToInt32(d,84)==0x30315844&&BitConverter.ToInt32(d,140)==1,"expected one DX10 texture");
  int bytes=148,levels=0;
  while(true){
   levels++;bytes+=16*((width+3)/4)*((height+3)/4);
   if(width==1&&height==1)break;
   width=Math.Max(1,width/2);height=Math.Max(1,height/2);
  }
  Require(levels==count && d.Length==bytes,"DDS mip chain or byte length");
 }
 static void ReadGeometry(FLVER2.Mesh m,string f,int boneCount){
  Require(m.Vertices.Count==0&&m.FaceSets.All(q=>q.Indices.Count==0),"nonempty metadata");
  using(var b=new BinaryReader(File.OpenRead(f))){
   Require(b.ReadInt32()==0x314d4343,"CCM1 expected");
   int n=b.ReadInt32(),step=b.ReadInt32(),nt=b.ReadInt32(),nu=b.ReadInt32(),nc=b.ReadInt32();
   Require(n>0&&n<65535&&nt>=0&&nu>=0&&nc>=0&&nt+nu+nc<32&&step==64+16*nt+12*nu+16*nc,"layout or vertex count");
   Require(b.ReadInt32()==m.FaceSets.Count && b.ReadInt32()==0,"face set count or reserved header");
   m.Vertices.Capacity=n;
   for(int j=0;j<n;j++){
    var x=new FLVER.Vertex(nu,nt,nc);
    x.Position=V3(b);x.Normal=V3(b);x.NormalW=b.ReadInt32();x.Bitangent=V4(b);
    var ids=x.BoneIndices;var w=x.BoneWeights;float mass=0;
    for(int i=0;i<4;i++)ids[i]=b.ReadByte();
    for(int i=0;i<4;i++){
     w[i]=b.ReadSingle();mass+=w[i];
     Require(w[i]>=0 && w[i]<=1 && (w[i]==0 || ids[i]<(m.BoneIndices.Count>0?m.BoneIndices.Count:boneCount)),"weights must use this skeleton");
    }
    Require(Math.Abs(mass-1)<0.0081f,"incorrect skin weight sum");
    x.BoneIndices=ids;x.BoneWeights=w;
    for(int i=0;i<nt;i++)x.Tangents.Add(V4(b));
    for(int i=0;i<nu;i++)x.UVs.Add(V3(b));
    for(int i=0;i<nc;i++)x.Colors.Add(new FLVER.VertexColor(b.ReadSingle(),b.ReadSingle(),b.ReadSingle(),b.ReadSingle()));
    Require(Finite(x.Position)&&Finite(x.Normal)&&Finite(x.Bitangent)&&x.Tangents.All(t=>Finite(t))&&x.UVs.All(u=>Finite(u)),"non-finite vertex");
    m.Vertices.Add(x);
   }
   foreach(var fs in m.FaceSets){
    int count=b.ReadInt32();Require(count>=0&&count<30000000&&count%3==0,"triangle count");fs.Indices.Capacity=count;
    for(int i=0;i<count;i++){int ix=b.ReadInt32();Require(ix>=0&&ix<n,"triangle index");fs.Indices.Add(ix);}
   }
   Require(b.BaseStream.Position==b.BaseStream.Length,"trailing bytes");
  }
 }
 static float[] Pos(Vector3 p){return new float[]{p.X,p.Y,p.Z};}
 static object Nodes(FLVER2 f){return f.Nodes.Select(n=>new {name=n.Name,parent=n.ParentIndex,position=Pos(n.Translation),euler=Pos(n.Rotation),scale=Pos(n.Scale)}).ToArray();}
 static object Links(FLVER2 f){return f.Dummies.Select(d=>new {id=d.ReferenceID,bone=d.ParentBoneIndex,to=d.AttachBoneIndex,p=Pos(d.Position),fw=Pos(d.Forward),up=Pos(d.Upward)}).ToArray();}
 static void MaterialCheck(FLVER2 fl,TPF t){
  var used=new HashSet<string>(fl.Materials.SelectMany(m=>m.Textures).Select(q=>Path.GetFileNameWithoutExtension(q.Path)));
  Require(used.SetEquals(t.Textures.Select(q=>q.Name))&&used.Count==t.Textures.Count,"texture bindings");
 }
 static void Split(string path,string dir){
  Directory.CreateDirectory(dir);
  byte[] bytes=File.ReadAllBytes(path);
  var b=BND4.Read(bytes);Require(b.Files.Count==3,"unexpected BND members");var comp=b.Compression;
  var raw=Member(b,".flver").Bytes;var skin=Member(b,".tpf").Bytes;var an=Member(b,".anibnd").Bytes;
  var a=BND4.Read(an);Require(a.Files.Count==1,"unexpected animation members");
  var hk=Member(a,"skeleton.hkx").Bytes;
  var fl=FLVER2.Read(raw);var tpf=TPF.Read(skin);
  MaterialCheck(fl,tpf);
  ExtractBind(fl,At(dir,"rest.bin"));
  Describe(dir,"nodes.json",Nodes(fl));Describe(dir,"attachments.json",Links(fl));
  var meshes=new List<object>();int j=0;
  foreach(var m in fl.Meshes){
   var mat=fl.Materials[m.MaterialIndex];var blob=Geometry(m);string tag=String.Format("g{0:D2}.ccmesh",j++);
   var joints=new SortedSet<int>();
   foreach(var v in m.Vertices)for(int i=0;i<4;i++)if(v.BoneWeights[i]>0)joints.Add(m.BoneIndices.Count==0?v.BoneIndices[i]:m.BoneIndices[v.BoneIndices[i]]);
   meshes.Add(new {file=tag,material=mat.Name,shader=mat.MTD,vertices=m.Vertices.Count,triangles=m.FaceSets.First().Indices.Count/3,
      textures=mat.Textures.Select(q=>Path.GetFileNameWithoutExtension(q.Path)).Distinct().ToArray(),
      bones=joints.Select(i=>fl.Nodes[i].Name).ToArray(),palette=m.BoneIndices.ToArray(),sha256=Hash(blob)});
   Put(dir,tag,blob);
   m.Vertices.Clear();foreach(var s in m.FaceSets)s.Indices.Clear();
  }
  var textures=new List<object>();int k=0;
  foreach(var t in tpf.Textures){
   string tag=String.Format("t{0:D2}.dds",k++);
   textures.Add(new {file=tag,name=t.Name,format=t.Format,dxgi=BitConverter.ToInt32(t.Bytes,128),w=BitConverter.ToInt32(t.Bytes,16),h=BitConverter.ToInt32(t.Bytes,12),mips=t.Mipmaps,sha256=Hash(t.Bytes)});
   Put(dir,tag,t.Bytes);t.Bytes=t.Bytes.Take(148).ToArray();
  }
  var details=new {codec=comp.ToString(),animationCodec=a.Compression.ToString(),file=Path.GetFileName(path),members=b.Files.Select(f=>f.Name).ToArray(),
   original=Hash(bytes),flver=Hash(raw),tpf=Hash(skin),animation=Hash(an),hkx=Hash(hk),meshes=meshes,textures=textures};
  Put(dir,"bind.hkx",hk);Put(dir,"container.bnd",Header(b));Put(dir,"animation.bnd",Header(a));Put(dir,"mesh.layout",fl.Write());Put(dir,"textures.layout",tpf.Write());
  Describe(dir,"part.json",details);
 }
 // A scaffold holds only the material bindings, topology and mesh format, never rest transforms.
 static void ExtractBind(FLVER2 fl,string dest){
  using(var fw=new BinaryWriter(File.Create(dest)))foreach(var n in fl.Nodes){V(fw,n.Translation);V(fw,n.Rotation);V(fw,n.Scale);}
 }
 static void Scaffold(string input,string dest){
  var f=FLVER2.Read(File.ReadAllBytes(input));
  Require(f.Meshes.All(m=>m.Vertices.Count==0 && m.FaceSets.All(s=>s.Indices.Count==0)),"export a split layout first");
  foreach(var n in f.Nodes){n.Translation=Vector3.Zero;n.Rotation=Vector3.Zero;n.Scale=Vector3.One;}
  File.WriteAllBytes(dest,f.Write());
 }
 public class Recipe{
  public string rest,profileFrom,profileTo,attachmentHash,handOwner;
  public string[] materials,textureNames;
  public bool ownsHands,extendBounds;
  public string container,animation,hkx,layout,textures,codec,animationCodec;
  public string[] geometry,dds,bones;
  public int[] parents;
  public int renameFrom,renameTo;
  public string verifyFlver,verifyTpf,verifyAnimation,verifyDCX;
 }
 static DCX.Type Codec(string value){return (DCX.Type)Enum.Parse(typeof(DCX.Type),value);}
 static string Rename(string s,Recipe r) {
  if(!String.IsNullOrEmpty(r.profileFrom)&&!String.IsNullOrEmpty(r.profileTo))s=s.Replace("\\"+r.profileFrom+"\\","\\"+r.profileTo+"\\");
  return r.renameFrom>0 && r.renameTo>0 && r.renameFrom!=r.renameTo?s.Replace("_M_"+r.renameFrom,"_M_"+r.renameTo).Replace("_m_"+r.renameFrom,"_m_"+r.renameTo):s;}
 // Keep each 256 KiB seek unit independent. Passing default options per block avoids
 // the dependency on the legacy bridge's encoder options layout. The header is DCX KRAK level 6.
 [DllImport("oo2core_9_win64.dll",CallingConvention=CallingConvention.Cdecl)]
 static extern long OodleLZ_GetCompressedBufferSizeNeeded(int codec,long size);
 [DllImport("oo2core_9_win64.dll",CallingConvention=CallingConvention.Cdecl)]
 static extern long OodleLZ_Compress(int codec,byte[] src,long bytes,[Out] byte[] result,int level,IntPtr opts,IntPtr dict,IntPtr lrm,IntPtr scratch,long scratchLen);
 static void BigEndian(byte[] output,int offset,int value){
  for(int j=0;j<4;j++)output[offset+j]=(byte)(value>>(24-j*8));
 }
 static byte[] Encode(byte[] raw){
  const int step=0x40000,kraken=8;
  const string head="44435800000110000000001800000024000000440000004c444353000000000000000000444350004b52414b0000002006000000000000000000000000000000000101004443410000000008";
  var hdr=Enumerable.Range(0,head.Length/2).Select(i=>Convert.ToByte(head.Substring(i*2,2),16)).ToArray();
  var src=new byte[step];var size=OodleLZ_GetCompressedBufferSizeNeeded(kraken,step);
  Require(size>=step&&size<step*2,"bad compress bound");
  var dest=new byte[size];
  using(var stream=new MemoryStream()){
   stream.Write(hdr,0,hdr.Length);
   for(int i=0;i<raw.Length;i+=step){
    int length=Math.Min(step,raw.Length-i);
    Buffer.BlockCopy(raw,i,src,0,length);
    long n=OodleLZ_Compress(kraken,src,length,dest,6,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,0);
    Require(n>0&&n<=dest.Length,"compression error");
    stream.Write(dest,0,(int)n);
   }
   int packed=checked((int)stream.Length)-hdr.Length;
   while(stream.Length%16!=0)stream.WriteByte(0);
   var data=stream.ToArray();
   BigEndian(data,28,raw.Length);BigEndian(data,32,packed);return data;
  }
 }
 static void Match(string s, string target,string value){if(!String.IsNullOrEmpty(target))Require(target==value,s+" mismatch "+target+" vs "+value);}
 static void Build(string path,string dest){
  var r=Json.Deserialize<Recipe>(File.ReadAllText(path,Utf));var b=BND4.Read(File.ReadAllBytes(r.container));
  var a=BND4.Read(File.ReadAllBytes(r.animation));var fl=FLVER2.Read(File.ReadAllBytes(r.layout));var tp=TPF.Read(File.ReadAllBytes(r.textures));
  Require(r.geometry.Length==fl.Meshes.Count&&r.dds.Length==tp.Textures.Count,"mesh or texture set size");
  Require(r.bones.Length==fl.Nodes.Count&&r.parents.Length==fl.Nodes.Count,"rig length mismatch");
  for(int j=0;j<fl.Nodes.Count;j++)Require(fl.Nodes[j].Name==r.bones[j] && fl.Nodes[j].ParentIndex==r.parents[j],"rig order "+j);
  if(!String.IsNullOrEmpty(r.rest)){
   using(var fp=new BinaryReader(File.OpenRead(r.rest))){
    foreach(var n in fl.Nodes){
     Require(n.Translation==Vector3.Zero && n.Rotation==Vector3.Zero && n.Scale==Vector3.One,"scaffold already has a bind pose");
     n.Translation=V3(fp);n.Rotation=V3(fp);n.Scale=V3(fp);
    }
    Require(fp.BaseStream.Position==fp.BaseStream.Length,"trailing pose data");
   }
   Require(r.materials.SequenceEqual(fl.Meshes.Select(m=>fl.Materials[m.MaterialIndex].Name)),"material order");
   Require(r.textureNames.SequenceEqual(tp.Textures.Select(t=>t.Name)),"texture order");
   Match("Attachments",r.attachmentHash,Hash(Utf.GetBytes(Json.Serialize(Links(fl)))));
  }
  var hands=new HashSet<string>();
  foreach(var m in fl.Meshes)Require(m.BoneIndices.All(i=>i>=0&&i<fl.Nodes.Count),"invalid mesh palette");
  for(int j=0;j<r.geometry.Length;j++){
   var m=fl.Meshes[j];ReadGeometry(m,r.geometry[j],fl.Nodes.Count);
   if(r.extendBounds)ExtendBounds(fl,m);
   foreach(var v in m.Vertices)for(int i=0;i<4;i++)if(v.BoneWeights[i]>0){
    var key=fl.Nodes[m.BoneIndices.Count==0?v.BoneIndices[i]:m.BoneIndices[v.BoneIndices[i]]].Name;
    if(key=="L_Hand"||key=="R_Hand")hands.Add(key);
   }
  }
  if(!String.IsNullOrEmpty(r.handOwner))Require(hands.Count==(r.ownsHands?2:0),"wrong hand assignment. Owner must be "+r.handOwner);
  for(int j=0;j<r.dds.Length;j++){
   var t=tp.Textures[j];var x=File.ReadAllBytes(r.dds[j]);
   Require(x.Length>148 && BitConverter.ToInt32(x,0)==0x20534444 && BitConverter.ToInt32(x,128)==BitConverter.ToInt32(t.Bytes,128),"DDS header/DXGI");
   ValidateDds(x);
   t.Mipmaps=checked((byte)BitConverter.ToInt32(x,28));t.Bytes=x;
  }
  MaterialCheck(fl,tp);
  foreach(var x in b.Files)x.Name=Rename(x.Name,r);
  foreach(var x in a.Files)x.Name=Rename(x.Name,r);
  Member(a,"skeleton.hkx").Bytes=File.ReadAllBytes(r.hkx);
  byte[] an=a.Write(Codec(r.animationCodec)),ff=fl.Write(),tt=tp.Write();
  string fh=Hash(ff),th=Hash(tt),ah=Hash(an);
  Match("FLVER",r.verifyFlver,fh);Match("TPF",r.verifyTpf,th);Match("ANIBND",r.verifyAnimation,ah);
  Member(b,".flver").Bytes=ff;Member(b,".tpf").Bytes=tt;Member(b,".anibnd").Bytes=an;
  byte[] plain=b.Write(DCX.Type.None);string uncompressed=Hash(plain);
  Require(Codec(r.codec)==DCX.Type.DCX_KRAK,"unexpected DCX format");
  byte[] result=Encode(plain);
  Require(Hash(DCX.Decompress(result))==uncompressed,"KRAK stream did not round-trip");
  var check=BND4.Read(result);
  Require(check.Files.Count==b.Files.Count&&check.Files.Zip(b.Files,(x,y)=>x.Name==y.Name && Hash(x.Bytes)==Hash(y.Bytes)).All(x=>x),"readback of generated BND");
  File.WriteAllBytes(dest,result);
  Console.WriteLine(Json.Serialize(new {sha256=Hash(result),bytes=result.Length,binder=uncompressed,channels=fl.Meshes.Count,maps=tp.Textures.Count,hands=hands.OrderBy(x=>x).ToArray(),attachments=fl.Dummies.Count,flver=fh,tpf=th,animation=ah,hkx=Hash(Member(a,"skeleton.hkx").Bytes)}));
 }
 public static int Main(string[] a) {
  try{
   System.Diagnostics.Process.GetCurrentProcess().PriorityClass=System.Diagnostics.ProcessPriorityClass.BelowNormal;
   if(a.Length==3&&a[0]=="split")Split(a[1],a[2]);
   else if(a.Length==3&&a[0]=="build")Build(a[1],a[2]);
   else if(a.Length==3&&a[0]=="scaffold")Scaffold(a[1],a[2]);
   else if(a.Length==3&&a[0]=="digest"){
    Console.WriteLine(Hash(DCX.Decompress(File.ReadAllBytes(a[1]))));
   }
   else if(a.Length==3&&a[0]=="plain"){
    var bin=DCX.Decompress(File.ReadAllBytes(a[1]));File.WriteAllBytes(a[2],bin);
    Console.WriteLine(Hash(bin)+" "+bin.Length+" "+Hash(BND4.Read(bin).Write(DCX.Type.None)));
   }
   else if(a.Length==3&&a[0]=="rest")ExtractBind(FLVER2.Read(File.ReadAllBytes(a[1])),a[2]);
   else throw new ArgumentException("split PART DIR | scaffold LAYOUT DEST | build RECIPE PART");
   return 0;
  }catch(Exception e){Console.Error.WriteLine(e.ToString());return 2;}
 }
}
