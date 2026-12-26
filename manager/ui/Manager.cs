using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Diagnostics;
using System.Web.Script.Serialization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Collections.Generic;

[assembly:AssemblyTitle("CC皮肤管理器")]
[assembly:AssemblyProduct("CC皮肤")]
[assembly:AssemblyVersion("1.1.1.0")]
[assembly:AssemblyFileVersion("1.1.1.0")]

internal class Row {
    public string name {get;set;}
    public string state {get;set;}
    public string detail {get;set;}
}
internal class Report {
    public bool ok {get;set;}
    public string message {get;set;}
    public string app {get;set;}
    public string gameVersion {get;set;}
    public string installedVersion {get;set;}
    public string packageVersion {get;set;}
    public string status {get;set;}
    public string slot {get;set;}
    public bool voice {get;set;}
    public bool canInstall {get;set;}
    public bool canRepair {get;set;}
    public bool canUninstall {get;set;}
    public bool canUndo {get;set;}
    public Row[] items {get;set;}
    public string[] logs {get;set;}
}
internal static class Core {
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static string FindApp(string seed) {
        if (String.IsNullOrWhiteSpace(seed)) return "";
        try {
            string p = Path.GetFullPath(seed.Trim(' ', '"'));
            if(File.Exists(p)) p=Path.GetDirectoryName(p);
            foreach (string rel in new[]{".", "Launcher\\App", "App"}) {
                string candidate=Path.GetFullPath(Path.Combine(p,rel));
                if(File.Exists(Path.Combine(candidate,"NightreignModLauncher.exe")) &&
                   File.Exists(Path.Combine(candidate,@"Data\Runtime\release-version.json"))) return candidate;
            }
        } catch (Exception) {}
        return "";
    }
    internal static string Guess() {
        var info = new DirectoryInfo(Root);
        for (int i=0;info!=null && i<5;i++,info=info.Parent) {
            string local=FindApp(info.FullName);
            if(local.Length!=0) return local;
        }
        foreach (var drive in DriveInfo.GetDrives()) {
            try {
                if(drive.DriveType!=DriveType.Fixed || !drive.IsReady)continue;
                foreach(string rel in new[]{@"games\jimi\黑夜君临", @"HajimiMod", @"games\HajimiMod", @"黑夜君临"}){
                    string result=FindApp(Path.Combine(drive.RootDirectory.FullName,rel));
                    if(result.Length>0)return result;
                }
            } catch(IOException) {} catch(UnauthorizedAccessException) {}
        }
        return "";
    }
    static string Q(string p) {
        if (p.IndexOfAny(new[]{'"','\0','\r','\n'})>=0) throw new ArgumentException("路径中有非法字符。");
        return "\""+p+new string('\\',p.Length-p.TrimEnd('\\').Length)+"\"";
    }
    internal static Report Invoke(string action, string path, bool withVoice, string pack) {
        var py=Path.Combine(Root,@"runtime\python.exe");
        var main=Path.Combine(Root,"manager.py");
        if (!File.Exists(py)||!File.Exists(main)) throw new FileNotFoundException("安装文件不完整。请先解压整个文件夹，保留 manager.py 与 runtime 目录。");
        var args="-I -B -X utf8 "+Q(main)+" "+action+" --app "+Q(path)+" --voice "+(withVoice?"1":"0");
        if(!String.IsNullOrEmpty(pack)) args+=" --pack "+Q(pack);
        var psi=new ProcessStartInfo(py,args){
            WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
        };
        using(var p=Process.Start(psi)){
            var stdout=p.StandardOutput.ReadToEndAsync(); var stderr=p.StandardError.ReadToEndAsync();
            p.WaitForExit();
            string outtext=stdout.GetAwaiter().GetResult().Trim('\r','\n',' ','\t','\ufeff');
            string err=stderr.GetAwaiter().GetResult().Trim();
            int pos=outtext.LastIndexOf('\n')+1;
            string json=outtext.Substring(pos).Trim('\ufeff',' ','\t');
            Report rep;
            try { rep=new JavaScriptSerializer(){MaxJsonLength=4*1024*1024}.Deserialize<Report>(json); }
            catch {rep=null;}
            if(rep==null){
                return new Report{status="检测中断",message="未能读取结果。请查看操作记录后重新检测。",logs=new[]{outtext,err}};
            }
            rep.ok=rep.ok && p.ExitCode==0;
            var log=new List<string>();
            if(pos>0) log.Add(outtext.Substring(0,pos).Trim());
            if(rep.logs!=null)log.AddRange(rep.logs);
            if(err!="")log.Add(err);
            rep.logs=log.ToArray();
            return rep;
        }
    }
}
internal static class Theme {
    public static Color C(int n){return Color.FromArgb((n>>16)&255,(n>>8)&255,n&255);}
    public static readonly Color bg=C(0x111915), panel=C(0x18221e), row=C(0x202d26), line=C(0x314239),
      text=C(0xf2f5ef),hint=C(0xa5b7aa),soft=C(0x879b90),green=C(0xc5eb91),mint=C(0x9bddb5),
      amber=C(0xf0c884),rose=C(0xff9d98), quiet=C(0x7d8e84);
    public static Color Tone(string word) {
        if (word==null)return hint;
        if(new[]{"错误","冲突","无效","失败","损坏","异常","不兼容","不支持","不可用","被修改"}.Any(word.Contains))return rose;
        if(new[]{"缺失","更新","待","修复","未通过","检查","差异"}.Any(word.Contains))return amber;
        if(word.Contains("未")||word.Contains("无"))return hint;
        if(new[]{"完整","正常","健康","就绪","已安装","成功","通过","匹配","最新"}.Any(word.Contains))return mint;
        return hint;
    }
    public static GraphicsPath Shape(Rectangle r,int radius) {
        var path=new GraphicsPath();
        int n=Math.Max(2,Math.Min(radius*2,Math.Min(r.Width,r.Height)));
        path.AddArc(r.Left,r.Top,n,n,180,90);path.AddArc(r.Right-n,r.Top,n,n,270,90);
        path.AddArc(r.Right-n,r.Bottom-n,n,n,0,90);path.AddArc(r.Left,r.Bottom-n,n,n,90,90);
        path.CloseFigure();return path;
    }
    public static void Box(Graphics g,Rectangle r,int radius,Color fill,Color? edge=null){
        if(r.Width<=1||r.Height<=1)return;
        r.Width--;r.Height--;
        using(var path=Shape(r,radius)){
            using(var b=new SolidBrush(fill))g.FillPath(b,path);
            if(edge.HasValue) using(var pen=new Pen(edge.Value)) g.DrawPath(pen,path);
        }
    }
    public static void Draw(Graphics g,string s,Font f,Color fg,Rectangle r, TextFormatFlags flags=TextFormatFlags.Left){
        if (!String.IsNullOrEmpty(s) && r.Width>0)TextRenderer.DrawText(g,s,f,r,fg,
            TextFormatFlags.NoPrefix|TextFormatFlags.NoPadding|TextFormatFlags.EndEllipsis|TextFormatFlags.VerticalCenter|TextFormatFlags.SingleLine|flags);
    }
}
internal sealed class ActionButton:Button {
    internal string mode="";
    internal bool active;
    bool over,pressed;
    public ActionButton(string name,string type) {
        mode=type;Text=name;AccessibleName=name;FlatStyle=FlatStyle.Flat;FlatAppearance.BorderSize=0;
        UseVisualStyleBackColor=false;Cursor=Cursors.Hand;BackColor=Theme.bg;
        SetStyle(ControlStyles.UserPaint|ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.ResizeRedraw,true);
    }
    protected override void OnMouseEnter(EventArgs e){over=true;Invalidate();base.OnMouseEnter(e);}
    protected override void OnMouseLeave(EventArgs e){over=pressed=false;Invalidate();base.OnMouseLeave(e);}
    protected override void OnMouseDown(MouseEventArgs e){pressed=true;Invalidate();base.OnMouseDown(e);}
    protected override void OnMouseUp(MouseEventArgs e){pressed=false;Invalidate();base.OnMouseUp(e);}
    protected override void OnEnabledChanged(EventArgs e){over=pressed=false;Invalidate();base.OnEnabledChanged(e);}
    protected override void OnPaint(PaintEventArgs e){
        var g=e.Graphics;g.SmoothingMode=SmoothingMode.AntiAlias;
        Color fill=over?Theme.C(0x304137):Theme.row;
        Color ink=mode=="remove"?Theme.rose:Theme.text;
        Color? edge=Theme.line;
        if(mode=="main"){fill=over?Theme.C(0xdbffae):Theme.green;ink=Theme.C(0x152211);edge=null;}
        if(mode=="tab"){fill=BackColor;ink=active?Theme.green:(over?Theme.text:Theme.hint);edge=null;}
        if(mode=="link"){fill=over?Theme.row:BackColor;ink=Theme.green;edge=null;}
        if(pressed) fill=ControlPaint.Dark(fill,.13f);
        if(!Enabled){ink=Theme.quiet;fill=mode=="tab"||mode=="link"?BackColor:Theme.panel;edge=null;}
        if(Focused&&ShowFocusCues)edge=Theme.amber;
        Theme.Box(g,ClientRectangle,Math.Max(4,Height/5),fill,edge);
        if(active && mode=="tab")using(var b=new SolidBrush(Theme.green))g.FillRectangle(b,1,Height-3,Width-2,3);
        Theme.Draw(g,Text,Font,ink,ClientRectangle,TextFormatFlags.HorizontalCenter);
    }
}

