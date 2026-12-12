// Wallpaper Engine 2.9 writes to its parent's console even when stdout is redirected.
// LakeTone creates a separate hidden console for this short-lived query only.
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

    static int Main(string[] args) {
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
