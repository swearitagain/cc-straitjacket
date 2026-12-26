// Build on Windows with .NET Framework 4.8 and the user's existing SoulsFormats runtime.
// The only member whose content may change is TPF. No mesh rebuild or DDS recode.
using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using System.Text;
using System.Security.Cryptography;
using System.Web.Script.Serialization;
using SoulsFormats;

class MipTail {
    static void Require(bool ok, string why) {
        if (!ok) throw new InvalidDataException(why);
    }
    static string Hash(byte[] b) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(b)).Replace("-", "").ToLowerInvariant();
    }
    static int Read(byte[] a, int k) {return BitConverter.ToInt32(a,k);}
    static void Write(byte[] a, int k, int v) {Buffer.BlockCopy(BitConverter.GetBytes(v),0,a,k,4);}
    static int Size(int w,int h){return checked(((w+3)/4)*((h+3)/4)*16);}
    // This project's DDS files are BC7, 2D, 1 layer and include all levels down to 1x1.
    static byte[] Tail(TPF.Texture tex, int limit, out int dropped) {
        byte[] s=tex.Bytes;
        string label="Unsupported or corrupt BC7 DDS: "+tex.Name;
        Require(s.Length>=164 && Read(s,0)==0x20534444 && Read(s,4)==124 &&
            Read(s,76)==32 && Read(s,84)==0x30315844 && Read(s,132)==3 &&
            Read(s,136)==0 && Read(s,140)==1 && (Read(s,128)==98||Read(s,128)==99),label);
        int w=Read(s,16), h=Read(s,12), levels=Read(s,28);
        Require(w>0 && h>0 && w<=16384 && h<=16384 && levels==tex.Mipmaps &&
            (w&(w-1))==0 && (h&(h-1))==0 && levels>0 && levels<=15 &&
            Read(s,20)==Size(w,h) && (Read(s,8)&0x80000)!=0,label);
        int exact=148, remaining=0;
        for(int x=w,y=h;;x=Math.Max(1,x/2),y=Math.Max(1,y/2)){
            exact+=Size(x,y);remaining++;
            if(x==1&&y==1)break;
        }
        Require(exact==s.Length && remaining==levels,label);
        dropped=0;
        int removed=0;
        while(Math.Max(w,h)>limit) {
            removed+=Size(w,h);
            w=Math.Max(1,w/2);h=Math.Max(1,h/2);dropped++;
        }
        if(dropped==0)return s;
        byte[] r=new byte[s.Length-removed];
        Buffer.BlockCopy(s,0,r,0,148);
        Buffer.BlockCopy(s,148+removed,r,148,r.Length-148);
        Write(r,12,h);Write(r,16,w);Write(r,20,Size(w,h));Write(r,28,levels-dropped);
        return r;
    }
    static bool Fine(string name){
        return name.StartsWith("CCS3_Face_",StringComparison.OrdinalIgnoreCase) ||
               name.StartsWith("CCS3_Hair_",StringComparison.OrdinalIgnoreCase);
    }
    static BND4 Parse(string file) {
        byte[] raw=File.ReadAllBytes(file);
        // SoulsFormats version in the local toolchain uses 6 to denote KRAK. Accept level 3 as well.
        if(raw.Length>76 && Encoding.ASCII.GetString(raw,40,4)=="KRAK" && raw[48]==3)raw[48]=6;
        return BND4.Read(raw);
    }
    static BinderFile One(BND4 b,string extension) {
        return b.Files.Single(x=>x.Name.EndsWith(extension,StringComparison.OrdinalIgnoreCase));
    }
    static void Convert(string source,string low,int normal,int fine) {
        var b=Parse(source);
        var member=One(b,".tpf");
        var atlas=TPF.Read(member.Bytes);
        foreach(var x in atlas.Textures) {
            int dropped;
            x.Bytes=Tail(x,Fine(x.Name)?fine:normal,out dropped);
            x.Mipmaps=(byte)Read(x.Bytes,28);
        }
        member.Bytes=atlas.Write();
        // Imported custom items use identical internal names in both meshes. Only the external DCX gets _l.
        b.Write(low);
    }
    static object Verify(string source,string low,int normal,int fine) {
        var a=Parse(source);var b=Parse(low);
        Require(a.Format==b.Format && a.Version==b.Version && a.Compression==b.Compression &&
            a.BigEndian==b.BigEndian && a.Unicode==b.Unicode && a.Files.Count==b.Files.Count,"BND4 format changed");
        var body=One(a,".tpf");
        foreach (var pair in a.Files.Zip(b.Files, (x,y)=>new {x,y})) {
            var x=pair.x;var y=pair.y;
            Require(x.ID==y.ID && x.Name==y.Name && x.Flags==y.Flags && x.CompressionType==y.CompressionType,
                "Binder member metadata changed: "+x.Name);
            if(x!=body) Require(x.Bytes.SequenceEqual(y.Bytes),"Non-TPF member changed: "+x.Name);
        }
        var hi=TPF.Read(body.Bytes);var lo=TPF.Read(One(b,".tpf").Bytes);
        Require(hi.Textures.Count==lo.Textures.Count && hi.Platform==lo.Platform,"TPF header mismatch");
        var entries=new List<object>();
        var table=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        for(int i=0;i<hi.Textures.Count;i++){
            var x=hi.Textures[i];var y=lo.Textures[i];
            Require(x.Name==y.Name && table.Add(y.Name) && x.Format==y.Format &&
                x.Type==y.Type && x.Flags1==y.Flags1 && x.Platform==y.Platform,"TPF texture mismatch: "+x.Name);
            int cut, unused;
            var wanted=Tail(x,Fine(x.Name)?fine:normal,out cut);
            Require(wanted.SequenceEqual(y.Bytes),"Mip bytes changed: "+x.Name);
            Tail(y,16384,out unused);
            entries.Add(new {name=x.Name,dxgi=Read(x.Bytes,128),format=x.Format,high=Read(x.Bytes,16),
                low=Read(y.Bytes,16),high_mips=x.Mipmaps,low_mips=y.Mipmaps,removed=cut,
                high_bytes=x.Bytes.Length,low_bytes=y.Bytes.Length,low_sha256=Hash(y.Bytes)});
        }
        var flver=One(b,".flver").Bytes;
        var anibnd=One(b,".anibnd").Bytes;
        var hkx=BND4.Read(anibnd).Files.Single(f=>f.Name.EndsWith("skeleton.hkx",StringComparison.OrdinalIgnoreCase));
        // Some expression pipelines write FLVER variants this library cannot decode. Equality above
        // is authoritative even in that case. Report the limitation explicitly.
        FLVER2 mesh=null;
        string decoder=null;
        try {mesh=FLVER2.Read(flver);}
        catch(Exception ex) {decoder=ex.GetType().Name+": "+ex.Message;}
        object geometry=null;
        if(mesh!=null) {
            int refs=0;
            foreach(var mat in mesh.Materials)foreach(var tx in mat.Textures){
                if(String.IsNullOrEmpty(tx.Path))continue;
                Require(table.Contains(Path.GetFileNameWithoutExtension(tx.Path)),"Missing texture "+tx.Path);
                refs++;
            }
            geometry=new {meshes=mesh.Meshes.Count,vertices=mesh.Meshes.Sum(m=>m.Vertices.Count),
                bones=mesh.Nodes.Count, mounts=mesh.Dummies.Count, materials=mesh.Materials.Count, references=refs};
        }
        return new {compression=b.Compression.ToString(),unchanged_except_tpf=true,flver_sha256=Hash(flver),
            anibnd_sha256=Hash(anibnd),skeleton_sha256=Hash(hkx.Bytes),geometry=geometry,
            geometry_decoder_error=decoder, textures=entries};
    }
    public static int Main(string[] args){
        try{
            if(args.Length!=6 || (args[0]!="build" && args[0]!="check"))throw new ArgumentException("build|check main low audit normal_max fine_max");
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
            int normal=int.Parse(args[4]),fine=int.Parse(args[5]);
            Require(normal>=256 && normal<=2048 && fine>=normal && fine<=2048,"Invalid target sizes");
            if(args[0]=="build")Convert(args[1],args[2],normal,fine);
            var audit=Verify(args[1],args[2],normal,fine);
            File.WriteAllText(args[3],new JavaScriptSerializer().Serialize(audit),new UTF8Encoding(false));
            return 0;
        } catch(Exception ex){ Console.Error.WriteLine(ex);return 1; }
    }
}

