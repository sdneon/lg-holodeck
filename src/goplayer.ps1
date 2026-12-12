# Holo player: plays a packed Holodeck slideshow full-screen on a Looking Glass (Go or Portrait, per
# show.txt) plugged in as a display. Needs only Windows (PowerShell 5.1 + .NET Framework): no Python, no models.
#   Play.bat                    the show, no other window
#   Play.bat -Panel             also a small control panel on the main screen
# The device's own buttons work too (Next / Play-Pause / Previous).
# Keys from anywhere (global): Ctrl+Alt + Right/Left next/previous, Space pause/play, Up/Down faster/slower,
#   S sway off/subtle/gentle/strong, C control panel, Q quit. With the show window focused: the same without Ctrl+Alt, Esc quits.
param([switch]$Panel)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace HoloGo {
public class Show : Form {
    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h, int id, uint mods, uint vk);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h, int id);
    [DllImport("shcore.dll")] static extern int SetProcessDpiAwareness(int v);
    [DllImport("user32.dll")] static extern IntPtr SetCursor(IntPtr c);
    [StructLayout(LayoutKind.Sequential)] struct RAWINPUTDEVICE { public ushort Page, Usage; public uint Flags; public IntPtr Target; }
    [StructLayout(LayoutKind.Sequential)] struct RAWINPUTHEADER { public uint Type, Size; public IntPtr Device, WParam; }
    [DllImport("user32.dll")] static extern bool RegisterRawInputDevices(RAWINPUTDEVICE[] d, uint n, uint size);
    [DllImport("user32.dll")] static extern uint GetRawInputData(IntPtr h, uint cmd, byte[] data, ref uint size, uint hdr);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint GetRawInputDeviceInfo(IntPtr d, uint cmd, System.Text.StringBuilder name, ref uint size);
    const int WM_HOTKEY = 0x0312, WM_INPUT = 0x00FF;

    int GoButton(IntPtr lp) {          // the Go's own Next / Play-Pause / Previous (HID consumer page), not other media keys
        uint hs = (uint)Marshal.SizeOf(typeof(RAWINPUTHEADER)), size = 0;
        GetRawInputData(lp, 0x10000003, null, ref size, hs);
        var buf = new byte[size];
        if (GetRawInputData(lp, 0x10000003, buf, ref size, hs) != size || BitConverter.ToUInt32(buf, 0) != 2) return 0;
        IntPtr dev = IntPtr.Size == 8 ? (IntPtr)BitConverter.ToInt64(buf, 8) : (IntPtr)BitConverter.ToInt32(buf, 8);
        uint n = 512; var name = new System.Text.StringBuilder(512);
        GetRawInputDeviceInfo(dev, 0x20000007, name, ref n);
        if (name.ToString().ToUpperInvariant().IndexOf("VID_05DF&PID_16C0") < 0) return 0;
        int off = (int)hs + 8;
        if (buf.Length < off + 3) return 0;
        int usage = buf[off + 1] | (buf[off + 2] << 8);    // report: id, usage (16 bit); 0 = released
        return usage == 0xB5 ? 1 : usage == 0xB6 ? 2 : usage == 0xCD ? 3 : 0;
    }
    const uint MOD_ALT = 1, MOD_CONTROL = 2, MOD_NOREPEAT = 0x4000;

    internal string Dev = "Go";        // show.txt device= (Go | Portrait); older packs have none
    string dir; int W, H; double interval = 10, speed = 1, pxPerCone = 6;
    List<string> files = new List<string>(); List<double> secs = new List<double>();
    int index; bool playing = true; DateTime shownAt = DateTime.Now;
    string[] swayNames = { "off", "subtle", "gentle", "strong" }; double[] swayCone = { 0, 0.1, 0.2, 0.3 }; int sway;
    Bitmap cur; Bitmap[] blends; int blendFor = -1; readonly object gate = new object();
    Dictionary<int, Bitmap> cache = new Dictionary<int, Bitmap>();
    int dx; Bitmap drawn; DateTime swayT0 = DateTime.Now;
    string note; DateTime noteUntil;
    System.Windows.Forms.Timer tick; internal Ctl panel;

    public static string Test(string dir) {        // windowed on the main screen; clicks every control, returns exceptions
        var log = new System.Text.StringBuilder();
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException += delegate(object o, ThreadExceptionEventArgs e) { log.AppendLine(e.Exception.ToString()); };
        var s = new Show(dir, true);
        var steps = new int[] { 0, 3, 4, 5, 6, 1, 2, 3, 6, 6, 7, 7, 9 };
        int k = 0;
        var t = new System.Windows.Forms.Timer(); t.Interval = 400;
        t.Tick += delegate {
            if (k == steps.Length) { k++; if (s.panel == null || s.panel.IsDisposed) s.TogglePanel(); s.panel.Close(); return; }   // the panel's X
            if (k > steps.Length) { t.Stop(); log.AppendLine("panel X did NOT close the show"); s.Close(); return; }
            int a = steps[k++];
            try {
                if (a == 0) s.TogglePanel();
                else if (a == 9) log.AppendLine("status: " + s.Status());
                else { if (s.panel == null || s.panel.IsDisposed) s.TogglePanel(); foreach (Control c in s.panel.Controls[0].Controls) { var b = c as Button; if (b != null && (int)b.Tag == a) { b.PerformClick(); break; } } }
            } catch (Exception e) { log.AppendLine("step " + a + ": " + e); }
            s.Refresh();
        };
        s.Shown += delegate { t.Start(); };
        Application.Run(s);
        return log.Length > 0 ? log.ToString() : "no exceptions";
    }

    public static void Run(string dir, bool withPanel) {        try { SetProcessDpiAwareness(2); } catch (Exception) { }     // physical pixels: 1:1 really is 1:1
        Application.EnableVisualStyles();
        var s = new Show(dir);
        if (s.W == 0) return;
        if (withPanel) s.Load += delegate { s.TogglePanel(); };
        Application.Run(s);
    }

    bool test;
    Show(string dir, bool test = false) {
        this.test = test;
        this.dir = dir;
        foreach (var raw in File.ReadAllLines(Path.Combine(dir, "show.txt"))) {
            var line = raw.Trim(); int eq = line.IndexOf('=');
            if (line.Length == 0 || line[0] == '#' || eq < 0) continue;
            string k = line.Substring(0, eq), v = line.Substring(eq + 1);
            var inv = System.Globalization.CultureInfo.InvariantCulture;
            if (k == "width") W = int.Parse(v); else if (k == "height") H = int.Parse(v);
            else if (k == "device" && v.Trim().Length > 0) Dev = v.Trim();
            else if (k == "interval") interval = double.Parse(v, inv);
            else if (k == "pxPerCone") pxPerCone = double.Parse(v, inv);
            else if (k == "sway") sway = Math.Max(0, Array.IndexOf(swayNames, v));
            else if (k == "slide") { var p = v.Split('|'); files.Add(p[0]); secs.Add(p.Length > 1 && p[1].Length > 0 ? double.Parse(p[1], inv) : 0); }
        }
        int w = W, h = H; W = 0;
        Screen go = null;
        foreach (var sc in Screen.AllScreens) if (sc.Bounds.Width == w && sc.Bounds.Height == h) go = sc;
        if (test) go = Screen.PrimaryScreen;
        if (go == null || files.Count == 0) {
            MessageBox.Show(files.Count == 0 ? "This pack has no photos." :
                "No " + w + "x" + h + " display found.\n\nPlug in the Looking Glass " + Dev + " and switch it on (it must show up as a second display), then start Play.bat again.",
                "Holo " + Dev + " player", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }
        W = w; H = h;
        try { int i; if (int.TryParse(File.ReadAllText(Path.Combine(dir, "position.txt")).Trim(), out i)) index = ((i % files.Count) + files.Count) % files.Count; } catch (Exception) { }
        Text = "Holo " + Dev + " player"; FormBorderStyle = FormBorderStyle.None; StartPosition = FormStartPosition.Manual;
        Bounds = test ? new Rectangle(go.WorkingArea.X + 40, go.WorkingArea.Y + 40, 360, 640) : go.Bounds;
        TopMost = !test; ShowInTaskbar = true; BackColor = Color.Black; KeyPreview = true;
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.Opaque, true);
        
        tick = new System.Windows.Forms.Timer(); tick.Interval = 50; tick.Tick += OnTick;
        Shown += delegate {
            uint m = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT;
            uint[] keys = { 0x27, 0x25, 0x20, 0x26, 0x28, 0x53, 0x43, 0x51 };     // Right Left Space Up Down S C Q
            for (int i = 0; i < keys.Length; i++) RegisterHotKey(Handle, i + 1, m, keys[i]);
            var rid = new RAWINPUTDEVICE[] { new RAWINPUTDEVICE { Page = 0x0C, Usage = 0x01, Flags = 0x100, Target = Handle } };   // INPUTSINK: also unfocused
            RegisterRawInputDevices(rid, 1, (uint)Marshal.SizeOf(typeof(RAWINPUTDEVICE)));
            ShowSlide(index); tick.Start();
        };
        FormClosed += delegate {
            for (int i = 1; i <= 8; i++) UnregisterHotKey(Handle, i);
            try { File.WriteAllText(Path.Combine(dir, "position.txt"), index.ToString()); } catch (Exception) { }
            
        };
        KeyDown += delegate(object o, KeyEventArgs e) {
            var map = new Dictionary<Keys, int> { { Keys.Right, 1 }, { Keys.Left, 2 }, { Keys.Space, 3 }, { Keys.Up, 4 }, { Keys.Down, 5 }, { Keys.S, 6 }, { Keys.C, 7 }, { Keys.Q, 8 }, { Keys.Escape, 8 } };
            int a; if (map.TryGetValue(e.KeyCode, out a)) { Do(a); e.Handled = true; }
        };
    }

    protected override void WndProc(ref Message m) {
        if (m.Msg == WM_HOTKEY) Do(m.WParam.ToInt32());
        else if (m.Msg == WM_INPUT) { int a = 0; try { a = GoButton(m.LParam); } catch (Exception) { } if (a > 0) Do(a); base.WndProc(ref m); }
        else if (m.Msg == 0x20) { SetCursor(IntPtr.Zero); m.Result = (IntPtr)1; }   // no mouse pointer over the hologram
        else base.WndProc(ref m);
    }

    public void Do(int a) {
        if (a == 1) ShowSlide(index + 1);
        else if (a == 2) ShowSlide(index - 1);
        else if (a == 3) { playing = !playing; shownAt = DateTime.Now; Note(playing ? "PLAY" : "PAUSE"); }
        else if (a == 4) { speed = Math.Max(0.1, speed / 1.25); Note("FASTER: " + Secs().ToString("0.#") + " s"); }
        else if (a == 5) { speed = Math.Min(10, speed * 1.25); Note("SLOWER: " + Secs().ToString("0.#") + " s"); }
        else if (a == 6) { sway = (sway + 1) % swayNames.Length; swayT0 = DateTime.Now; Note("SWAY " + swayNames[sway].ToUpper()); }
        else if (a == 7) TogglePanel();
        else if (a == 8) Close();
        if (panel != null) panel.Refresh2();
    }

    double Secs() { double s = secs[index] > 0 ? secs[index] : interval; return Math.Max(2, s * speed); }
    void Note(string s) { note = s; noteUntil = DateTime.Now.AddSeconds(2); Invalidate(); }

    Bitmap LoadSlide(int i) {
        Bitmap b;
        lock (gate) { if (cache.TryGetValue(i, out b)) return b; }
        using (var raw = new Bitmap(Path.Combine(dir, "slides", files[i]))) {    // decoded outside the lock
            b = new Bitmap(raw.Width, raw.Height, PixelFormat.Format32bppPArgb);
            using (var g = Graphics.FromImage(b)) { g.CompositingMode = CompositingMode.SourceCopy; g.InterpolationMode = InterpolationMode.NearestNeighbor; g.PixelOffsetMode = PixelOffsetMode.Half; g.DrawImage(raw, new Rectangle(0, 0, b.Width, b.Height), 0, 0, raw.Width, raw.Height, GraphicsUnit.Pixel); }
        }
        lock (gate) {
            Bitmap had;
            if (cache.TryGetValue(i, out had)) { b.Dispose(); return had; }
            cache[i] = b;
            int n = files.Count, prev = (index + n - 1) % n, next = (index + 1) % n;
            foreach (var k in new List<int>(cache.Keys))           // keep the shown one and its neighbours
                if (k != index && k != prev && k != next && k != i && cache[k] != drawn) { cache[k].Dispose(); cache.Remove(k); }
            return b;
        }
    }

    void ShowSlide(int i) {
        index = ((i % files.Count) + files.Count) % files.Count;
        try { cur = LoadSlide(index); } catch (Exception e) { Note("CAN'T READ " + files[index] + ": " + e.Message); }
        blends = null; blendFor = -1; dx = 0; drawn = cur; shownAt = DateTime.Now; swayT0 = DateTime.Now;
        Invalidate();
        int next = (index + 1) % files.Count, me = index;
        ThreadPool.QueueUserWorkItem(delegate { try { LoadSlide(next); MakeBlends(me); } catch (Exception) { } });
        if (panel != null) panel.Refresh2();
    }

    void MakeBlends(int me) {                  // the photo moved q/8 px right, q = 0..7 (sway between whole pixels)
        // GDI+ bitmaps must never be touched by two threads at once (not even .Width): the shown one only under the lock
        Bitmap b; byte[] src; int stride, bw, bh; Rectangle rect;
        lock (gate) {
            if (!cache.TryGetValue(me, out b)) return;
            bw = b.Width; bh = b.Height; rect = new Rectangle(0, 0, bw, bh);
            var d = b.LockBits(rect, ImageLockMode.ReadOnly, PixelFormat.Format32bppPArgb);
            stride = d.Stride; src = new byte[stride * bh]; Marshal.Copy(d.Scan0, src, 0, src.Length); b.UnlockBits(d);
        }
        var outs = new Bitmap[8]; outs[0] = b;
        var buf = new byte[src.Length];
        for (int q = 1; q < 8; q++) {
            for (int y = 0; y < bh; y++) {
                int row = y * stride;
                for (int x = 0; x < bw * 4; x++) {
                    int a = src[row + x], c = x >= 4 ? src[row + x - 4] : a;     // pixel to the left = moved right
                    buf[row + x] = (byte)((a * (8 - q) + c * q + 4) >> 3);
                }
            }
            var nb = new Bitmap(bw, bh, PixelFormat.Format32bppPArgb);
            var nd = nb.LockBits(rect, ImageLockMode.WriteOnly, PixelFormat.Format32bppPArgb);
            Marshal.Copy(buf, 0, nd.Scan0, buf.Length); nb.UnlockBits(nd);
            outs[q] = nb;
            if (index != me) { for (int k = 1; k <= q; k++) outs[k].Dispose(); return; }
        }
        BeginInvoke((MethodInvoker)delegate {
            if (index != me) { for (int k = 1; k < 8; k++) outs[k].Dispose(); return; }
            if (blends != null) for (int k = 1; k < 8; k++) blends[k].Dispose();
            blends = outs; blendFor = me; swayT0 = DateTime.Now;
        });
    }

    void OnTick(object o, EventArgs e) {
        if (playing && (DateTime.Now - shownAt).TotalSeconds >= Secs()) ShowSlide(index + 1);
        double amp = swayCone[sway] * pxPerCone;
        Bitmap want = cur; int wdx = 0;
        if (amp > 0 && blends != null && blendFor == index) {
            double s = amp * Math.Sin(2 * Math.PI * (DateTime.Now - swayT0).TotalSeconds / 5.0);
            int n = (int)Math.Floor(s), q = (int)Math.Round((s - n) * 8);
            if (q == 8) { n++; q = 0; }
            want = blends[q]; wdx = n;
        }
        if (want != drawn || wdx != dx || (note != null && DateTime.Now > noteUntil)) {
            if (note != null && DateTime.Now > noteUntil) note = null;
            drawn = want; dx = wdx; Invalidate();
        }
    }

    protected override void OnPaint(PaintEventArgs e) {
        try { Paint2(e.Graphics); } catch (Exception) { }      // one bad frame must not kill the window (WinForms red X)
    }

    void Paint2(Graphics g) {
        g.Clear(Color.Black);
        var b = drawn;
        if (b != null) {
            g.CompositingMode = CompositingMode.SourceCopy; g.InterpolationMode = InterpolationMode.NearestNeighbor; g.PixelOffsetMode = PixelOffsetMode.Half;
            lock (gate) { try { g.DrawImage(b, new Rectangle(dx, 0, b.Width, b.Height), 0, 0, b.Width, b.Height, GraphicsUnit.Pixel); } catch (ArgumentException) { } }
        }
        if (note != null) {                    // big flat white text reads the same from every view
            g.CompositingMode = CompositingMode.SourceOver;
            using (var f = new Font("Segoe UI", 64, FontStyle.Bold, GraphicsUnit.Pixel)) {
                var sz = g.MeasureString(note, f);
                g.FillRectangle(Brushes.Black, 30, 30, sz.Width + 40, sz.Height + 20);
                g.DrawString(note, f, Brushes.White, 50, 40);
            }
        }
    }

    public string Status() {
        return "Photo " + (index + 1) + " of " + files.Count + " - " + (playing ? "playing" : "paused") + " - " + Secs().ToString("0.#") + " s each - sway " + swayNames[sway];
    }

    public void TogglePanel() {
        if (panel != null && !panel.IsDisposed) { panel.hiding = true; panel.Close(); panel = null; return; }
        panel = new Ctl(this); panel.Show();
    }
}

