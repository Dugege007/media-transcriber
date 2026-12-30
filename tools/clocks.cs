// The helper can either observe SMTC or read the user's two clock rectangles.
// No desktop DC, whole-window image, files, clipboard, injected input or network.
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage.Streams;

internal sealed class Clocks {
    [StructLayout(LayoutKind.Sequential)]
    struct Edges {
        internal int Left, Top, Right, Bottom;
        internal Rectangle Rect { get { return Rectangle.FromLTRB(Left, Top, Right, Bottom); } }
    }
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr w, out int id);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr w);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr w);
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr w, out Edges rect);
    [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr w, ref Point pos);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr w, out Edges rect);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr w, uint cmd);
    [DllImport("user32.dll")] static extern IntPtr GetDCEx(IntPtr w, IntPtr region, uint flags);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr w, IntPtr dc);
    [DllImport("gdi32.dll")] static extern int GetClipBox(IntPtr dc, out Edges rect);
    [DllImport("gdi32.dll")] static extern int IntersectClipRect(IntPtr dc, int l, int t, int r, int b);
    [DllImport("gdi32.dll")] static extern bool BitBlt(IntPtr dest, int x, int y, int width, int height,
                                                       IntPtr src, int left, int top, uint op);

    readonly int pid;
    IntPtr window;
    Rectangle bounds;
    uint dpi;
    Rectangle[] areas;
    OcrEngine engine;
    internal Clocks(int id) { pid = id; }

    bool Geometry(IntPtr w, out Rectangle value) {
        value = Rectangle.Empty;
        int owner;
        Edges e;
        var origin = Point.Empty;
        if (w == IntPtr.Zero || GetWindowThreadProcessId(w, out owner) == 0 || owner != pid ||
                !IsWindowVisible(w) || IsIconic(w) || !GetClientRect(w, out e) ||
                !ClientToScreen(w, ref origin) || e.Right < 160 || e.Bottom < 60) return false;
        value = new Rectangle(origin, e.Rect.Size);
        return true;
    }

    bool Unchanged() {
        Rectangle current;
        return Geometry(window, out current) && current == bounds && dpi == GetDpiForWindow(window);
    }

    bool Clear() {
        if (areas == null || !Unchanged() || GetForegroundWindow() != window) return false;
        // Refuse even partial occlusion. Never substitute the pixels above the selected app.
        var w = GetWindow(window, 3); // GW_HWNDPREV
        for (int n=0; w != IntPtr.Zero; ++n, w=GetWindow(w,3)) {
            if (n > 512) return false;
            if (!IsWindowVisible(w) || IsIconic(w)) continue;
            Edges other;
            if (!GetWindowRect(w, out other)) return false;
            foreach (var a in areas) {
                var screen = a;
                screen.Offset(bounds.Location);
                if (screen.IntersectsWith(other.Rect)) return false;
            }
        }
        return true;
    }

    internal object Select() {
        if (SetThreadDpiAwarenessContext(new IntPtr(-4)) == IntPtr.Zero) return new {error="unavailable"};
        engine = OcrEngine.TryCreateFromUserProfileLanguages();
        if (engine == null) return new {error="unavailable"};
        for (int i=0; i<100; ++i) {
            window = GetForegroundWindow();
            if (Geometry(window, out bounds)) break;
            Thread.Sleep(100);
        }
        if (!Geometry(window, out bounds) || window != GetForegroundWindow()) return new {error="window"};
        dpi = GetDpiForWindow(window);
        if (dpi == 0) return new {error="window"};
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
        using (var picker = new ClockPicker(bounds, Unchanged)) {
            if (picker.ShowDialog() != DialogResult.OK) return new {error="cancelled"};
            areas = picker.Areas;
        }
        // Let the user return to the chosen window after dismissing the overlay.
        for (int i=0; i<30 && Unchanged() && GetForegroundWindow()!=window; ++i) Thread.Sleep(100);
        if (!Clear()) return new {error="window"};
        return new {selected=true};
    }

    internal object Read() {
        if (!Clear()) return new {error="window"};
        string a, b;
        using (var bitmap = Render(areas[0])) a = Digits(engine,bitmap);
        if (!Clear()) return new {error="window"};
        using (var bitmap = Render(areas[1])) b = Digits(engine,bitmap);
        if (!Clear()) return new {error="window"};
        if (a == null || b == null) return new {error="digits"};
        return new {left=a, right=b};
    }

    Bitmap Render(Rectangle area) {
        // Only a non-null, validated client DC. Reject clipped or occluded rectangles.
        // Never send a paint message or a graphics handle to the selected application.
        if (!ClockPicker.Valid(area) || window==IntPtr.Zero || !Clear() ||
                !new Rectangle(Point.Empty,bounds.Size).Contains(area)) throw new InvalidOperationException();
        var src=GetDCEx(window,IntPtr.Zero,0x1a); // cache, clip children and siblings
        if (src==IntPtr.Zero) throw new InvalidOperationException();
        try {
            Edges visible;
            if (IntersectClipRect(src,area.Left,area.Top,area.Right,area.Bottom)<=1 ||
                    GetClipBox(src,out visible)!=2 || visible.Rect!=area || !Clear())
                throw new InvalidOperationException();
            var result = new Bitmap(area.Width, area.Height, PixelFormat.Format32bppRgb);
            try {
                using (var g = Graphics.FromImage(result)) {
                    var dest = g.GetHdc();
                    try {
                        if (!BitBlt(dest,0,0,area.Width,area.Height,src,area.X,area.Y,0xcc0020))
                            throw new InvalidOperationException();
                    } finally { g.ReleaseHdc(dest); }
                }
                if (!Clear()) throw new InvalidOperationException();
                return result;
            } catch { result.Dispose(); throw; }
        } finally { ReleaseDC(window,src); }
    }

    // Validate punctuation independently of language OCR. Losing a colon must never
    // turn "1:00:01" into the plausible but very different "100:01".
    static string Pattern(Bitmap image, float contrast, out int left) {
        left=0;
        var bg=image.GetPixel(0,0).GetBrightness();
        var cols=new bool[image.Width];
        var ink=new bool[image.Width,image.Height];
        int top=image.Height, bottom=-1;
        for (int x=0; x<image.Width; ++x) {
            for (int y=0; y<image.Height; ++y) {
                if (Math.Abs(image.GetPixel(x,y).GetBrightness()-bg)<contrast) continue;
                cols[x]=ink[x,y]=true;
                top=Math.Min(top,y);
                bottom=Math.Max(bottom,y);
            }
        }
        int height=bottom-top+1;
        if (height<7) return null;
        string mask="";
        for (int x=0; x<cols.Length;) {
            if (!cols[x]) {++x;continue;}
            int start=x;
            var rows=new bool[image.Height];
            while (x<cols.Length && cols[x]) {
                for (int y=top;y<=bottom;++y) rows[y]|=ink[x,y];
                ++x;
            }
            int first=bottom,last=top,bands=0,lines=0,width=x-start;
            for (int y=top; y<=bottom; ++y) {
                if (!rows[y]) continue;
                first=Math.Min(first,y);
                last=y;
                ++lines;
                if (y==top || !rows[y-1]) ++bands;
            }
            if (start==0 || x==cols.Length || first==0 || last==image.Height-1) return null;
            if (mask=="" && left==0 && bands==1 && width>=3 && width>=2*lines &&
                    height>=4*lines && first>top && last<bottom) left=x;
            else if (bands==2 && width*2<=height && lines*3<=2*height) mask+=":";
            else if (last-first+1>=.75*height && bands==1 && width<=height) mask+="d";
            else return null;
        }
        return Regex.IsMatch(mask,@"^d{1,3}:dd(:dd)?$") ? mask : null;
    }

    internal static string Digits(OcrEngine engine, Bitmap original) {
        int left=0;
        string mask=null;
        foreach (float contrast in new float[]{.45f,.30f,.6f}) {
            mask=Pattern(original,contrast,out left);
            if (mask!=null) break;
        }
        if (mask==null) return null;
        string agreed=null;
        foreach (int scale in new int[]{3,2,4}) {
            string text=Recognize(engine, original, left, scale);
            if (text==null) continue;
            string candidate=left>0 ? "-" : "";
            int i=0;
            foreach (char symbol in mask) {
                if (symbol==':') {
                    if (i<text.Length && ":：．.，,".IndexOf(text[i])>=0) ++i;
                    candidate+=":";
                } else if (i<text.Length && text[i]>='0' && text[i]<='9') {
                    candidate+=text[i++];
                } else { i=-1;break; }
            }
            if (i!=text.Length) continue;
            if (!Regex.IsMatch(candidate,@"^-?([0-9]{1,3}:)?[0-9]{1,3}:[0-5][0-9]$") ||
                    agreed!=null && candidate!=agreed) return null;
            agreed=candidate;
        }
        return agreed;
    }

    static string Recognize(OcrEngine engine, Bitmap original, int left, int scale) {
        // Upscale a single small rectangle. No recognition text except a clock may leave here.
        int w=(original.Width-left)*scale, h=original.Height*scale;
        using (var bmp = new Bitmap(w,h,PixelFormat.Format32bppArgb))
        using (var writer = new DataWriter()) {
            using (var g = Graphics.FromImage(bmp)) {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.DrawImage(original,new Rectangle(0,0,w,h),left,0,original.Width-left,original.Height,
                            GraphicsUnit.Pixel);
            }
            var pixels = new byte[w*h*4];
            var data = bmp.LockBits(new Rectangle(0,0,w,h),ImageLockMode.ReadOnly,PixelFormat.Format32bppArgb);
            try {
                if (data.Stride != 4*w) throw new InvalidOperationException();
                Marshal.Copy(data.Scan0,pixels,0,pixels.Length);
                writer.WriteBytes(pixels);
            } finally {
                bmp.UnlockBits(data);
                Array.Clear(pixels,0,pixels.Length);
            }
            using (var image = SoftwareBitmap.CreateCopyFromBuffer(writer.DetachBuffer(),
                    BitmapPixelFormat.Bgra8, w,h, BitmapAlphaMode.Ignore)) {
                var result=engine.RecognizeAsync(image).AsTask().GetAwaiter().GetResult();
                if (result.Lines.Count != 1) return null;
                return Regex.Replace(result.Text,@"\s+","");
            }
        }
    }
}

