using System;
using System.Linq;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Input;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Win32;

internal sealed partial class Manager {
    readonly Window win;
    Report report;
    string dir="", pack="", command="scan", lastAction="";
    bool busy, editPath, committing;
    readonly bool bundled=File.Exists(Path.Combine(Core.Root,"CC皮肤.ccpack"));
    bool HasBundle {get{return pack.Length>0 || bundled;}}
    T Get<T>(string name) where T:class {return (T)win.FindName(name);}
    TextBlock Txt(string name) {return Get<TextBlock>(name);}
    Button Btn(string name) {return Get<Button>(name);}
    CheckBox Voice {get{return Get<CheckBox>("Voice");}}
    bool WithVoice {get{return Voice.IsChecked==true && (report==null || report.voiceState!="external");}}
    TextBox Folder {get{return Get<TextBox>("Folder");}}
    Grid Menu {get{return Get<Grid>("ToolMenu");}}
    Border Overlay {get{return Get<Border>("Overlay");}}
    static void Visible(UIElement e,bool visible) {e.Visibility=visible?Visibility.Visible:Visibility.Collapsed;}
    string Selected {get{return String.Join(",",Chosen.Select(c=>c.Data.id));}}
    Manager() {
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Window.xaml"))
            win=(Window)XamlReader.Load(stream);
        var area=SystemParameters.WorkArea;
        double scale=Math.Min(1,Math.Min((area.Width-20)/1040,(area.Height-20)/706));
        win.Width=1040*scale;win.Height=706*scale;
        win.Icon=LoadArt("gothic_witch");
        BindCards(null,true);
        Get<Grid>("Titlebar").MouseLeftButtonDown+=(s,e)=>{if(e.LeftButton==MouseButtonState.Pressed)win.DragMove();};
        Btn("Quit").Click+=(s,e)=>win.Close();Btn("Min").Click+=(s,e)=>win.WindowState=WindowState.Minimized;
        Btn("All").Click+=(s,e)=>SelectSet(1);Btn("None").Click+=(s,e)=>SelectSet(-1);
        Btn("Upgrades").Click+=(s,e)=>SelectSet(0);
        Voice.Click+=(s,e)=>Replan();
        Btn("Refresh").Click+=async(s,e)=>await Scan(false);
        Btn("Browse").Click+=async(s,e)=>await Browse();
        Btn("Package").Click+=async(s,e)=>await ChoosePack();
        Btn("Details").Click+=(s,e)=>ShowLog();
        Btn("Verify").Click+=async(s,e)=>{HideSheets();await Scan(true);ShowLog();};
        Btn("Dismiss").Click+=(s,e)=>HideSheets();
        Btn("Copy").Click+=(s,e)=>{
            try{Clipboard.SetText(Get<TextBox>("Log").Text);Btn("Copy").Content="已复制";}
            catch(Exception){Notice("剪贴板正被使用，请稍后重试。");}
        };
        Btn("Tools").Click+=(s,e)=>Visible(Menu,true);
        Menu.MouseLeftButtonDown+=(s,e)=>{if(e.OriginalSource==Menu)HideSheets();};
        Btn("Apply").Click+=async(s,e)=>await Act(command);
        Btn("Remove").Click+=async(s,e)=>await Act("uninstall");
        Btn("Undo").Click+=async(s,e)=>await Act("undo");
        Btn("Repair").Click+=async(s,e)=>await Act("repair");
        Btn("Launch").Click+=async(s,e)=>await Act("launch");
        Btn("ResetPack").Click+=async(s,e)=>{HideSheets();await Pick("");};
        Folder.TextChanged+=(s,e)=>{
            if(editPath || busy)return;
            dir=Core.FindApp(Folder.Text);report=null;Txt("Game").Text="";
            BindCards(null,false);Replan();
        };
        Folder.KeyDown+=async(s,e)=>{if(e.Key==Key.Return){e.Handled=true;await Scan(false);}};
        win.PreviewDragOver+=(s,e)=>{
            e.Effects=!busy&&e.Data.GetDataPresent(DataFormats.FileDrop)?DragDropEffects.Copy:DragDropEffects.None;
            e.Handled=true;
        };
        win.PreviewDrop+=async(s,e)=>{
            e.Handled=true;
            if(busy || !e.Data.GetDataPresent(DataFormats.FileDrop))return;
            string[] files=e.Data.GetData(DataFormats.FileDrop) as string[];
            if(files==null || files.Length!=1){Notice("请一次拖入一个目录、启动器或更新包。");return;}
            HideSheets();
            if(files[0].EndsWith(".ccpack",StringComparison.OrdinalIgnoreCase))await Pick(files[0]);
            else {SetPath(files[0]);await Scan(false);}
        };
        win.PreviewKeyDown+=async(s,e)=>{
            if(e.Key==Key.Escape){HideSheets();e.Handled=true;}
            if(!busy && e.Key==Key.F5){HideSheets();e.Handled=true;await Scan(false);}
        };
        win.Closing+=(s,e)=>{
            if(committing){e.Cancel=true;Notice("正在变更文件，请等本次操作完成。");}
        };
        Replan();
    }
    void Notice(string text) {MessageBox.Show(win,text,"CC皮肤",MessageBoxButton.OK,MessageBoxImage.Information);}
    void SetPath(string value) {
        editPath=true;
        dir=Core.FindApp(value);
        Folder.Text=dir.Length>0?dir:value;Folder.ToolTip=Folder.Text;
        Folder.CaretIndex=Folder.Text.Length;Folder.ScrollToEnd();editPath=false;
    }
    async Task ChoosePack() {
        var dialog=new OpenFileDialog{Title="选择 CC皮肤离线包",Filter="CC皮肤离线包|*.ccpack",CheckFileExists=true};
        if(dialog.ShowDialog(win)==true)await Pick(dialog.FileName);
    }
    async Task Pick(string path) {
        if(busy)return;
        pack=path;lastAction="";report=null;
        Btn("Package").Content=pack.Length>0?"已选外部包":bundled?"选择更新包":"选择离线包";
        Btn("Package").ToolTip=pack.Length>0?pack:"选择本地 .ccpack 更新包";
        await Scan(false,true);
    }
    async Task Browse() {
        if(busy)return;
        using(var picker=new System.Windows.Forms.FolderBrowserDialog()){
            picker.Description="选择基米安装目录，或 Launcher 中的 App 文件夹";
            picker.SelectedPath=dir;picker.ShowNewFolderButton=false;
            if(picker.ShowDialog()!=System.Windows.Forms.DialogResult.OK)return;
            SetPath(picker.SelectedPath);
        }
        await Scan(false);
    }
    void HideSheets() {Visible(Overlay,false);Visible(Menu,false);}
    void ShowLog() {
        if(busy)return;
        var b=new StringBuilder();
        if(lastAction.Length>0)b.AppendLine(lastAction).AppendLine();
        if(report!=null) {
            if(Chosen.Any())b.AppendLine("当前勾选    ·    "+String.Join("、",Chosen.Select(c=>c.Data.label))).AppendLine();
            b.AppendLine("上次检测    ·    "+report.status).AppendLine();
            if(!report.ok || report.blocked)b.AppendLine(report.message).AppendLine();
            foreach(var row in report.items??new Row[0])
                b.AppendLine(row.name+"    ·    "+row.state).AppendLine(row.detail).AppendLine();
            foreach(var item in report.logs??new string[0])b.AppendLine(item);
        } else b.Append("可拖入基米启动器或选择所在目录。");
        var text=Get<TextBox>("Log");text.Text=b.ToString();text.ScrollToHome();
        Btn("Copy").Content="复制记录";Btn("Verify").IsEnabled=dir.Length!=0;
        Txt("PackHint").Text=pack.Length>0?Path.GetFileName(pack):bundled?"随附离线包  ·  CC皮肤.ccpack":"尚未选择离线包";
        Visible(Overlay,true);Btn("Dismiss").Focus();
    }
    void SetBusy(bool wait,bool changes=false) {
        busy=wait;committing=wait&&changes;
        foreach(string n in new[]{"All","None","Upgrades","Package","Details","Browse","Refresh","Tools","Voice","Cards","Folder","Apply"})
            Get<UIElement>(n).IsEnabled=!wait;
        Visible(Get<Border>("Meter"),wait);Visible(Txt("Hint"),!wait);
        if(wait) {
            Btn("Apply").Content=changes?"处理中…":"检测中…";
            Progress(new Stage { label=changes?"正在核对安装计划与签名…":"正在读取衣柜和离线包…",percent=1 });
        }
    }
    void Progress(Stage stage) {
        if(!busy || stage==null)return;
        Txt("Summary").Text=stage.label;
        double width=Math.Max(1,Get<Grid>("Plan").ActualWidth);
        Get<Border>("Bar").Width=Math.Max(2,width*Math.Min(100,Math.Max(0,stage.percent))/100.0);
    }
    Task<Report> Call(string action,string outfitIds) {
        string folder=dir, bundle=pack;bool voice=WithVoice;
        return Task.Run(()=>Core.Invoke(action,folder,voice,outfitIds,bundle,step=>{
            if(!win.Dispatcher.HasShutdownStarted)
                win.Dispatcher.BeginInvoke(new Action(()=>Progress(step)),DispatcherPriority.Background);
        }));
    }
    void Show(Report r,bool reset) {
        report=r;
        Txt("Version").Text=r.localTrial?"本地试装 · 待验收":(String.IsNullOrWhiteSpace(r.packageVersion)?"":"v"+r.packageVersion);
        Txt("Game").Text=r.gameVersion??"";
        BindCards(r.outfits,reset);Replan();
    }
    async Task Scan(bool verify,bool reset=false) {
        if(busy)return;
        SetPath(Folder.Text);
        if(dir.Length==0 || !HasBundle) {
            report=null;Txt("Game").Text="";BindCards(null,reset);Replan();return;
        }
        SetBusy(true);
        Report r;
        try {r=await Call(verify?"check":"scan","all");}
        catch(Exception e) {r=new Report{message=e.Message};}
        SetBusy(false);Show(r,reset);
    }
    bool Confirm(string text) {
        return MessageBox.Show(win,text,"确认变更",MessageBoxButton.OKCancel,MessageBoxImage.Question,
            MessageBoxResult.Cancel)==MessageBoxResult.OK;
    }
    async Task Act(string action) {
        if(busy)return;
        HideSheets();
        if(action=="pick"){await ChoosePack();return;}
        if(action=="scan"){if(dir.Length==0)await Browse();else await Scan(false);return;}
        if(action=="launch") {
            try{Core.Launch(dir);win.Close();}catch(Exception ex){Notice(ex.Message);}return;
        }
        if(action=="uninstall") {
            var rows=Chosen.Where(x=>x.Data.managed).ToList();
            string list=String.Join("、",rows.Select(x=>x.Data.label));
            bool last=report.voiceState!="external" && picks.Values.Count(x=>x.Data.managed)==rows.Count;
            string question=(list.Length>0?"卸载 "+list+"？\n":"")+
                (last?"若这是最后一套，将同时移除本工具安装的共用语音。\n":"")+
                "其他皮肤与存档将保留，可撤销此次操作。";
            if(!Confirm(question))return;
        }
        if(action=="undo" && !Confirm("按上次备份恢复文件与槽位？\n如有文件被其他程序改动，将停止恢复。"))return;
        if(action=="repair" && !Confirm(report.registrationOnly?"只补回已安装皮肤的姿态登记？模型、语音和版本保持不变。":"修复已安装内容与缺失的姿态登记？\n本次会检查全部已装衣装，同时补回能确认归属的自制姿态登记。"))return;
        var selected=Selected;
        SetBusy(true,true);Report change;
        try {change=await Call(action,selected);}
        catch(Exception ex){change=new Report{message=ex.Message};}
        lastAction=change.message+"\n"+String.Join("\n",change.logs??new string[0]);
        if(change.ok) {
            Report fresh=change;
            if(action=="undo") {
                try {fresh=await Call("scan","all");}
                catch(Exception ex) {fresh=new Report{message=ex.Message};}
            }
            SetBusy(false);Show(fresh,false);
            if(fresh.ok) {
                Summary(action=="undo"?"已撤销上次变更":action=="uninstall"?"卸载完成":action=="repair"?"修复完成":"安装完成",
                   "已安装 "+fresh.installedCount+" 套    ·    "+(fresh.voice?"进游戏按 F5，语音选择「CC皮肤」":"检测详情中可查看操作记录"));
            }
        } else {
            SetBusy(false);Replan();Summary("操作未完成",change.message,true);ShowLog();
        }
    }
    [STAThread]
    static int Main(string[] args) {
        try {
            var app=new Application();
            var panel=new Manager();
#if PROOF
            panel.Proof(args);return 0;
#else
            panel.win.Loaded+=async(s,e)=>{
                var folder=Core.FindFrom(args);
                panel.SetPath(folder);
                var chosen=args.FirstOrDefault(x=>x.EndsWith(".ccpack",StringComparison.OrdinalIgnoreCase)&&File.Exists(x))??"";
                await panel.Pick(chosen);
                if(args.Contains("--launch-guard") && panel.Btn("Launch").IsEnabled && panel.report!=null)
                    await panel.Act("launch");
            };
            return app.Run(panel.win);
#endif
        } catch(Exception e) {
#if PROOF
            File.WriteAllText(args[0]+".error",e.ToString());
#else
            MessageBox.Show(e.Message,"CC皮肤管理器",MessageBoxButton.OK,MessageBoxImage.Warning);
#endif
            return 1;
        }
    }
}