internal class Results:DataGridView {
    readonly DataGridViewCellStyle cell;
    public Results(){
        DoubleBuffered=true;AutoGenerateColumns=false;ReadOnly=true;MultiSelect=false;
        AllowUserToAddRows=AllowUserToDeleteRows=AllowUserToResizeRows=AllowUserToResizeColumns=AllowUserToOrderColumns=false;
        RowHeadersVisible=false;BorderStyle=BorderStyle.None;
        EnableHeadersVisualStyles=false;ColumnHeadersBorderStyle=DataGridViewHeaderBorderStyle.None;
        ColumnHeadersHeightSizeMode=DataGridViewColumnHeadersHeightSizeMode.DisableResizing;
        CellBorderStyle=DataGridViewCellBorderStyle.SingleHorizontal;GridColor=Theme.line;BackgroundColor=Theme.panel;
        SelectionMode=DataGridViewSelectionMode.FullRowSelect;ClipboardCopyMode=DataGridViewClipboardCopyMode.EnableWithoutHeaderText;
        AutoSizeRowsMode=DataGridViewAutoSizeRowsMode.AllCellsExceptHeaders;
        ScrollBars=ScrollBars.Vertical;
        AccessibleName="检测结果。按 Ctrl+C 复制选中项。";
        ColumnHeadersDefaultCellStyle=new DataGridViewCellStyle{BackColor=Theme.row,ForeColor=Theme.hint,
            SelectionBackColor=Theme.row,SelectionForeColor=Theme.hint,Alignment=DataGridViewContentAlignment.MiddleLeft};
        cell=new DataGridViewCellStyle{BackColor=Theme.panel,ForeColor=Theme.text,SelectionBackColor=Theme.C(0x293a31),
            SelectionForeColor=Theme.text,Alignment=DataGridViewContentAlignment.MiddleLeft,WrapMode=DataGridViewTriState.True};
        DefaultCellStyle=cell;
        Columns.Add("component","检查项目");Columns.Add("state","状态");Columns.Add("more","详细信息");
        foreach(DataGridViewColumn c in Columns)c.SortMode=DataGridViewColumnSortMode.NotSortable;
        Columns[2].AutoSizeMode=DataGridViewAutoSizeColumnMode.Fill;
        Columns[2].DefaultCellStyle.ForeColor=Theme.hint;
        DataError+=(s,e)=>{e.ThrowException=false;};
    }
    internal void Metrics(Func<int,int> d,Font normal,Font small,Font emphasis){
        Font=normal;
        ColumnHeadersHeight=d(32);ColumnHeadersDefaultCellStyle.Font=small;
        ColumnHeadersDefaultCellStyle.Padding=new Padding(d(14),0,d(3),0);
        DefaultCellStyle.Padding=new Padding(d(14),d(6),d(8),d(6));
        DefaultCellStyle.Font=normal;
        Columns[1].DefaultCellStyle.Font=emphasis;
        RowTemplate.MinimumHeight=d(32);
    }
    protected override void OnResize(EventArgs e){
        base.OnResize(e);
        if(Columns.Count!=3||ClientSize.Width<150)return;
        Columns[0].Width=(int)(ClientSize.Width*0.204);
        Columns[1].Width=(int)(ClientSize.Width*0.151);
    }
    internal void ShowItems(IEnumerable<Row> items){
        SuspendLayout();
        try {
            Rows.Clear();
            foreach(var r in items) {
                int i=Rows.Add(r.name,r.state,r.detail);
                Rows[i].DefaultCellStyle.Padding=DefaultCellStyle.Padding;
                var c=Rows[i].Cells[1];
                c.Style.ForeColor=Theme.Tone(r.state);c.Style.SelectionForeColor=c.Style.ForeColor;
                Rows[i].Cells[2].ToolTipText=r.detail;
            }
            ClearSelection();CurrentCell=null;
        } finally{ResumeLayout();}
    }
}

