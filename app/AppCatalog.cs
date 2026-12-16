using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

namespace MuseWindows;

/// <summary>Un programa que el dueño puede excluir: su nombre para leer y su .exe, que es lo que se guarda.</summary>
internal sealed record AppChoice(string Name, string Exe, string Path);

/// <summary>
/// De dónde salen los programas para elegir: los que tienen una ventana abierta y los del menú Inicio.
/// Solo se leen: no se abre ni se cambia nada.
/// </summary>
internal static class AppCatalog
{
    private static readonly Dictionary<string, string> Names = new(StringComparer.OrdinalIgnoreCase);
    private static readonly string[] Skipped = ["zendrhaxlink.exe", "applicationframehost.exe"];
    private static readonly string[] NotApps = ["unins", "uninstall", "desinstal", "readme", "léeme", "help", "ayuda"];

    /// <summary>El nombre que se le enseña al dueño, si se conoce; si no, el .exe.</summary>
    public static string NameOf(string exe)
    {
        lock (Names) return Names.TryGetValue(exe, out var name) ? name : exe;
    }

    private static void Remember(IEnumerable<AppChoice> apps)
    {
        lock (Names)
            foreach (var app in apps)
                Names.TryAdd(app.Exe, app.Name);
    }

    public static List<AppChoice> Open()
    {
        var found = new Dictionary<string, AppChoice>(StringComparer.OrdinalIgnoreCase);
        foreach (var process in Process.GetProcesses())
        {
            using (process)
            {
                try
                {
                    if (process.MainWindowHandle == IntPtr.Zero || string.IsNullOrWhiteSpace(process.MainWindowTitle)) continue;
                    var path = "";
                    try { path = process.MainModule?.FileName ?? ""; } catch (Exception) { }     // de administrador: no se deja mirar
                    var exe = path.Length > 0 ? System.IO.Path.GetFileName(path) : process.ProcessName + ".exe";
                    if (Skipped.Contains(exe.ToLowerInvariant()) || found.ContainsKey(exe)) continue;
                    found[exe] = new AppChoice(Described(path, process.ProcessName), exe.ToLowerInvariant(), path);
                }
                catch (Exception) { }       // se cerró mientras se miraba
            }
        }
        var list = found.Values.OrderBy(app => app.Name, StringComparer.CurrentCultureIgnoreCase).ToList();
        Remember(list);
        return list;
    }

    public static List<AppChoice> Installed()
    {
        var found = new Dictionary<string, AppChoice>(StringComparer.OrdinalIgnoreCase);
        foreach (var folder in new[] { Environment.SpecialFolder.CommonStartMenu, Environment.SpecialFolder.StartMenu })
        {
            IEnumerable<string> links;
            try { links = Directory.EnumerateFiles(Environment.GetFolderPath(folder), "*.lnk", SearchOption.AllDirectories); }
            catch (Exception) { continue; }
            foreach (var link in links)
            {
                var name = System.IO.Path.GetFileNameWithoutExtension(link);
                if (NotApps.Any(word => name.Contains(word, StringComparison.OrdinalIgnoreCase))) continue;
                var target = Target(link);
                if (!target.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) || !File.Exists(target)) continue;
                var exe = System.IO.Path.GetFileName(target).ToLowerInvariant();
                if (Skipped.Contains(exe)) continue;
                if (!found.TryGetValue(exe, out var known) || name.Length < known.Name.Length)
                    found[exe] = new AppChoice(name, exe, target);
            }
        }
        var list = found.Values.OrderBy(app => app.Name, StringComparer.CurrentCultureIgnoreCase).ToList();
        Remember(list);
        return list;
    }

    public static AppChoice FromFile(string path)
    {
        var exe = System.IO.Path.GetFileName(path).ToLowerInvariant();
        var app = new AppChoice(Described(path, System.IO.Path.GetFileNameWithoutExtension(path)), exe, path);
        Remember([app]);
        return app;
    }

    private static string Described(string path, string fallback)
    {
        try
        {
            if (path.Length > 0)
            {
                var info = FileVersionInfo.GetVersionInfo(path);
                var text = string.IsNullOrWhiteSpace(info.FileDescription) ? info.ProductName : info.FileDescription;
                if (!string.IsNullOrWhiteSpace(text)) return text.Trim();
            }
        }
        catch (Exception) { }
        return fallback;
    }

    // Adónde apunta un acceso directo del menú Inicio (IShellLinkW de Windows).
    private static string Target(string link)
    {
        try
        {
            var shell = (IShellLinkW)new ShellLink();
            ((IPersistFile)shell).Load(link, 0);
            var buffer = new System.Text.StringBuilder(1024);
            shell.GetPath(buffer, buffer.Capacity, IntPtr.Zero, 0);
            Marshal.FinalReleaseComObject(shell);
            return buffer.ToString();
        }
        catch (Exception)
        {
            return "";
        }
    }

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    private class ShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    private interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] System.Text.StringBuilder file, int size, IntPtr data, int flags);
    }
}
