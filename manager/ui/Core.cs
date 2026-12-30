using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using System.Reflection;

[assembly: AssemblyTitle("CC皮肤管理器")]
[assembly: AssemblyProduct("CC皮肤")]
[assembly: AssemblyVersion("2.1.2.0")]
[assembly: AssemblyFileVersion("2.1.2.0")]

internal sealed class Outfit {
    public string id { get; set; }
    public string label { get; set; }
    public string state { get; set; }
    public string feature { get; set; }
    public string slotText { get; set; }
    public bool installed { get; set; }
    public bool managed { get; set; }
    public bool upgrade { get; set; }
    public bool damaged { get; set; }
    public int slot { get; set; }
}
internal sealed class Row {
    public string name { get; set; }
    public string state { get; set; }
    public string detail { get; set; }
}
internal sealed class Report {
    public bool ok { get; set; }
    public bool canInstall { get; set; }
    public bool canRepair { get; set; }
    public bool registrationOnly { get; set; }
    public bool canUninstall { get; set; }
    public bool canUndo { get; set; }
    public bool voice { get; set; }
    public bool blocked { get; set; }
    public bool canStage { get; set; }
    public string message { get; set; }
    public string gameVersion { get; set; }
    public string packageVersion { get; set; }
    public bool localTrial { get; set; }
    public string status { get; set; }
    public string voiceState { get; set; }
    public string[] logs { get; set; }
    public string[] running { get; set; }
    public int[] availableSlots { get; set; }
    public int installedCount { get; set; }
    public Outfit[] outfits { get; set; }
    public Row[] items { get; set; }
}
internal sealed class Stage {
    public string label { get; set; }
    public int percent { get; set; }
}
internal static class Core {
    public static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    public static string FindApp(string seed) {
        if (String.IsNullOrWhiteSpace(seed)) return "";
        try {
            string root = Path.GetFullPath(seed.Trim(' ', '"'));
            if(File.Exists(root)) root = Path.GetDirectoryName(root);
            foreach(string sub in new[]{".", @"Launcher\App", "App"}) {
                var p = Path.GetFullPath(Path.Combine(root,sub));
                if(File.Exists(Path.Combine(p,"NightreignModLauncher.exe")) &&
                   File.Exists(Path.Combine(p,@"Data\Runtime\release-version.json"))) return p;
            }
        } catch (Exception) { }
        return "";
    }
    public static string FindFrom(string[] args) {
        foreach(string arg in args) {
            if(arg.StartsWith("--") || arg.EndsWith(".ccpack",StringComparison.OrdinalIgnoreCase)) continue;
            string p = FindApp(arg);
            if(p.Length!=0) return p;
        }
        var parent = new DirectoryInfo(Root);
        for(int i=0; i<5 && parent!=null; i++,parent=parent.Parent) {
            var dir = FindApp(parent.FullName);
            if(dir.Length!=0) return dir;
        }
        foreach(var drive in DriveInfo.GetDrives()) {
            try {
                if(drive.DriveType!=DriveType.Fixed || !drive.IsReady) continue;
                foreach(var rel in new[]{@"games\jimi\黑夜君临", @"HajimiMod", @"games\HajimiMod", "黑夜君临"}) {
                    var dir=FindApp(Path.Combine(drive.RootDirectory.FullName,rel));
                    if(dir.Length!=0) return dir;
                }
            } catch(IOException) { } catch(UnauthorizedAccessException) { }
        }
        return "";
    }
    static string Quote(string path) {
        if(path.IndexOfAny(new[]{'"','\r','\n','\0'})>=0) throw new ArgumentException("路径中有无效字符。");
        return "\""+path+new string('\\',path.Length-path.TrimEnd('\\').Length)+"\"";
    }
    public static Report Invoke(string action,string dir,bool voice,string outfits,string pack,Action<Stage> notify) {
        var python = Path.Combine(Root,@"runtime\python.exe");
        var backend = Path.Combine(Root,"manager.py");
        if(!File.Exists(python)||!File.Exists(backend)) throw new FileNotFoundException("请先将安装包全部解压到一个文件夹。");
        var args = "-I -B -X utf8 "+Quote(backend)+" "+action+" --progress --app "+Quote(dir)+
                   " --voice "+(voice?"1":"0")+" --outfits "+Quote(String.IsNullOrWhiteSpace(outfits)?"none":outfits);
        if(!String.IsNullOrEmpty(pack)) args+=" --pack "+Quote(pack);
        var start = new ProcessStartInfo(python,args) {
            WorkingDirectory=Root, UseShellExecute=false, CreateNoWindow=true,
            RedirectStandardOutput=true, RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8, StandardErrorEncoding=Encoding.UTF8
        };
        using(var process = new Process{StartInfo=start}) {
            var diag=new StringBuilder();
            process.ErrorDataReceived += (s,e) => {
                if(String.IsNullOrEmpty(e.Data)) return;
                try {
                    var step=new JavaScriptSerializer().Deserialize<Stage>(e.Data);
                    if(step!=null && notify!=null) notify(step);
                } catch(Exception) { diag.AppendLine(e.Data); }
            };
            process.Start();
            process.BeginErrorReadLine();
            var output = process.StandardOutput.ReadToEnd().Trim(' ','\n','\r','\t','\ufeff');
            process.WaitForExit();
            if(output.Length==0) throw new InvalidOperationException("检测程序未返回结果。\n"+diag.ToString().Trim());
            var json = output.Substring(output.LastIndexOf('\n')+1);
            var report = new JavaScriptSerializer().Deserialize<Report>(json);
            if(report==null || (process.ExitCode!=0 && report.ok)) throw new InvalidOperationException("检测结果异常，请重新检测。");
            return report;
        }
    }
    public static void Launch(string dir) {
        string path=Path.Combine(dir,"NightreignModLauncher.exe");
        if(!File.Exists(path)) throw new FileNotFoundException("尚未找到基米启动器。");
        Process.Start(new ProcessStartInfo(path){WorkingDirectory=dir,UseShellExecute=true});
    }
}