internal sealed class Manager:Form {
    const string Product="CC皮肤";
    static readonly Dictionary<string,string> ActionTitle=new Dictionary<string,string>{
        {"check","检测"},{"install","安装或更新"},{"repair","修复"},{"uninstall","卸载"},{"undo","撤销上次变更"}};
    readonly TextBox pathBox=new TextBox(),log=new TextBox(),notice=new TextBox();
    readonly CheckBox voice=new CheckBox();
    readonly Results table=new Results();
    readonly ActionButton browse=new ActionButton("选择目录",""),check=new ActionButton("重新检测",""),
        packBtn=new ActionButton("选择更新包",""),reset=new ActionButton("用随附包","link"),
        install=new ActionButton("安装 / 更新","main"),repair=new ActionButton("修复",""),
        remove=new ActionButton("卸载","remove"),undo=new ActionButton("撤销上次变更",""),
        showStatus=new ActionButton("检测结果","tab"),showLog=new ActionButton("操作记录","tab"),
        copy=new ActionButton("复制记录","link");
    readonly ToolTip tips=new ToolTip{InitialDelay=330,AutoPopDelay=15000};
    readonly Dictionary<string,Font> fonts=new Dictionary<string,Font>();
    readonly Timer timer=new Timer{Interval=1000};
    bool pending,updating,displayLog;
    int seconds;
    string pendingAction="",pack="",message="",detected="";
    Report status;
    Color severity=Theme.hint;
    float factor=1;
    Image avatar;
    Font title,sub,body,bold,small,statusFont,tag;
    static string Clear(string value){return String.IsNullOrWhiteSpace(value)?"":value.Trim();}
    static string Or(string value,string fallback){return Clear(value)==""?fallback:value.Trim();}
    static string VersionOf(string value){
        var v=Clear(value);
        if(v.Length!=0&&Char.IsDigit(v[0]))return "v"+v;
        return v;
    }
    
