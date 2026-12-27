using System;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Diagnostics;
using System.Windows.Controls;

internal sealed partial class Manager {
    void Save(string path,double dpi) {
        var e=Get<Grid>("Canvas");
        var size=new Size(1040,706);
        e.Measure(size);e.Arrange(new Rect(size));e.UpdateLayout();
        var target=new RenderTargetBitmap((int)(1040*dpi/96),(int)Math.Ceiling(706*dpi/96),dpi,dpi,PixelFormats.Pbgra32);
        target.Render(e);
        var enc=new PngBitmapEncoder();enc.Frames.Add(BitmapFrame.Create(target));
        using(var stream=File.Create(path+".png")) enc.Save(stream);
    }
    void Proof(string[] args) {
        var dir=args[0];
        if(Directory.Exists(args[1])) {
            string app=Core.FindApp(args[1]);
            if(!File.Exists(Path.Combine(app,@"Data\.cc-test-lab")))throw new Exception("Only isolated fixtures");
            SetPath(app);
            var clock=Stopwatch.StartNew();
            var live=Core.Invoke("scan",app,true,"all","",null);
            Show(live,true);
            if(!live.ok || live.outfits==null || live.outfits.Length!=6)throw new Exception("Invalid snapshot "+live.message);
            var ms=clock.Elapsed.TotalMilliseconds;
            Save(dir+"-initial",96);
            if(live.availableSlots.Length>=6 || Btn("Apply").IsEnabled)throw new Exception("Overfull action must remain unavailable");
            SelectSet(-1);
            foreach(var n in new[]{"traveler","gothic_witch"}) {
                var choice=picks[n].Check;
                choice.IsChecked=true;choice.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
            }
            Voice.IsChecked=false;Voice.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
            if(!Btn("Apply").IsEnabled || Selected!="traveler,gothic_witch")throw new Exception("Dynamic selection error");
            var timing=Stopwatch.StartNew();
            int clicks=60;
            var node=picks["gothic_witch"].Check;
            for(int i=0;i<clicks;i++) {
                node.IsChecked=!node.IsChecked;
                node.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
                Get<Grid>("Canvas").UpdateLayout();
            }
            double click=timing.Elapsed.TotalMilliseconds/clicks;
            Save(dir+"-picked",144);
            var actual=Core.Invoke("scan",app,WithVoice,Selected,"",null);
            foreach(var outfit in actual.outfits.Where(x=>Selected.Split(',').Contains(x.id))) {
                string hint=picks[outfit.id].Slot.Text;
                if(!outfit.slotText.Contains(hint.Substring(2)) || !hint.Contains((Array.IndexOf(new[]{"traveler","gothic_witch"},outfit.id)+27).ToString()))
                    throw new Exception("Slot mapping mismatch "+hint);
            }
            if(!actual.canInstall || actual.voice || WithVoice)throw new Exception("Backend disagreed");
            File.WriteAllText(dir+".json",new JavaScriptSerializer().Serialize(new {
                first=ms,meanClickWithLayout=click,clicks=clicks,items=Selected,remaining=actual.availableSlots.Length-2
            }));
            return;
        }
        if(!HasBundle) {
            if(command!="pick" || !Btn("Apply").IsEnabled)throw new InvalidOperationException("Missing package prompt");
            Save(dir+"-empty",96);
            pack="example.ccpack";
        }
        var r=new JavaScriptSerializer().Deserialize<Report>(File.ReadAllText(args[1]));
        editPath=true;
        Folder.Text=@"D:\Games\黑夜君临\Launcher\App";dir=Path.GetFullPath(dir); editPath=false;
        Show(r,true);
        foreach(int dpi in new[]{96,120,144,192})Save(dir+"-"+dpi,dpi);
        var ticks=Stopwatch.StartNew();
        for(int j=0;j<600;j++){
            var c=picks.Values.ElementAt(j%6);c.Check.IsChecked=c.Check.IsChecked!=true;
            c.Check.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
        }
        ticks.Stop();
        if(Chosen.Count()!=6 || !Btn("Apply").IsEnabled)throw new Exception("Unexpected selection after 600 clicks");
        File.WriteAllText(dir+".txt",ticks.Elapsed.TotalMilliseconds.ToString("F3"));
        r.outfits[0].slot=0;r.outfits[0].installed=true;r.outfits[0].managed=true;r.outfits[0].state="正常";
        r.outfits[1].slot=1;r.outfits[1].installed=true;r.outfits[1].managed=true;r.outfits[1].upgrade=true;
        r.outfits[2].slot=3;r.outfits[2].installed=true;r.outfits[2].managed=true;r.outfits[2].damaged=true;r.outfits[2].state="需修复";
        r.canRepair=true;r.canUndo=true;r.installedCount=3;
        Show(r,false);SelectSet(0);Save(dir+"-update",96);
        if(Chosen.Count()!=1 || Selected!="pilot")throw new Exception("Incorrect upgrade selection");
        SelectSet(-1);if(Chosen.Any())throw new Exception("Selection reset failed");
        SelectSet(1);r.availableSlots=new[]{28,29};Replan();
        if(Btn("Apply").IsEnabled) throw new Exception("Overfull plan allowed");
        SelectSet(0);
        Menu.Visibility=Visibility.Visible;Save(dir+"-menu",96);HideSheets();
        ShowLog();Save(dir+"-log",96);HideSheets();
        SetBusy(true,true);Progress(new Stage{label="正在还原 觉醒魔女  ·  5 / 8",percent=77});
        Save(dir+"-progress",96);
    }
}