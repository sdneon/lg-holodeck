# Holodeck: the Explorer-style "Select folder" dialog (address bar + paste a path), opened at -Start.
# Prints the picked folder (UTF-8), nothing if cancelled.
param([string]$Title = 'Holodeck: pick a folder', [string]$Start = '')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace HoloPick {
  [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialogRCW { }
  [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IShellItem {
    void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
    void GetParent(out IShellItem ppsi);
    void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
  }
  [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IFileDialog {
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(uint n, IntPtr specs);
    void SetFileTypeIndex(uint i);
    void GetFileTypeIndex(out uint i);
    void Advise(IntPtr sink, out uint cookie);
    void Unadvise(uint cookie);
    void SetOptions(uint fos);
    void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem si);
    void SetFolder(IShellItem si);
    void GetFolder(out IShellItem si);
    void GetCurrentSelection(out IShellItem si);
    void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
    void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
    void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
    void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void GetResult(out IShellItem si);
  }
  public static class Picker {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid, out IShellItem item);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr pid);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool attach);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr h);
    // The app is a background process (started by the local server, not by a click in its own window), so
    // Windows keeps the browser in front and the dialog opened hidden behind it. Borrow the foreground
    // window's input queue for a moment, which lets this process take the foreground.
    public static void Front(IntPtr h) {
      uint fg = GetWindowThreadProcessId(GetForegroundWindow(), IntPtr.Zero), me = GetCurrentThreadId();
      bool att = fg != 0 && fg != me && AttachThreadInput(me, fg, true);
      try { BringWindowToTop(h); SetForegroundWindow(h); } finally { if (att) AttachThreadInput(me, fg, false); }
    }
    public static string Pick(IntPtr owner, string title, string start) {
      IFileDialog d = (IFileDialog)new FileOpenDialogRCW();
      uint o; d.GetOptions(out o);
      d.SetOptions(o | 0x20 | 0x40 | 0x800);          // pick folders, file system only, path must exist
      d.SetTitle(title);
      if (!string.IsNullOrEmpty(start) && System.IO.Directory.Exists(start)) {
        try { Guid g = typeof(IShellItem).GUID; IShellItem si; SHCreateItemFromParsingName(start, IntPtr.Zero, ref g, out si); d.SetFolder(si); } catch { }
      }
      if (d.Show(owner) != 0) return null;            // cancelled (or failed)
      IShellItem r; d.GetResult(out r);
      string path; r.GetDisplayName(0x80058000, out path);   // SIGDN_FILESYSPATH
      return path;
    }
  }
}
'@
Add-Type -AssemblyName System.Windows.Forms
# a remembered folder can be gone (another PC, a drive not plugged in): start at its nearest existing parent,
# else the Pictures folder, never at whatever the dialog last used
$s = $Start
while ($s -and -not [IO.Directory]::Exists($s)) { try { $s = [IO.Path]::GetDirectoryName($s) } catch { $s = $null } }
if (-not $s) { $s = [Environment]::GetFolderPath('MyPictures') }
# an invisible, always-on-top owner, shown and brought to the front: the dialog it owns then opens on top
$f = New-Object System.Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false; Opacity = 0;
  FormBorderStyle = 'None'; StartPosition = 'CenterScreen'; Size = (New-Object System.Drawing.Size 1, 1)}
$f.Show()
[HoloPick.Picker]::Front($f.Handle)
$p = [HoloPick.Picker]::Pick($f.Handle, $Title, $s)
$f.Close()
if ($p) { [Console]::Out.Write($p) }