    int D(int px){return (int)Math.Round(px*factor);}
    Rectangle R(int x,int y,int width,int height){return new Rectangle(D(x),D(y),D(width),D(height));}
    Font F(int sz,bool heavy=false){
        string name=D(sz)+"/"+heavy;
        Font f;
        if(!fonts.TryGetValue(name,out f)){
            f=new Font("Microsoft YaHei UI",Math.Max(10,D(sz)),heavy?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel);
            fonts.Add(name,f);
        }
        return f;
    }
    void MakeReadonly(TextBox box, string name){
        box.ReadOnly=true;box.Multiline=true;box.BorderStyle=BorderStyle.None;box.BackColor=Theme.panel;box.ForeColor=Theme.text;
        box.ScrollBars=ScrollBars.Vertical;box.WordWrap=true;box.AccessibleName=name;box.TabStop=true;
    }
    static string TextPath(string s){return Clear(s).Trim('"').Trim();}
    static void ButtonState(ActionButton b,bool value){b.active=value;b.Invalidate();}
    internal Manager(string[] args) {
        AutoScaleMode=AutoScaleMode.None;
        Text=Product+"管理器";Name="CCSkinManager";StartPosition=FormStartPosition.CenterScreen;
        BackColor=Theme.bg;ForeColor=Theme.text;DoubleBuffered=true;
        SetStyle(ControlStyles.ResizeRedraw,true);
        try{Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);}catch(Exception){}
        var imageFile=Path.Combine(Core.Root,Product+".png");
        try{if(File.Exists(imageFile))using(var img=Image.FromFile(imageFile)){avatar=new Bitmap(img);}}catch(Exception){}
        var screen=Screen.FromPoint(Cursor.Position).WorkingArea;
        float detectedDpi=1;
        using(var g=Graphics.FromHwnd(IntPtr.Zero))detectedDpi=g.DpiX/96f;
        SetScale(detectedDpi,screen);
        ClientSize=new Size(Math.Min(D(922),screen.Width-22),Math.Min(D(730),screen.Height-D(54)));
        pathBox.BorderStyle=BorderStyle.None;pathBox.BackColor=Theme.panel;pathBox.ForeColor=Theme.text;
        pathBox.AccessibleName="基米整合包目录";pathBox.AutoSize=true;pathBox.MaxLength=2000;
        pathBox.ShortcutsEnabled=true;
        voice.AutoSize=false;voice.Text="同时安装日语语音";voice.FlatStyle=FlatStyle.Flat;voice.ForeColor=Theme.text;
        voice.BackColor=Theme.bg;voice.Checked=true;voice.Cursor=Cursors.Hand;
        MakeReadonly(notice,"操作提示");notice.ForeColor=Theme.hint;
        MakeReadonly(log,"操作记录");
        log.MaxLength=0;
        Controls.AddRange(new Control[]{pathBox,browse,check,packBtn,reset,voice,notice,showStatus,showLog,copy,table,log,remove,undo,repair,install});
        for(int i=0;i<Controls.Count;i++)Controls[i].TabIndex=i;
        tips.SetToolTip(voice,"勾选后同时安装或更新日语语音。取消勾选会保留已经装好的声音。");
        tips.SetToolTip(check,"检查所选版本、游戏环境、已装文件、语音和可用的恢复记录。检测不写游戏目录。");
        tips.SetToolTip(browse,"可选择包含 Launcher 的整合包根目录，也可选择 Launcher 下的 App。");
        tips.SetToolTip(packBtn,"选择本地 .ccpack 文件并先检查。管理器不会联网下载更新。");
        tips.SetToolTip(reset,"恢复使用管理器随附的安装包。");
        tips.SetToolTip(remove,"只移除本工具管理的本套资源，包括独立语音。");
        tips.SetToolTip(undo,"读取变更前的备份，恢复到上一次操作前。");
        tips.SetToolTip(repair,"先检测，再按检测结果补全或修复受管文件。");
        tips.SetToolTip(copy,"复制本次会话的操作记录到剪贴板。");
        ApplyFonts();
        pathBox.GotFocus+=(s,e)=>Invalidate();pathBox.LostFocus+=(s,e)=>Invalidate();
        pathBox.TextChanged+=(s,e)=>{if(!updating&&!pending)Stale("目录已更改。按回车或点击「重新检测」。");};
        pathBox.KeyDown+=async(s,e)=>{if(e.KeyCode==Keys.Enter){ e.SuppressKeyPress=true;await Run("check"); }};
        check.Click+=async(s,e)=>await Run("check");
        browse.Click+=async(s,e)=>{
            using(var dlg=new FolderBrowserDialog()){
                dlg.Description="选择基米整合包目录或 Launcher 下的 App 文件夹";
                dlg.ShowNewFolderButton=false;
                if(Directory.Exists(TextPath(pathBox.Text)))dlg.SelectedPath=TextPath(pathBox.Text);
                if(dlg.ShowDialog(this)==DialogResult.OK){pathBox.Text=dlg.SelectedPath;await Run("check");}
            }
        };
        packBtn.Click+=async(s,e)=>{
            using(var dlg=new OpenFileDialog()){
                dlg.Title="选择本机更新包";dlg.Filter="CC皮肤 离线更新包|*.ccpack";
                dlg.Multiselect=false;dlg.CheckFileExists=true;dlg.RestoreDirectory=true;
                if(dlg.ShowDialog(this)==DialogResult.OK)await Pick(dlg.FileName);
            }
        };
        reset.Click+=async(s,e)=>await Pick("");
        voice.CheckedChanged+=async(s,e)=>{if(!updating&&!pending&&TextPath(pathBox.Text)!="")await Run("check");};
        install.Click+=async(s,e)=>await Run("install");
        repair.Click+=async(s,e)=>await Run("repair");
        undo.Click+=async(s,e)=>await Run("undo");
        remove.Click+=async(s,e)=>await Run("uninstall");
        showStatus.Click+=(s,e)=>Switch(false);
        showLog.Click+=(s,e)=>Switch(true);
        copy.Click+=(s,e)=>{
            try{if(log.TextLength>0)Clipboard.SetText(log.Text);copy.Text="已复制";}
            catch(ExternalException){MessageBox.Show(this,"剪贴板正被占用，稍后可重试。",Text);}
        };
        timer.Tick+=(s,e)=>{seconds++;Invalidate();};
        Shown+=async(s,e)=>{
            string dir="",chosen="";
            foreach(string a in args){
                if(a=="--launch-guard")continue;
                if(a.EndsWith(".ccpack",StringComparison.OrdinalIgnoreCase)&&File.Exists(a))chosen=Path.GetFullPath(a);
                else if(Directory.Exists(a)||File.Exists(a))dir=Core.FindApp(a);
            }
            if(dir=="")dir=Core.Guess();
            if(IsDisposed||Disposing)return;
            updating=true;pathBox.Text=dir;updating=false;
            await Pick(chosen);
        };
        FormClosing+=(s,e)=>{
            if(pending&&pendingAction!="check"){
                e.Cancel=true;
                MessageBox.Show(this,"正在处理文件。请等本次操作结束后再关闭窗口。",Text,MessageBoxButtons.OK,MessageBoxIcon.Information);
            }
        };
        AllowDrop=true;DragEnter+=(s,e)=>{if(!pending&&e.Data.GetDataPresent(DataFormats.FileDrop))e.Effect=DragDropEffects.Copy;};
        DragDrop+=async(s,e)=>{
            string[] files=e.Data.GetData(DataFormats.FileDrop) as string[];
            if(pending||files==null||files.Length!=1)return;
            string f=files[0];
            if(File.Exists(f)&&f.EndsWith(".ccpack",StringComparison.OrdinalIgnoreCase)){await Pick(f);return;}
            string loc=Core.FindApp(f);
            if(loc==""){MessageBox.Show(this,"拖入基米整合包目录、游戏启动器，或一个 .ccpack 更新包。",Text);return;}
            pathBox.Text=loc;await Run("check");
        };
        Stale("选择基米目录后将自动检测。");
        Switch(false);Arrange();
    }

    void SetScale(float scale,Rectangle screen){
        factor=Math.Max(.78f,Math.Min(Math.Min((screen.Height-54)/600f,(screen.Width-24)/800f),scale));
        MinimumSize=new Size(Math.Min(screen.Width-18,D(790)+18),Math.Min(screen.Height-8,D(595)+D(40)));
    }
    void ApplyFonts(){
        title=F(30,true);sub=F(15);body=F(14);bold=F(14,true);small=F(13);statusFont=F(20,true);tag=F(15,true);
        Font=body;table.Metrics(D,body,small,bold);
        foreach(Control c in Controls)if(c is ActionButton)c.Font=body;
        install.Font=tag;showStatus.Font=showLog.Font=bold;
        copy.Font=reset.Font=small;log.Font=small;notice.Font=body;pathBox.Font=body;voice.Font=body;
    }
    protected override void Dispose(bool disposing) {
        if(disposing){timer.Dispose();tips.Dispose();if(avatar!=null)avatar.Dispose();}
        base.Dispose(disposing);
        if(disposing)foreach(var f in fonts.Values)f.Dispose();
    }
    protected override void WndProc(ref Message m) {
        if(m.Msg==0x2E0 && IsHandleCreated && !Disposing) {
            var rc=(WindowRect)Marshal.PtrToStructure(m.LParam,typeof(WindowRect));
            var screen=Screen.FromPoint(new Point(rc.left+10,rc.top+10)).WorkingArea;
            SuspendLayout();SetScale((m.WParam.ToInt32()&65535)/96f,screen);ApplyFonts();
            SetBounds(rc.left,rc.top,Math.Min(screen.Width,rc.right-rc.left),Math.Min(screen.Height,rc.bottom-rc.top));
            ResumeLayout();Arrange();Invalidate(true);m.Result=IntPtr.Zero;return;
        }
        base.WndProc(ref m);
    }
    [StructLayout(LayoutKind.Sequential)]
    struct WindowRect { public int left,top,right,bottom; }
    protected override void OnResize(EventArgs e){base.OnResize(e);if(title!=null)Arrange();}
    int W {get{return (int)Math.Round(ClientSize.Width/factor);}}
    int H {get{return (int)Math.Round(ClientSize.Height/factor);}}
    void Arrange(){
        if(voice==null||title==null||IsDisposed)return;
        int w=W,h=H;if(w<410||h<410)return;
        SuspendLayout();
        pathBox.Bounds=R(116,136,w-366,23);
        pathBox.Top=D(147)-pathBox.Height/2;
        browse.Bounds=R(w-226,127,97,40);
        check.Bounds=R(w-121,127,95,40);
        reset.Bounds=R(w-428,177,82,34);
        packBtn.Bounds=R(w-339,177,113,34);
        voice.Bounds=R(w-193,178,170,33);
        notice.Bounds=R(43,236,w-81,45);
        showStatus.Bounds=R(26,303,110,39);
        showLog.Bounds=R(138,303,100,39);
        copy.Bounds=R(w-117,303,91,35);
        table.Bounds=R(26,349,w-52,h-433);
        log.Bounds=R(36,357,w-72,h-449);
        remove.Bounds=R(26,h-62,81,40);
        undo.Bounds=R(117,h-62,145,40);
        install.Bounds=R(w-188,h-62,162,40);
        repair.Bounds=R(w-294,h-62,96,40);
        ResumeLayout();
    }
    protected override void OnPaint(PaintEventArgs e){
        base.OnPaint(e);
        if(title==null)return;
        int w=W,h=H;
        var g=e.Graphics;g.SmoothingMode=SmoothingMode.AntiAlias;g.InterpolationMode=InterpolationMode.HighQualityBicubic;
        using(var brush=new LinearGradientBrush(R(0,0,w,105),Theme.C(0x23392e),Theme.bg,0f))g.FillRectangle(brush,R(0,0,w,105));
        var icon=R(26,15,76,76);
        if(avatar!=null){
            var state=g.Save();
            using(var shape=Theme.Shape(icon,D(17)))g.SetClip(shape);
            g.DrawImage(avatar,icon);
            g.Restore(state);
        }else{
            Theme.Box(g,icon,D(17),Theme.C(0x354c39));
            Theme.Draw(g,"CC",title,Theme.green,icon,TextFormatFlags.HorizontalCenter);
        }
        Theme.Draw(g,Product,title,Theme.text,R(121,17,150,43));
        Theme.Draw(g,"安装管理器",sub,Theme.hint,R(252,24,150,31));
        string info=(status==null?"选择目录以检查安装状态":
            "已装版本  "+Or(VersionOf(status.installedVersion),"—")+"      安装包  "+Or(VersionOf(status.packageVersion),"—"));
        Theme.Draw(g,info,small,Theme.hint,R(123,57,w-400,27));
        string text=pending?(ActionTitle[pendingAction]+"中  "+seconds+" s"):(status==null?"尚未检测":Or(status.status,status.ok?"检测完成":"需要处理"));
        Color tone=pending?Theme.green:status==null?Theme.hint:Theme.Tone(text);
        if(!pending&&status!=null&&!status.ok)tone=Theme.rose;
        Theme.Draw(g,text,statusFont,tone,R(w-315,16,288,41),TextFormatFlags.Right);
        string game=status==null?"":String.Join("   /   ",new[]{Clear(status.gameVersion),Clear(status.slot)}.Where(s=>s!=""));
        Theme.Draw(g,game,small,Theme.hint,R(w-296,57,269,27),TextFormatFlags.Right);
        using (var pen=new Pen(Theme.line)){
            g.DrawLine(pen,0,D(105),Width,D(105));g.DrawLine(pen,0,D(h-74),Width,D(h-74));
            g.DrawLine(pen,D(w-208),D(185),D(w-208),D(202));
        }
        Theme.Draw(g,"基米目录",body,Theme.hint,R(26,127,76,39));
        Theme.Box(g,R(103,127,w-340,40),D(7),Theme.panel,pathBox.Focused?Theme.green:Theme.line);
        Theme.Draw(g,"更新来源",body,Theme.hint,R(26,175,76,38));
        string source=pack==""?"管理器随附包":Path.GetFileName(pack);
        Theme.Draw(g,source,body,Theme.text,R(110,175,w-(pack==""?460:544),38));
        Theme.Box(g,R(26,224,w-52,69),D(9),Theme.panel);
        Theme.Box(g,R(26,237,4,43),D(2),severity);
        if(displayLog)Theme.Box(g,R(26,349,w-52,h-433),D(7),Theme.panel);
        else Theme.Draw(g,"可选中条目，按 Ctrl+C 复制",small,Theme.soft,R(w-362,304,334,35),TextFormatFlags.Right);
        Theme.Draw(g,pending?"处理中，请勿关闭窗口":"更改前请退出游戏和启动器",small,pending?Theme.amber:Theme.soft,
            R(272,h-64,w-576,42),TextFormatFlags.HorizontalCenter);
    }
    void Switch(bool logs){
        displayLog=logs;table.Visible=!logs;log.Visible=copy.Visible=logs;
        ButtonState(showStatus,!logs);ButtonState(showLog,logs);Invalidate();
    }
    void SetMessage(string text,Color color){
        message=text??"";severity=color;
        notice.Text=message;notice.SelectionStart=0;notice.SelectionLength=0;notice.ScrollToCaret();
        notice.ForeColor=color;tips.SetToolTip(notice,message.Length>700?message.Substring(0,700):message);Invalidate();
    }
    void Log(string value) {
        string s=Clear(value);
        if(s=="")return;
        if(log.TextLength>240000)log.Text=log.Text.Substring(log.TextLength-180000);
        log.AppendText(s+Environment.NewLine);
        log.SelectionStart=log.TextLength;log.ScrollToCaret();copy.Text="复制记录";
    }
    void UpdateButtons(){
        bool ready=!pending&&status!=null&&status.ok;
        check.Enabled=voice.Enabled=packBtn.Enabled=browse.Enabled=reset.Enabled=!pending;
        pathBox.ReadOnly=pending;
        reset.Visible=pack!="";
        install.Enabled=ready&&status.canInstall;
        repair.Enabled=ready&&status.canRepair;
        remove.Enabled=ready&&status.canUninstall;
        undo.Enabled=ready&&status.canUndo;
        bool installed=ready && (status.canUninstall || (Clear(status.installedVersion)!="" && status.installedVersion!="—" && status.installedVersion!="未安装"));
        install.Text=installed?(status.canInstall?"更新 / 补装":"已安装"):"一键安装";
        install.AccessibleName=install.Text;
        check.Text=pending&&pendingAction=="check"?"检测中…":"重新检测";
        check.AccessibleName=check.Text;
        Invalidate();
    }
    void Stale(string note) {
        status=null;detected="";
        table.ShowItems(new[]{new Row{name="基米安装目录",state="待检测",detail=note}});
        showStatus.Text="检测结果";
        SetMessage(note,Theme.hint);UpdateButtons();
    }
    void Display(Report r){
        status=r;
        if(!String.IsNullOrWhiteSpace(r.app)&&r.ok){
            updating=true;pathBox.Text=r.app;pathBox.SelectionStart=pathBox.Text.Length;
            pathBox.ScrollToCaret();updating=false;
        }
        detected=TextPath(pathBox.Text);
        var items=(r.items??new Row[0]).Where(t=>t!=null).ToArray();
        table.ShowItems(items.Length>0?items:new[]{new Row{name="检测结果",state=Or(r.status,r.ok?"完成":"失败"),detail=Or(r.message,"详细信息见操作记录。")}});
        showStatus.Text="检测结果"+(items.Length>0?"  "+items.Length.ToString():"");
        SetMessage(Or(r.message,Or(r.status,"请检查操作记录。")),r.ok?Theme.Tone(r.status):Theme.rose);
        UpdateButtons();
    }
    async Task Pick(string file){
        pack=file;
        tips.SetToolTip(packBtn,pack==""?"选择 .ccpack 离线更新包，选定后自动检测。":pack);
        if(TextPath(pathBox.Text)==""){Stale("未定位到基米，请选择包含 Launcher 的整合包目录或拖入启动器。");return;}
        await Run("check");
    }
    bool Ask(string action,string dest){
        string desc;
        switch(action){
        case "uninstall":desc="移除本套受管资源，包括已安装的对应语音。请先在游戏里换回原装和英雄原声。";break;
        case "undo":desc="根据最近一次备份撤销上次变更。若文件已被修改，工具可能停止并保留现状。";break;
        case "repair":desc="核对并修复本套受管文件。";break;
        default:desc="使用当前选定的离线包安装或更新 CC皮肤。";break;
        }
        var lines=new List<string>{desc,"","基米目录  "+dest};
        if(action=="install"||action=="repair"){
            lines.Add("安装包  "+Or(status.packageVersion,"—")+"  ·  "+Or(pack,"随附包"));
            lines.Add(voice.Checked?"同时安装或更新日语语音。":"保留现有语音，不安装新语音。");
        }
        lines.Add("");lines.Add("请确认已退出游戏和启动器（含托盘）。继续执行？");
        return MessageBox.Show(this,String.Join(Environment.NewLine,lines),ActionTitle[action]+" · "+Product,
            MessageBoxButtons.OKCancel,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)==DialogResult.OK;
    }

    async Task Run(string action){
        if(pending)return;
        string dir=TextPath(pathBox.Text);
        if(dir==""){Stale("请先选择包含 Launcher 的基米目录，也可以拖入启动器。");return;}
        if(action!="check"){
            if(status==null||!status.ok||detected!=dir){await Run("check");return;}
            if(!Ask(action,dir))return;
        }
        bool vo=voice.Checked;
        string file=pack;
        pending=true;pendingAction=action;seconds=0;timer.Start();
        UpdateButtons();
        SetMessage(action=="check"?"正在检查安装包、游戏版本和本机文件。":"正在"+ActionTitle[action]+"，通常需要 5～20 秒。请保持游戏和启动器关闭。",Theme.green);
        Log("["+DateTime.Now.ToString("HH:mm:ss")+"]  "+ActionTitle[action]+"  ·  "+dir);
        Log("来源  "+Or(file,"管理器随附包")+"  ·  "+(vo?"包含日语语音":"保留原有语音"));
        try {
            var rep=await Task.Run(()=>Core.Invoke(action,dir,vo,file));
            if(IsDisposed||Disposing)return;
            Log(rep.message);if(rep.logs!=null)foreach(string line in rep.logs)Log(line);
            Log("结果  "+Or(rep.status,rep.ok?"完成":"未完成"));
            if(rep.items!=null)foreach(var row in rep.items)if(row!=null)Log("  "+row.name+"  /  "+row.state+"  "+row.detail);
            if(action!="check"&&rep.ok){
                var post=await Task.Run(()=>Core.Invoke("check",dir,vo,file));
                if(IsDisposed||Disposing)return;
                if(post.logs!=null)foreach(var line in post.logs)Log(line);
                Log("操作后检测  "+post.status+"  "+post.message);
                post.message=Or(rep.message,ActionTitle[action]+"已完成。")+"\r\n"+Or(post.message,post.status);
                rep=post;
            }
            Display(rep);Switch(false);
        }catch(Exception ex){
            if(!IsDisposed&&!Disposing){
                Log(ex.Message);
                Display(new Report{ok=false,status="需要处理",message=ex.Message});Switch(false);
            }
        }finally{
            if(!IsDisposed&&!Disposing){
                pending=false;pendingAction="";timer.Stop();UpdateButtons();
            }
        }
    }
