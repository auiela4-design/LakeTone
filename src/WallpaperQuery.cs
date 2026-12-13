// Wallpaper Engine 2.9 writes to its parent's console even when stdout is redirected.
// Inhue creates a separate hidden console for this short-lived query only.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

class WallpaperQuery {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFile(string file, uint access, uint share,
        IntPtr security, uint mode, uint flags, IntPtr template);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool ReadConsoleOutputCharacter(SafeFileHandle handle,
        StringBuilder data, uint size, int start, out uint count);

    // Read-only prefix of IDesktopWallpaper in ShObjIdl_core.h vtable order.
    // PreserveSig keeps S_FALSE distinct from an empty, successful solid background.
    [StructLayout(LayoutKind.Sequential)]
    struct Rect { public int left, top, right, bottom; }

    [ComImport, Guid("B92B56A9-8B55-4E14-9A89-0199BBB6F93B")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDesktopWallpaper {
        [PreserveSig] int SetWallpaper(IntPtr id, IntPtr file); // slot only
        [PreserveSig] int GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string id,
            [MarshalAs(UnmanagedType.LPWStr)] out string file);
        [PreserveSig] int GetMonitorDevicePathAt(uint index,
            [MarshalAs(UnmanagedType.LPWStr)] out string id);
        [PreserveSig] int GetMonitorDevicePathCount(out uint count);
        [PreserveSig] int GetMonitorRECT([MarshalAs(UnmanagedType.LPWStr)] string id,
            out Rect bounds);
        [PreserveSig] int SetBackgroundColor(uint color); // slot only
        [PreserveSig] int GetBackgroundColor(out uint color);
        [PreserveSig] int SetPosition(int position); // slot only
        [PreserveSig] int GetPosition(out int position);
    }

    [DllImport("user32.dll")]
    static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    static string Field(string value) {
        return Convert.ToBase64String(Encoding.UTF8.GetBytes(value));
    }

    static int Monitors() {
        // Runs in a disposable helper, not the tray/UI process.
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); }
        catch (EntryPointNotFoundException) { }
        var type = Type.GetTypeFromCLSID(new Guid("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD"));
        var desk = (IDesktopWallpaper)Activator.CreateInstance(type);
        try {
            uint count, color;
            int position;
            if (desk.GetMonitorDevicePathCount(out count) != 0 || count == 0 || count > 64)
                return 6;
            if (desk.GetPosition(out position) != 0) position = -1;
            if (desk.GetBackgroundColor(out color) != 0) color = UInt32.MaxValue;
            var rows = new System.Collections.Generic.List<string>();
            for (uint i = 0; i < count; i++) {
                string id, path;
                Rect r;
                if (desk.GetMonitorDevicePathAt(i, out id) != 0 || String.IsNullOrEmpty(id))
                    continue;
                // Windows can remember disconnected monitors. Only include live rectangles.
                if (desk.GetMonitorRECT(id, out r) != 0 || r.right <= r.left || r.bottom <= r.top)
                    continue;
                int hr = desk.GetWallpaper(id, out path);
                string encoded = hr == 0 && path != null ? Field(path) : "-";
                rows.Add(String.Format(System.Globalization.CultureInfo.InvariantCulture,
                    "{0}\t{1}\t{2}\t{3}\t{4}\t{5}", Field(id), r.left, r.top, r.right, r.bottom, encoded));
            }
            if (rows.Count == 0) return 6;
            // Explicit UTF-8 on the pipe also works with CREATE_NO_WINDOW.
            using (var output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false))) {
                output.WriteLine(String.Format(System.Globalization.CultureInfo.InvariantCulture,
                    "INHUE_WP1\t{0}\t{1}\t{2}", rows.Count, position, color));
                foreach (string row in rows) output.WriteLine(row);
            }
            return 0;
        }
        finally { Marshal.ReleaseComObject(desk); }
    }

    [STAThread]
    static int Main(string[] args) {
        if (args.Length == 1 && args[0] == "--monitors") {
            try { return Monitors(); }
            catch (Exception) { return 6; } // Python retains registry fallback.
        }
        if (args.Length != 1 || !Path.IsPathRooted(args[0])) return 2;
        var name = Path.GetFileName(args[0]).ToLowerInvariant();
        if (name != "wallpaper64.exe" && name != "wallpaper32.exe") return 2;
        Console.OutputEncoding = new UTF8Encoding(false);
        using (var con = CreateFile("CONOUT$", 0x80000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero)) {
            if (con.IsInvalid) return 3;
            var startup = new ProcessStartInfo(args[0], "-control getWallpaper");
            startup.WorkingDirectory = Path.GetDirectoryName(args[0]);
            startup.UseShellExecute = false;
            using (var query = Process.Start(startup)) {
                if (!query.WaitForExit(3000)) return 4;
            }
            var buffer = new StringBuilder(8192);
            uint count;
            if (!ReadConsoleOutputCharacter(con, buffer, 8191, 0, out count)) return 5;
            Console.Write(buffer.ToString().Trim());
            return 0;
        }
    }
}
