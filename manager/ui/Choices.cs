using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Automation;

internal sealed partial class Manager {
    static readonly string[] ids={"straitjacket","pilot","ashford","traveler","chess_gown","gothic_witch"};
    static readonly string[] labels={"白色拘束服","机师服","阿什福德校服","旅人装","晚宴礼服","觉醒魔女"};
    static readonly string[] trim={"红宝石光晕","双尾背饰","校服发结","旅人头巾","星簪与耳饰","头纱与魔环"};
    static readonly string[] hues={"6B7C7E","745B69","8B7653","8E5945","435B8F","6F5897"};
    static readonly Dictionary<string,ImageSource> artwork = new Dictionary<string,ImageSource>();
    sealed class Choice {
        public Outfit Data;
        public CheckBox Check;
        public TextBlock Slot;
        public TextBlock State;
    }
    readonly Dictionary<string,Choice> picks = new Dictionary<string,Choice>();
    static Brush ColorOf(string value) {
        var brush=(SolidColorBrush)new BrushConverter().ConvertFromString(value);
        brush.Freeze(); return brush;
    }
    static ImageSource LoadArt(string name) {
        ImageSource picture;
        if(artwork.TryGetValue(name, out picture)) return picture;
        string external = Path.Combine(Core.Root, "looks", name + ".png");
        if(File.Exists(external)) {
            try {
                using(var stream = File.OpenRead(external)) {
                    var b = new BitmapImage();
                    b.BeginInit();b.CacheOption=BitmapCacheOption.OnLoad;b.StreamSource=stream;b.EndInit();
                    b.Freeze();picture=b;
                }
            } catch(Exception) { picture = null; }
        }
        if(picture == null) {
            using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream(name+".png")) {
                if(stream==null) picture=Insignia(Array.IndexOf(ids,name));
                else {
                    var b=new BitmapImage();
                    b.BeginInit();b.CacheOption=BitmapCacheOption.OnLoad;b.StreamSource=stream;b.EndInit();
                    b.Freeze();picture=b;
                }
            }
        }
        artwork.Add(name,picture);
        return picture;
    }
    static TextBlock Word(string title,double size,string color,int top) {
        return new TextBlock {
            Text=title,FontSize=size,Foreground=ColorOf(color),Margin=new Thickness(0,top,0,0),
            TextTrimming=TextTrimming.CharacterEllipsis
        };
    }
    Choice Card(Outfit outfit,int index,bool check) {
        var tile = new CheckBox { Style=(Style)win.FindResource("choice"),IsChecked=check,Margin=new Thickness(6) };
        var body=new Grid {ClipToBounds=true};
        var tint = new RadialGradientBrush();
        tint.Center=tint.GradientOrigin=new Point(.22,.56);tint.RadiusX=.45;tint.RadiusY=.78;
        tint.GradientStops.Add(new GradientStop((Color)ColorConverter.ConvertFromString("#DA"+hues[index]),0));
        tint.GradientStops.Add(new GradientStop((Color)ColorConverter.ConvertFromString("#00"+hues[index]),1));
        body.Children.Add(new Border {CornerRadius=new CornerRadius(13),Background=tint});
        var picture=LoadArt(ids[index]);
        bool emblem=picture is DrawingImage;
        double extent=emblem?119:161;
        var art=new Image {
            Width=extent, Height=extent, Source=picture,HorizontalAlignment=HorizontalAlignment.Left,
            VerticalAlignment=VerticalAlignment.Top,
            Margin=emblem?new Thickness(16,14,0,0):new Thickness(-4,1,0,-10),Stretch=Stretch.Uniform
        };
        RenderOptions.SetBitmapScalingMode(art,BitmapScalingMode.HighQuality);
        var mask = new LinearGradientBrush { StartPoint=new Point(0,0),EndPoint=new Point(1,0)};
        mask.GradientStops.Add(new GradientStop(Colors.Black,0.71));
        mask.GradientStops.Add(new GradientStop(Colors.Transparent,1));
        if(!emblem) art.OpacityMask=mask;
        var frame=new Grid {Clip=new RectangleGeometry(new Rect(0,0,316,152),12,12)};
        frame.Children.Add(art);
        body.Children.Add(frame);
        var tags=new StackPanel{Margin=new Thickness(148,0,8,0), VerticalAlignment=VerticalAlignment.Center};
        var status=Word("",12,"#BBC7C1",0);
        var title=Word(labels[index],17,"#F8FAF4",7);title.FontWeight=FontWeights.DemiBold;
        var detail=Word(trim[index],13,"#B6C0C4",4);
        var slot=Word("",12,"#AAB4BE",13);
        foreach(var el in new[]{status,title,detail,slot}) tags.Children.Add(el);
        body.Children.Add(tags);
        tile.Content=body;
        tile.ToolTip=labels[index]+"  ·  "+(outfit.feature??trim[index])+"\n勾选后一起安装或更新，取消勾选会保留已装衣装。";
        AutomationProperties.SetName(tile,labels[index]);
        tile.Click+=(s,e)=>Replan();
        return new Choice{Data=outfit,Check=tile,Slot=slot,State=status};
    }
    void BindCards(Outfit[] rows,bool reset) {
        var prior=picks.ToDictionary(pair=>pair.Key,pair=>pair.Value.Check.IsChecked==true);
        var panel=Get<Panel>("Cards");panel.Children.Clear();picks.Clear();
        if(rows==null || rows.Length==0)
            rows=ids.Select((id,i)=>new Outfit{id=id,label=labels[i],slot=-1,state="待检测"}).ToArray();
        foreach(var row in rows) {
            int i=Array.IndexOf(ids,row.id);
            if(i<0)continue;
            bool selected=reset || !prior.ContainsKey(row.id) || prior[row.id];
            var choice=Card(row,i,selected);
            picks.Add(row.id,choice);panel.Children.Add(choice.Check);
        }
    }
    IEnumerable<Choice> Chosen {
        get {return picks.Values.Where(x=>x.Check.IsChecked==true);}
    }
    void SelectSet(int value) {
        foreach(var choice in picks.Values)
            choice.Check.IsChecked=value>0 || (value==0 && choice.Data.upgrade);
        Replan();
    }
    void Summary(string title, string sub, bool warn=false) {
        Txt("Summary").Text=title;Txt("Hint").Text=sub;
        Txt("Hint").ToolTip=sub;Txt("Summary").ToolTip=title;
        Get<System.Windows.Shapes.Ellipse>("Lamp").Fill=ColorOf(warn?"#F4B48A":"#DCEBAC");
    }
    void Replan() {
        if(busy) return;
        var selected=Chosen.ToArray(); bool valid=report!=null && report.ok;
        var slots=new Queue<int>(valid && report.availableSlots!=null?report.availableSlots:new int[0]);
        int count=selected.Length;
        Txt("Count").Text="已选 "+count+" / "+picks.Count;
        var put=Btn("Apply");put.IsEnabled=false;
        Btn("Upgrades").IsEnabled=valid && picks.Values.Any(c=>c.Data.upgrade);
        Btn("Undo").IsEnabled=report!=null && report.canUndo && (report.running==null || report.running.Length==0);
        Btn("ResetPack").IsEnabled=pack.Length>0 && bundled;
        Btn("Launch").IsEnabled=valid && report.installedCount>0 && !report.canRepair && !report.blocked;
        Btn("Remove").IsEnabled=valid && !report.blocked && (selected.Any(c=>c.Data.managed) ||
            (!picks.Values.Any(c=>c.Data.managed) && report.canUninstall));
        Btn("Repair").IsEnabled=valid && !report.blocked && report.canRepair;
        int add=0,update=0,remove=0;
        foreach(var c in picks.Values) {
            var row=c.Data;
            bool active=c.Check.IsChecked==true;
            string state=row.upgrade?"待更新":(row.state=="正常"?"已安装":row.state);
            if(state=="槽位不足" && (!active || slots.Count>0))state="未安装";
            int slot=row.slot;
            if(active && !row.installed) { add++; if(slots.Count!=0)slot=slots.Dequeue(); }
            if(active && row.upgrade)update++;
            if(active && row.managed)remove++;
            c.Slot.Text=slot>=0?(row.installed?"当前":"预计")+"第 "+(slot+1)+" 格":active&&valid?"暂无空位":"—";
            c.State.Text=state;
            c.State.Foreground=ColorOf(row.damaged || row.upgrade || state=="冲突"?"#F2C497":row.installed?"#BFE99E":"#C0CDD0");
        }
        Btn("Remove").Content=remove>0?"卸载所选 "+remove+" 套":"卸载受管内容";
        if(!valid && !HasBundle) {
            command="pick";
            Visible(Voice,false);
            Txt("VoiceLabel").Text="独立管理器";
            Txt("VoiceHint").Text="请将 CC皮肤.ccpack 拖入这里，或点击右下角选择本地离线包。";
            Summary("请先选择衣装包","已解压完整版？直接使用完整目录里的管理器即可。");
            put.Content="选择离线包";put.IsEnabled=true;
            return;
        }
        bool wardrobe=valid && report.voiceState=="external";
        Visible(Voice,!wardrobe);
        Txt("VoiceLabel").Text=wardrobe?"衣装版":"日语语音";
        Txt("VoiceHint").Text=wardrobe?"保留游戏原有声音和配音设置，六套共用动态表情与披萨待机。":valid && report.voice?"已安装  ·  游戏内按 F5，在语音栏选择「CC皮肤」":
            WithVoice?"六套共用一个语音包，安装后在衣柜选择「CC皮肤」":"本次跳过语音，保留原有设置";
        command="install";
        if(!valid) {
            command="scan";put.IsEnabled=true;put.Content=dir.Length==0?"选择基米目录":"重新检测";
            Summary(dir.Length==0?"选择启动器所在目录":"暂时无法读取衣柜",
                report!=null?report.message:"可直接将基米启动器拖入窗口，或粘贴路径后按回车。",true);return;
        }
        var free=(report.availableSlots??new int[0]).Length;
        bool needsVoice=WithVoice && new[]{"absent","legacy","outdated"}.Contains(report.voiceState);
        bool hasFiles=add+update>0;
        if(WithVoice && (report.voiceState=="conflict"||report.voiceState=="unsupported")) {
            Summary("当前无法安装语音","请关闭日语语音开关后选装衣装，或在检测详情查看原因。",true);
            put.Content="检查语音";return;
        }
        if(report.blocked || report.status=="不兼容") {
            string message=report.running!=null && report.running.Length>0?"请先退出游戏与基米启动器，再点「重新检测」。":report.message;
            Summary(report.running!=null && report.running.Length>0?"游戏或启动器正在运行":report.status,message,true);
            put.Content="等待处理";return;
        }
        if(add>free) {Summary("衣柜空位不足","所选衣装还需要 "+(add-free)+" 格，请减少勾选或腾出空位。",true);put.Content="空位不足";return;}
        if(hasFiles && !report.canStage) {Summary(report.status,report.message,true);put.Content="检查环境";return;}
        if(!hasFiles && report.canRepair) {
            Summary("有已安装的内容需要修复","保留原有槽位。可在检测详情中核对损坏或缺失的项目。",true);
            command="repair";put.Content="修复已安装内容";put.IsEnabled=true;return;
        }
        if(hasFiles || needsVoice) {
            var ops=new List<string>();
            if(add>0)ops.Add("新装 "+add+" 套");
            if(update>0)ops.Add("更新 "+update+" 套");
            if(needsVoice)ops.Add("日语语音");
            Summary(String.Join("   ·   ",ops),"当前空位 "+free+" / 30    ·    完成后剩余 "+(free-add)+" 格    ·    自动备份，可撤销");
            put.Content=add==0&&update==0?"安装语音":update>0?(add>0?"安装并更新":"更新 "+update+" 套"):"安装 "+add+" 套";
            put.IsEnabled=true;
        } else if(report.installedCount>0) {
            Summary("已安装 "+report.installedCount+" 套","本次勾选无需变更。管理菜单可修复、撤销或卸载。");
            command="launch";put.Content="打开基米启动器";put.IsEnabled=Btn("Launch").IsEnabled;
        } else {
            put.Content="选择衣装";Summary("尚未选择衣装","点击衣装卡片可单独选装，已装衣装会保留。");
        }
    }
}