// A translucent input surface, not a screenshot. It closes on Escape or loss of focus.
internal sealed class ClockPicker : Form {
    internal readonly Rectangle[] Areas = new Rectangle[2];
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    Point? start;
    Rectangle candidate;
    int count;
    internal ClockPicker(Rectangle bounds, Func<bool> sameWindow) {
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        ShowInTaskbar = false;
        DoubleBuffered = true;
        BackColor = Color.FromArgb(10,35,62);
        Opacity = .42;
        Bounds = bounds;
        Cursor = Cursors.Cross;
        timer.Interval = 150;
        int ticks = 0;
        timer.Tick += (s,e) => {
            if (!sameWindow() || Bounds != bounds || ++ticks > 240) DialogResult = DialogResult.Cancel;
        };
        Shown += (s,e) => timer.Start();
        Deactivate += (s,e) => { if (DialogResult == DialogResult.None) DialogResult = DialogResult.Cancel; };
        KeyDown += (s,e) => { if (e.KeyCode == Keys.Escape) DialogResult = DialogResult.Cancel; };
    }

    protected override void Dispose(bool disposing) {
        if (disposing) timer.Dispose();
        base.Dispose(disposing);
    }

    internal static bool Valid(Rectangle r) {
        return r.Width>=24 && r.Height>=12 && r.Width<=240 && r.Height<=80 && r.X>=0 && r.Y>=0;
    }
    protected override void OnMouseDown(MouseEventArgs e) {
        if (e.Button == MouseButtons.Left && count < 2) {
            start=e.Location;
            Capture=true;
        }
    }
    protected override void OnMouseMove(MouseEventArgs e) {
        if (!start.HasValue) return;
        var p=start.Value;
        candidate=Rectangle.FromLTRB(Math.Min(p.X,e.X),Math.Min(p.Y,e.Y),
                                      Math.Max(p.X,e.X),Math.Max(p.Y,e.Y));
        Invalidate();
    }
    protected override void OnMouseUp(MouseEventArgs e) {
        if (!start.HasValue) return;
        OnMouseMove(e);
        Capture=false;
        start=null;
        if (Valid(candidate) && ClientRectangle.Contains(candidate) &&
            (count==0 || !candidate.IntersectsWith(Areas[0]))) {
            Areas[count++]=candidate;
            if (count==2) DialogResult=DialogResult.OK;
        }
        candidate=Rectangle.Empty;
        Invalidate();
    }
    protected override void OnPaint(PaintEventArgs e) {
        using (var pen = new Pen(Color.Aqua,3))
        using (var font = new Font(SystemFonts.MessageBoxFont.FontFamily,14)) {
            for (int i=0;i<count;++i) e.Graphics.DrawRectangle(pen,Areas[i]);
            if (start.HasValue) {
                if (!Valid(candidate)) pen.Color=Color.OrangeRed;
                e.Graphics.DrawRectangle(pen,candidate);
            }
            var msg = count==0 ? "1 / 2　拖框选取当前时间" : "2 / 2　拖框选取总长或剩余时间";
            e.Graphics.DrawString(msg+"　·　Esc 取消\n仅框数字，最大 240 × 80 像素",
                                  font,Brushes.White,new RectangleF(8,8,ClientSize.Width-12,100));
        }
    }
}
