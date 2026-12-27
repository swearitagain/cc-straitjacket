using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using NightreignModLauncher.Infrastructure;
using NightreignModLauncher.Infrastructure.Services;
class Import {
 public static int Main(string[] args) {
   try {
    var dir=Path.GetFullPath(args[0]);
    if(!File.Exists(Path.Combine(dir,".cc-stage")) || Path.GetFileName(dir)!="Data" || !Directory.GetParent(dir).Name.StartsWith("CC-stage-"))throw new Exception("Not an isolated fixture");
    var svc=new SkinService(new DataPaths(dir));
    var file=args[1];var game=args[2];int slot=int.Parse(args[3]);
    var inspect=JsonSerializer.SerializeToElement(svc.UserInspect(file,game));
    var f=inspect.GetProperty("sets").EnumerateArray().Single();
    var model=f.GetProperty("model").GetInt32();
    var name=f.GetProperty("name").GetString();
    var allowed=
     (model==7163 && name=="CC皮肤") ||
     (model==7164 && name=="CC皮肤·居家服") ||
     (model==7165 && name=="CC皮肤·机师服") ||
     (model==7166 && name=="CC皮肤·校服") ||
     (model==7167 && name=="CC皮肤·旅人装") ||
     (model==7168 && name=="CC皮肤·晚宴礼服") ||
     (model==7169 && name=="CC皮肤·觉醒魔女");
    if(f.GetProperty("status").GetString()!="ok" || !f.GetProperty("face").GetBoolean() || f.GetProperty("hero").GetInt32()!=-1 || !allowed || new[]{"badMaterials","faceProblems","noteProblems","programs"}.Any(x=>inspect.GetProperty(x).GetArrayLength()>0))
     throw new Exception("皮肤没有通过基米的正常导入检查。");
    svc.UserImport(file,new[]{new ValueTuple<string,string>(f.GetProperty("key").GetString(),name)},game);
    var list=JsonSerializer.SerializeToElement(svc.UserList());
    var entry=list.GetProperty("skins").EnumerateArray().Single(x=>x.GetProperty("slot").GetInt32()==slot);
    if(!entry.GetProperty("face").GetBoolean() || entry.GetProperty("name").GetString()!=name || entry.GetProperty("model").GetInt32()!=7900+slot)throw new Exception("导入结果或位置不符。");
    Console.WriteLine(entry);
    return 0;
   }catch(Exception ex){Console.Error.WriteLine(ex.Message);return 2;}
 }
}
