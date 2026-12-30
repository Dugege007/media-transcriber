// Windows user-level setup and interactive maintenance. No elevation or silent removal.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Map = System.Collections.Generic.Dictionary<string, object>;

class Wizard : Form {
    static readonly string Package = "@@PAYLOAD@@";
    const string NameOfApp = "音视频转写助手";
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static string Work, Original;
    static readonly Dictionary<string, string> Approved = new Dictionary<string, string>();
    static readonly List<string> StagedFiles = new List<string>();
    static string Hash(Stream stream) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }
    static string Member(string root, string rel) {
        if (rel.Split('/').Any(s => s == "" || s == "." || s == ".." || s.EndsWith(".") ||
                s.EndsWith(" ") || s.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0))
            throw new IOException("包内路径无效");
        return Path.Combine(root, rel.Replace('/', '\\'));
    }
    static void Extract(string dest) {
        using (var data = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload")) {
            if (data == null || Hash(data) != Package) throw new IOException("安装包校验失败，请重新获取完整安装包");
            data.Position = 0;
            using (var zip = new ZipArchive(data, ZipArchiveMode.Read)) {
                foreach (var entry in zip.Entries) {
                    var rel = entry.FullName.Split(new[]{'/'}, 2);
                    if (rel.Length != 2 || !rel[0].StartsWith("media-transcriber-")) throw new IOException("运行包格式错误");
                    string target = Member(dest, rel[1]);
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    entry.ExtractToFile(target);
                    StagedFiles.Add(target);
                }
            }
        }
    }
    static void Verify(string source, string copy) {
        string manifest = Path.Combine(source, "SHA256.json");
        var files = Json.Deserialize<Dictionary<string,string>>(File.ReadAllText(manifest));
        foreach (var pair in files) {
            string path = Member(source, pair.Key);
            using (var stream = File.OpenRead(path)) {
                if (Hash(stream) != pair.Value) throw new IOException("文件校验失败，请核对 " + pair.Key);
                if (copy == null) continue;
                string dest = Member(copy, pair.Key);
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                stream.Position = 0;
                using (var output = new FileStream(dest, FileMode.CreateNew, FileAccess.Write)) stream.CopyTo(output);
                StagedFiles.Add(dest);
            }
        }
        if (copy != null) {
            string target = Path.Combine(copy, "SHA256.json");
            File.Copy(manifest, target);
            StagedFiles.Add(target);
        }
    }
    // Only remove the generated, random, private staging directory. Never a chosen path.
    static void ReleaseStage(string path) {
        if (path == null || !System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(path), "^mt-wizard-[a-f0-9]{32}$") ||
            Path.GetDirectoryName(path) != Path.GetTempPath().TrimEnd('\\')) return;
        try {
            var folders = new HashSet<string>();
            foreach (string file in StagedFiles) {
                string parent = Path.GetDirectoryName(file);
                while (parent != path) {
                    if (parent == null || (File.GetAttributes(parent) & FileAttributes.ReparsePoint) != 0) return;
                    folders.Add(parent);
                    parent = Path.GetDirectoryName(parent);
                }
                if (file != Application.ExecutablePath && File.Exists(file)) File.Delete(file);
            }
            foreach (string dir in folders.OrderByDescending(x => x.Length))
                if (!Directory.EnumerateFileSystemEntries(dir).Any()) Directory.Delete(dir);
            if (!Directory.EnumerateFileSystemEntries(path).Any()) Directory.Delete(path);
        } catch (IOException) {} catch (UnauthorizedAccessException) {}
    }
    [STAThread]
    static int Main(string[] args) {
        bool check = args.Length == 1 && args[0] == "--verify";
        string cleanup = null;
        try {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string here = Path.GetDirectoryName(Application.ExecutablePath);
            if (Package != "" || (args.Length == 0 && !check)) {
                cleanup = Work = Path.Combine(Path.GetTempPath(), "mt-wizard-" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(Work);
                if (Package != "") {
                    Extract(Work);
                    Verify(Work, null);
                } else {
                    Verify(here, Work);
                    var start = new ProcessStartInfo(Path.Combine(Work, Path.GetFileName(Application.ExecutablePath)),
                        "--manage \"" + here + "\"") { UseShellExecute = false, WorkingDirectory = Work };
                    Process.Start(start);
                    cleanup = null;
                    return 0;
                }
            } else if (check) {
                Verify(here, null);
                return 0;
            } else if (args.Length == 2 && args[0] == "--manage" &&
                       System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(here), "^mt-wizard-[a-f0-9]{32}$") &&
                       Path.GetDirectoryName(here) == Path.GetTempPath().TrimEnd('\\')) {
                Work = cleanup = here;
                Original = Path.GetFullPath(args[1]);
                Verify(here, null);
                string manifest = Path.Combine(here,"SHA256.json");
                foreach (var rel in Json.Deserialize<Dictionary<string,string>>(File.ReadAllText(manifest)).Keys)
                    StagedFiles.Add(Member(here, rel));
                StagedFiles.Add(manifest);
            } else {
                throw new IOException("请双击维护工具。维护和清理必须交互确认。");
            }
            if (!check) Application.Run(new Wizard());
            return 0;
        } catch (Exception ex) {
            if (!check) MessageBox.Show(ex.Message, NameOfApp, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 2;
        } finally { ReleaseStage(cleanup); }
    }
    static Map Run(object request) {
        var si = new ProcessStartInfo(Path.Combine(Work, "runtime", "python.exe"),
            "-I -B -X utf8 \"" + Path.Combine(Work, "app", "maintenance.py") + "\"") {
            WorkingDirectory = Work, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            StandardOutputEncoding = Encoding.UTF8
        };
        using (var p = Process.Start(si)) {
            Action<string> send = line => {
                var data = Encoding.UTF8.GetBytes(line + "\n");
                p.StandardInput.BaseStream.Write(data, 0, data.Length);
                p.StandardInput.BaseStream.Flush();
            };
            send(Json.Serialize(request));
            for (;;) {
                string line = p.StandardOutput.ReadLine();
                if (line == null) throw new IOException("无法运行维护助手，请核对运行包或关闭占用后再试");
                var result = Json.Deserialize<Map>(line);
                if (result.ContainsKey("recycle")) {
                    var item = (Map)result["recycle"];
                    string path;
                    bool approved = Approved.TryGetValue((string)item["key"], out path) && path == (string)item["path"];
                    send(approved && Recycle.Move(path) ? "OK" : "STOP");
                    continue;
                }
                p.WaitForExit();
                if (result.ContainsKey("error")) throw new IOException((string)result["error"]);
                return result;
            }
        }
    }
    readonly TableLayoutPanel panel = new TableLayoutPanel {
        Dock = DockStyle.Fill, AutoScroll = true, Padding = new Padding(24,16,24,16), ColumnCount = 1
    };
    readonly Color ink = Color.FromArgb(24,55,51);
    readonly Color accent = Color.FromArgb(16,107,92);
    Wizard() {
        Text = NameOfApp + (Package == "" ? " · 维护与卸载" : " · 安装");
        Font = new Font("Microsoft YaHei UI", 10);
        ForeColor = ink;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;
        ClientSize = new Size(740, Package == "" ? 730 : 580);
        MinimumSize = new Size(610, 460);
        panel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        Controls.Add(panel);
        if (Package == "") Manage(); else Install();
    }
    void Add(Control c) {
        panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        panel.Controls.Add(c,0,panel.RowCount++);
    }
    void LabelText(string label, bool title=false) {
        Add(new Label {Text=label, AutoSize=true, MaximumSize=new Size(650,0), UseMnemonic=false,
            ForeColor=title?accent:ink, Font=title?new Font(Font.FontFamily,16,FontStyle.Bold):Font,
            Margin=new Padding(3,6,3,6)});
    }
    Button ActionButton(string label, Action click, bool main = false) {
        var button = new Button { Text=label, AutoSize=true, Padding=new Padding(10,4,10,4),
            FlatStyle=FlatStyle.Flat, BackColor=main?accent:Color.White, ForeColor=main?Color.White:accent };
        button.Click += delegate {
            try { button.Enabled=false; UseWaitCursor=true; click(); }
            catch (Exception ex) { MessageBox.Show(this, ex.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning); }
            finally { button.Enabled=true; UseWaitCursor=false; }
        };
        return button;
    }
    void Buttons(params Control[] buttons) {
        var line = new FlowLayoutPanel { AutoSize=true, Dock=DockStyle.Fill, FlowDirection=FlowDirection.RightToLeft };
        line.Controls.AddRange(buttons);
        Add(line);
    }
    TextBox Folder(string title, string path) {
        LabelText(title);
        var field = new TextBox { Text=path, Dock=DockStyle.Fill, Anchor=AnchorStyles.Left|AnchorStyles.Right };
        var row = new TableLayoutPanel { AutoSize=true, Dock=DockStyle.Fill, ColumnCount=2 };
        row.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        row.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        row.Controls.Add(field,0,0);
        row.Controls.Add(ActionButton("浏览…",delegate {
            using (var picker = new FolderBrowserDialog { Description=title, SelectedPath=field.Text })
                if (picker.ShowDialog(this)==DialogResult.OK) field.Text=picker.SelectedPath;
        }),1,0);
        Add(row);
        return field;
    }
    bool Ask(string msg) {
        return MessageBox.Show(this, msg, Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question,
            MessageBoxDefaultButton.Button2) == DialogResult.Yes;
    }
    void Install() {
        var defaults = Run(new {op="defaults"});
        bool existing = (string)defaults["previous"] != "";
        LabelText(NameOfApp + "   " + defaults["version"], true);
        LabelText(existing ? "检测到已安装版本 " + defaults["previous"] + "。修复或更新前请先退出工作台。" :
            "仅为当前用户安装，已含 Python。模型可在启动后按需下载。");
        TextBox root=Folder("程序位置 · 新安装请选择专用空目录", (string)defaults["root"]);
        TextBox state=Folder("组件、模型与个人设置", (string)defaults["state"]);
        TextBox home=Folder("音视频转写库 · 原有资料保持原位", (string)defaults["home"]);
        var desktop = new CheckBox { Text="创建桌面快捷方式", AutoSize=true, Checked=true };
        var menu = new CheckBox { Text="添加到开始菜单", AutoSize=true, Checked=true };
        Add(desktop);
        Add(menu);
        string envHome = Environment.GetEnvironmentVariable("VIDEO_LEARNING_HOME");
        if (!String.IsNullOrEmpty(envHome))
            LabelText("当前 VIDEO_LEARNING_HOME 会优先打开 " + envHome + "。更换库前请先核对环境设置。");
        Buttons(ActionButton(existing?"修复或更新":"安装",delegate {
            if (!Ask("程序将安装到\n" + root.Text + "\n\n组件与设置\n" + state.Text +
                    "\n\n音视频转写库\n" + home.Text +
                    (existing ? "\n\n将用安装包替换清单内的程序文件，包括损坏或改动过的文件。原程序目录会另行保留。" : "") +
                    "\n\n确认继续？")) return;
            var folders = new List<string>();
            if (desktop.Checked) folders.Add(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory));
            if (menu.Checked) folders.Add(Environment.GetFolderPath(Environment.SpecialFolder.Programs));
            var result = Run(new {op="install", root=root.Text, state=state.Text, home=home.Text, folders=folders});
            if (Ask(result["message"] + "\n\n立即打开工作台？")) {
                Process.Start(new ProcessStartInfo(Path.Combine(root.Text,"runtime","pythonw.exe"),
                    "-I -B -X utf8 \"" + Path.Combine(root.Text,"app","studio.py") + "\" --isolated open")
                    {WorkingDirectory=root.Text, UseShellExecute=false});
            }
            Close();
        },true),ActionButton("取消",Close));
    }
    void Manage() {
        var plan=Run(new {op="preview", root=Original});
        var items=((IEnumerable)plan["actions"]).Cast<Map>().ToList();
        var labels = new[] {"程序和当前实例入口", "工具与组件", "模型与说话人组件", "会话缓存",
                            "个人设置和本机 API Key", "本工具登记的 AI 连接", "音视频转写库及全部资料"};
        var groups = new[] {"app","tools","models","cache","settings","integrations","library"};
        LabelText("选择要移除的内容",true);
        LabelText("程序　" + Original + "\n设置　" + plan["state"] + "\n资料　" + plan["home"]);
        var choices=new CheckedListBox { Dock=DockStyle.Fill, Height=210, CheckOnClick=true,
            HorizontalScrollbar=true, BorderStyle=BorderStyle.FixedSingle };
        var actions=new List<List<Map>>();
        for (int i=0;i<groups.Length;i++) {
            var set=items.Where(a => (string)a["group"]==groups[i]).ToList();
            if (groups[i]=="tools" || groups[i]=="models") {
                foreach (var row in set) {
                    actions.Add(new List<Map>{row});
                    choices.Items.Add(labels[i]+" · "+row["name"]+"  "+SizeOf(row), true);
                }
                if (set.Count>0) continue;
            }
            actions.Add(set);
            choices.Items.Add(labels[i]+(set.Count==0?"  （无可移除项）":"  · "+set.Count+" 项"),i<6);
        }
        Add(choices);
        var details = items.Select(a => a["name"]+" · "+a["count"]+" 个文件 · "+SizeOf(a)+"\r\n"+a["path"]);
        Add(new TextBox { Multiline=true, Height=146, Dock=DockStyle.Fill, ReadOnly=true,
            ScrollBars=ScrollBars.Vertical, Text=String.Join("\r\n",details.Concat(((IEnumerable)plan["keep"]).Cast<string>())) });
        LabelText("默认保留资料库。清理服务后需重新配置密钥。卸载前须移除或先撤销生效的 MCP 授权。无法回收则停止。");
        Buttons(ActionButton("预览并确认",delegate {
            var chosen = choices.CheckedIndices.Cast<int>().SelectMany(i=>actions[i]).ToList();
            if (chosen.Count==0) throw new IOException("请勾选有可移除内容的项目。");
            string summary=String.Join("\n",chosen.Select(a=>a["name"]+" · "+SizeOf(a)+"\n"+a["path"]));
            if (!Ask("将以下内容移入回收站，确认后才会执行。\n\n" + summary)) return;
            string confirm="";
            var library = chosen.FirstOrDefault(a => (string)a["group"]=="library");
            if (library!=null) {
                using (var prompt = new Form {Text="再次确认资料库",Font=Font, ClientSize=new Size(580,210),
                    StartPosition=FormStartPosition.CenterParent, MinimizeBox=false, MaximizeBox=false}) {
                    var input=new TextBox {Left=15,Top=135,Width=550};
                    prompt.Controls.Add(new Label {Left=15,Top=10,Width=550,Height=120, UseMnemonic=false,
                        Text=library["name"]+"\n"+plan["home"]+"\n可能丢失所有稿件、声音与笔记，请先核对。输入资料库文件夹名称确认。"});
                    prompt.Controls.Add(input);
                    prompt.Controls.Add(new Button {Left=460,Top=172,Width=108,Height=30,Text="确认",DialogResult=DialogResult.OK});
                    if (prompt.ShowDialog(this)!=DialogResult.OK) return;
                    confirm=input.Text;
                }
            }
            Approved.Clear();
            foreach (var item in chosen) Approved[(string)item["key"]]=(string)item["path"];
            var response=Run(new {op="remove",root=Original,key=plan["key"],confirmation=confirm,selected=Approved.Keys.ToArray()});
            MessageBox.Show(this,(string)response["message"],Text);
            Close();
        },true), ActionButton("全选附属项",delegate {
            for (int i=0;i<actions.Count;i++) choices.SetItemChecked(i, i<actions.Count-1);
        }), ActionButton("取消",Close));
    }
    static string SizeOf(Map item) {
        return (Convert.ToDouble(item["size"])/1048576).ToString("0.##")+" MB";
    }
}