public class Ctl : Form {
    Show show; Label status; internal bool hiding;
    public Ctl(Show s) {
        show = s; Text = "Holo " + s.Dev + " player"; TopMost = true; FormBorderStyle = FormBorderStyle.FixedToolWindow;
        StartPosition = FormStartPosition.Manual; var wa = Screen.PrimaryScreen.WorkingArea;
        Font = new Font("Segoe UI", 10); AutoScaleMode = AutoScaleMode.Dpi;
        var flow = new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(8), AutoSize = true };
        status = new Label { AutoSize = true, Margin = new Padding(3, 3, 3, 9) };
        flow.Controls.Add(status); flow.SetFlowBreak(status, true);
        Add(flow, "<< Prev", 2, "previous photo (Ctrl+Alt+Left)"); Add(flow, "Play / Pause", 3, "Ctrl+Alt+Space"); Add(flow, "Next >>", 1, "next photo (Ctrl+Alt+Right)");
        flow.SetFlowBreak(flow.Controls[flow.Controls.Count - 1], true);
        Add(flow, "Slower", 5, "longer per photo (Ctrl+Alt+Down)"); Add(flow, "Faster", 4, "shorter per photo (Ctrl+Alt+Up)"); Add(flow, "Sway", 6, "off / subtle / gentle / strong (Ctrl+Alt+S)");
        flow.SetFlowBreak(flow.Controls[flow.Controls.Count - 1], true);
        Add(flow, "Hide panel", 7, "the show keeps playing; Ctrl+Alt+C brings the panel back"); Add(flow, "Close show", 8, "stop the show (Ctrl+Alt+Q, or this window's X)");
        var tip = new Label { AutoSize = true, ForeColor = Color.DimGray, Margin = new Padding(3, 9, 3, 3), Text = "Keys work from anywhere: Ctrl+Alt + arrows, Space, S, C, Q" };
        flow.Controls.Add(tip);
        Controls.Add(flow); AutoSize = true; AutoSizeMode = AutoSizeMode.GrowAndShrink;
        Load += delegate { Location = new Point(wa.Right - Width - 20, wa.Bottom - Height - 20); };
        FormClosing += delegate(object o, FormClosingEventArgs e) { if (!hiding && e.CloseReason == CloseReason.UserClosing) show.Close(); };   // the X closes the show
        Refresh2();
    }
    void Add(FlowLayoutPanel f, string text, int action, string tip) {
        var b = new Button { Text = text, AutoSize = true, Tag = action };
        b.Click += delegate { show.Do(action); };
        new ToolTip().SetToolTip(b, tip);
        f.Controls.Add(b);
    }
    public void Refresh2() { if (!IsDisposed) status.Text = show.Status(); }
}
}
'@
try { [HoloGo.Show]::Run($here, $Panel.IsPresent) } catch { Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.MessageBox]::Show($_.Exception.ToString(), 'Holo player') | Out-Null }