#if OFFSCREEN
    public void Sample(string dest,float scale,string mode) {
        factor=scale;
        MinimumSize=Size.Empty;
        ClientSize=new Size(D(922),D(730));
        ApplyFonts();
        updating=true;pathBox.Text=@"C:\HajimiMod\Launcher\App";updating=false;
        if(mode=="update")pack=@"D:\下载\CC皮肤-本地升级.ccpack";
        var raw=new Report{ok=true,app=pathBox.Text,gameVersion="2.8.2 beta8",installedVersion="1.0.0",packageVersion="1.1.0",
           canRepair=true,canInstall=true,canUndo=true,canUninstall=true,status="待更新",slot="第 7 格 · 7906",message="发现可用离线更新。升级前将保留原有配置和文件备份。",
           items=new[]{new Row{name="游戏版本",state="正常",detail="基米 2.8.2 beta8  ·  衣柜支持 30 个自制位置"},
             new Row{name="高精度外观",state="正常",detail="CC皮肤 · 第 7 格，已核对四个部件"},
             new Row{name="远景外观",state="待更新",detail="可更新远景文件，降低贴图占用"},
             new Row{name="表情",state="缺失",detail="当前没有本套面部形变。更新后可使用 16 个表情。"},
             new Row{name="姿态与物理",state="正常",detail="已登记 10 名英雄的动作"},
             new Row{name="日语语音",state="未安装",detail="已选择同时安装语音"},
             new Row{name="头像",state="正常",detail="未发现冲突"},
             new Row{name="额外检查",state="正常",detail="本机核对结束"}}};
        Display(raw);
        Log("安装包核验完成。\r\n已准备入库。");Switch(mode=="log");Arrange();
        IntPtr hwnd=Handle;foreach(Control c in Controls){var id=c.Handle;}
        PerformLayout();
        using(var bitmap=new Bitmap(ClientSize.Width,ClientSize.Height)){
            using(var canvas=Graphics.FromImage(bitmap)){
                OnPaintBackground(new PaintEventArgs(canvas,ClientRectangle));
                OnPaint(new PaintEventArgs(canvas,ClientRectangle));
                foreach(Control c in Controls){
                    if((c==reset&&pack=="") || (c==table&&displayLog) || ((c==log||c==copy)&&!displayLog))continue;
                    using(var snap=new Bitmap(c.Width,c.Height)){
                        c.DrawToBitmap(snap,c.ClientRectangle);
                        canvas.DrawImageUnscaled(snap,c.Left,c.Top);
                    }
                }
            }
            bitmap.Save(dest,System.Drawing.Imaging.ImageFormat.Png);
        }
    }