// IFileOperation avoids recursive deletion code. Abort before any operation
// which the shell does not mark as recyclable (including a permanent retry).
[ComImport, Guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface FileOperation {
    void Advise(); void Unadvise();
    void SetOperationFlags(uint flags);
    void SetProgressMessage(); void SetProgressDialog(); void SetProperties(); void SetOwnerWindow();
    void ApplyPropertiesToItem(); void ApplyPropertiesToItems(); void RenameItem(); void RenameItems();
    void MoveItem(); void MoveItems(); void CopyItem(); void CopyItems();
    void DeleteItem(IntPtr item, [MarshalAs(UnmanagedType.Interface)] Progress sink);
    void DeleteItems(); void NewItem(); void PerformOperations();
    void GetAnyOperationsAborted([MarshalAs(UnmanagedType.Bool)] out bool aborted);
}

[ComVisible(true), Guid("04b0f1a7-9490-44bc-96e1-4296a31252e2"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface Progress {
    void StartOperations(); void FinishOperations(int hr);
    void PreRenameItem(uint flags, IntPtr item, IntPtr name);
    void PostRenameItem(uint flags, IntPtr item, IntPtr name, int hr, IntPtr created);
    void PreMoveItem(uint flags, IntPtr item, IntPtr folder, IntPtr name);
    void PostMoveItem(uint flags, IntPtr item, IntPtr folder, IntPtr name, int hr, IntPtr created);
    void PreCopyItem(uint flags, IntPtr item, IntPtr folder, IntPtr name);
    void PostCopyItem(uint flags, IntPtr item, IntPtr folder, IntPtr name, int hr, IntPtr created);
    [PreserveSig] int PreDeleteItem(uint flags, IntPtr item);
    void PostDeleteItem(uint flags, IntPtr item, int hr, IntPtr created);
    void PreNewItem(uint flags, IntPtr folder, IntPtr name);
    void PostNewItem(uint flags, IntPtr folder, IntPtr name, IntPtr template, uint attributes, int hr, IntPtr created);
    void UpdateProgress(uint total, uint done); void ResetTimer(); void PauseTimer(); void ResumeTimer();
}

[ComVisible(true), ClassInterface(ClassInterfaceType.None)]
public sealed class Recycle : Progress {
    bool done;
    [DllImport("shell32.dll", CharSet=CharSet.Unicode, ExactSpelling=true, PreserveSig=false)]
    static extern void SHCreateItemFromParsingName(string name, IntPtr context, ref Guid iid, out IntPtr item);
    public static bool Move(string path) {
        var iid = new Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe");
        IntPtr item = IntPtr.Zero;
        FileOperation operation = null;
        try {
            SHCreateItemFromParsingName(path, IntPtr.Zero, ref iid, out item);
            var clsid = new Guid("3ad05575-8857-4850-9277-11b85bdb8e09");
            operation = (FileOperation)Activator.CreateInstance(Type.GetTypeFromCLSID(clsid));
            // FOFX_RECYCLEONDELETE, FOFX_EARLYFAILURE, FOF_NOERRORUI, FOF_WANTNUKEWARNING, FOF_ALLOWUNDO.
            operation.SetOperationFlags(0x00080000 | 0x00100000 | 0x400 | 0x4000 | 0x40);
            var sink = new Recycle();
            operation.DeleteItem(item,sink);
            operation.PerformOperations();
            bool aborted;
            operation.GetAnyOperationsAborted(out aborted);
            return sink.done && !aborted && !Directory.Exists(path) && !File.Exists(path);
        } catch (COMException) { return false; }
        finally {
            if (item != IntPtr.Zero) Marshal.Release(item);
            if (operation != null) Marshal.FinalReleaseComObject(operation);
        }
    }
    public int PreDeleteItem(uint f, IntPtr item) {
        return (f & 0x80) != 0 ? 0 : unchecked((int)0x80004004);
    }
    public void PostDeleteItem(uint f, IntPtr item, int hr, IntPtr created) {
        done = hr == 0 && created != IntPtr.Zero;
    }
    public void StartOperations() {} public void FinishOperations(int hr) {}
    public void PreRenameItem(uint f, IntPtr i, IntPtr n) {}
    public void PostRenameItem(uint f, IntPtr i, IntPtr n, int h, IntPtr c) {}
    public void PreMoveItem(uint f, IntPtr i, IntPtr d, IntPtr n) {}
    public void PostMoveItem(uint f, IntPtr i, IntPtr d, IntPtr n, int h, IntPtr c) {}
    public void PreCopyItem(uint f, IntPtr i, IntPtr d, IntPtr n) {}
    public void PostCopyItem(uint f, IntPtr i, IntPtr d, IntPtr n, int h, IntPtr c) {}
    public void PreNewItem(uint f, IntPtr d, IntPtr n) {}
    public void PostNewItem(uint f, IntPtr d, IntPtr n, IntPtr t, uint a, int h, IntPtr c) {}
    public void UpdateProgress(uint total, uint done) {}
    public void ResetTimer() {} public void PauseTimer() {} public void ResumeTimer() {}
}
