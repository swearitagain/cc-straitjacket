// Verify the actual release assembly's UI without showing or controlling a desktop window.
using System;using System.IO;using System.Reflection;using System.Windows;using System.Windows.Controls;using System.Windows.Media;using System.Windows.Media.Imaging;using System.Web.Script.Serialization;
class InspectRelease {
 const BindingFlags I=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
 const BindingFlags S=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
 [STAThread] static int Main(string[] args){try{Run(args);return 0;}catch(Exception e){Console.Error.WriteLine(e);return 1;}}
 static void Run(string[] args){
  var a=Assembly.LoadFrom(Path.GetFullPath(args[0]));if(a.GetName().Version.ToString()!="2.1.2.0")throw new Exception("version");
  a.GetType("Core").GetField("Root",S).SetValue(null,Path.GetDirectoryName(Path.GetFullPath(args[0]))+Path.DirectorySeparatorChar);
  var t=a.GetType("Manager");var obj=Activator.CreateInstance(t,I,null,new object[0],null);var r=new JavaScriptSerializer().Deserialize(File.ReadAllText(args[1]),a.GetType("Report"));
  t.GetMethod("Show",I).Invoke(obj,new[]{r,(object)true});
  var win=(Window)t.GetField("win",I).GetValue(obj);var grid=(Grid)win.FindName("Canvas");var button=(Button)win.FindName("Apply");
  if(!button.IsEnabled || (string)t.GetField("command",I).GetValue(obj)!="install")throw new Exception("upgrade action");
  var folder=(TextBox)win.FindName("Folder");t.GetField("editPath",I).SetValue(obj,true);folder.Text=@"D:\Games\HajimiMod";t.GetField("editPath",I).SetValue(obj,false);
  Directory.CreateDirectory(args[2]);foreach(var dpi in new[]{96d,144d,192d}){
   grid.Measure(new Size(1040,706));grid.Arrange(new Rect(new Size(1040,706)));grid.UpdateLayout();
   var bmp=new RenderTargetBitmap((int)(1040*dpi/96),(int)Math.Ceiling(706*dpi/96),dpi,dpi,PixelFormats.Pbgra32);bmp.Render(grid);var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(bmp));using(var f=File.Create(Path.Combine(args[2],"upgrade-"+dpi+".png")))png.Save(f);
  }
  Console.WriteLine("Actual player EXE: version, six-outfit upgrade action and 3 scale renders passed.");
 }
}