#endif
    [STAThread]static void Main(string[] args){
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
#if OFFSCREEN
        if(args.Length==1&&args[0]=="--proof"){
            foreach(var scale in new[]{1.0f,1.5f}){
                using(var f=new Manager(new string[0]))f.Sample(Path.Combine(Core.Root,"layout-"+(int)(100*scale)+".png"),scale,"update");
            }
        }
        if(args.Length==2&&args[0]=="--probe"){
            var r=Core.Invoke("check",args[1],true,"");
            File.WriteAllText(Path.Combine(Core.Root,"probe.json"),new JavaScriptSerializer().Serialize(r),Encoding.UTF8);
        }
#else
        if(args.Any(a=>a=="--launch-guard")){
            string dir="";
            foreach(string a in args){
                if(a!="--launch-guard" && (Directory.Exists(a)||File.Exists(a)))dir=Core.FindApp(a);
            }
            if(dir=="")dir=Core.Guess();
            if(dir!=""){
                try{
                    var rep=Core.Invoke("check",dir,false,"");
                    if(rep!=null && rep.ok && !rep.canRepair && !rep.canInstall && rep.status=="已安装"){
                        string launcher=Path.Combine(dir,"NightreignModLauncher.exe");
                        if(File.Exists(launcher)){
                            Process.Start(new ProcessStartInfo(launcher){WorkingDirectory=dir,UseShellExecute=true});
                            return;
                        }
                    }
                }catch(Exception){}
            }
        }
        Application.Run(new Manager(args));
#endif
    }
}

