using System.Runtime.InteropServices;

namespace MuseWindows;

/// <summary>
/// Un borde de color alrededor de cada pantalla mientras Muse la mira o usa el ratón y el teclado.
/// Son cuatro tiras finas por pantalla: el centro queda libre, se hace clic a través de ellas, nunca
/// cogen el foco y no salen en las capturas (tampoco en las que recibe Muse).
/// </summary>
internal sealed class ScreenBorder : IDisposable
{
    private const string ClassName = "ZendrhaxLinkScreenBorder";
    private const int Popup = unchecked((int)0x80000000);
    private const int Layered = 0x80000, Transparent = 0x20, ToolWindow = 0x80, TopMost = 0x8, NoActivate = 0x08000000;
    private const uint NoSize = 1, NoMove = 2, DoNotActivate = 0x10, ShowIt = 0x40;
    private const uint ExcludeFromCapture = 0x11;

    // El verde de la marca: ni el azul de Codex ni el naranja de Claude.
    private const int Red = 0x26, Green = 0xE8, Blue = 0xA0;
    private const double Line = 4, Glow = 22;     // en píxeles a escala 100 %

    private static Win32.WndProc? _procedure;     // el delegado debe vivir tanto como la clase de ventana

    private readonly bool _hiddenFromCaptures;
    private readonly List<IntPtr> _strips = [];
    private List<(IntPtr Monitor, RECT Area, uint Dpi)> _drawn = [];

    /// <param name="hiddenFromCaptures">Falso solo en las pruebas, para poder fotografiarlo.</param>
    public ScreenBorder(bool hiddenFromCaptures = true) => _hiddenFromCaptures = hiddenFromCaptures;

    public bool Visible => _strips.Count > 0;

    public IReadOnlyList<IntPtr> Strips => _strips;

    /// <summary>Lo pone. Si ya estaba, solo lo vuelve a traer encima, salvo que las pantallas hayan cambiado.</summary>
    public void Show()
    {
        var screens = new List<(IntPtr Monitor, RECT Area, uint Dpi)>();
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (IntPtr monitor, IntPtr _, ref RECT area, IntPtr _) =>
        {
            screens.Add((monitor, area, GetDpiForMonitor(monitor, 0, out var dpi, out _) == 0 ? dpi : 96));
            return true;
        }, IntPtr.Zero);
        if (Visible && screens.SequenceEqual(_drawn))
        {
            foreach (var strip in _strips)
            {
                Raise(strip);
            }
            return;
        }
        Hide();
        _drawn = screens;
        foreach (var (_, area, dpi) in screens)
        {
            var scale = dpi / 96.0;
            int width = area.Right - area.Left, height = area.Bottom - area.Top;
            var thick = (int)Math.Ceiling(Glow * scale);
            if (width <= thick * 2 || height <= thick * 2)
            {
                continue;
            }
            Add(area, 0, 0, width, thick, scale);
            Add(area, 0, height - thick, width, thick, scale);
            Add(area, 0, thick, thick, height - thick * 2, scale);
            Add(area, width - thick, thick, thick, height - thick * 2, scale);
        }
    }

    public void Hide()
    {
        foreach (var strip in _strips)
        {
            Win32.DestroyWindow(strip);
        }
        _strips.Clear();
    }

    public void Dispose() => Hide();

    /// <summary>Lo opaco que es el borde a esa distancia del filo: una línea, y un resplandor que se apaga.</summary>
    internal static double Opacity(double distance, double scale)
    {
        if (distance < Line * scale)
        {
            return 0.95;
        }
        var rest = 1 - (distance - Line * scale) / ((Glow - Line) * scale);
        return rest <= 0 ? 0 : 0.5 * rest * rest;
    }

    private void Add(RECT screen, int left, int top, int width, int height, double scale)
    {
        var instance = Win32.GetModuleHandleW(null);
        if (_procedure is null)
        {
            _procedure = Win32.DefWindowProcW;
            var windowClass = new Win32.WNDCLASSEX
            {
                cbSize = Marshal.SizeOf<Win32.WNDCLASSEX>(),
                lpfnWndProc = Marshal.GetFunctionPointerForDelegate(_procedure),
                hInstance = instance,
                lpszClassName = ClassName,
            };
            Win32.RegisterClassExW(ref windowClass);
        }
        var strip = Win32.CreateWindowExW(Layered | Transparent | ToolWindow | TopMost | NoActivate, ClassName, "", Popup,
            screen.Left + left, screen.Top + top, width, height, IntPtr.Zero, IntPtr.Zero, instance, IntPtr.Zero);
        if (strip == IntPtr.Zero)
        {
            return;
        }
        if (_hiddenFromCaptures)
        {
            SetWindowDisplayAffinity(strip, ExcludeFromCapture);     // antes de Windows 10 2004 no existe: saldría en las fotos
        }
        if (!Paint(strip, screen, left, top, width, height, scale))
        {
            Win32.DestroyWindow(strip);
            return;
        }
        Raise(strip);
        _strips.Add(strip);
    }

    private static void Raise(IntPtr strip) =>
        SetWindowPos(strip, new IntPtr(-1), 0, 0, 0, 0, NoSize | NoMove | DoNotActivate | ShowIt);

    private static bool Paint(IntPtr strip, RECT screen, int left, int top, int width, int height, double scale)
    {
        int screenWidth = screen.Right - screen.Left, screenHeight = screen.Bottom - screen.Top;
        var header = new BITMAPINFOHEADER
        {
            biSize = Marshal.SizeOf<BITMAPINFOHEADER>(), biWidth = width, biHeight = -height, biPlanes = 1, biBitCount = 32,
        };
        var canvas = CreateCompatibleDC(IntPtr.Zero);
        var bitmap = CreateDIBSection(canvas, ref header, 0, out var bits, IntPtr.Zero, 0);
        if (bitmap == IntPtr.Zero)
        {
            DeleteDC(canvas);
            return false;
        }
        var previous = SelectObject(canvas, bitmap);
        try
        {
            var row = new int[width];
            for (var y = 0; y < height; y++)
            {
                var vertical = Math.Min(top + y, screenHeight - 1 - top - y);
                for (var x = 0; x < width; x++)
                {
                    var alpha = Opacity(Math.Min(vertical, Math.Min(left + x, screenWidth - 1 - left - x)), scale);
                    row[x] = (int)(alpha * 255) << 24 | (int)(alpha * Red) << 16 | (int)(alpha * Green) << 8 | (int)(alpha * Blue);
                }
                Marshal.Copy(row, 0, bits + y * width * 4, width);
            }
            var position = new Win32.POINT { X = screen.Left + left, Y = screen.Top + top };
            var size = new Win32.POINT { X = width, Y = height };
            var origin = new Win32.POINT();
            var blend = 0x01FF0000;     // BLENDFUNCTION: AC_SRC_OVER, 0, 255, AC_SRC_ALPHA
            return UpdateLayeredWindow(strip, IntPtr.Zero, ref position, ref size, canvas, ref origin, 0, ref blend, 2);
        }
        finally
        {
            SelectObject(canvas, previous);
            DeleteObject(bitmap);
            DeleteDC(canvas);
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct RECT
    {
        public int Left, Top, Right, Bottom;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct BITMAPINFOHEADER
    {
        public int biSize, biWidth, biHeight;
        public short biPlanes, biBitCount;
        public int biCompression, biSizeImage, biXPelsPerMeter, biYPelsPerMeter, biClrUsed, biClrImportant;
    }

    private delegate bool MonitorProc(IntPtr monitor, IntPtr canvas, ref RECT area, IntPtr data);

    [DllImport("user32.dll")]
    private static extern bool EnumDisplayMonitors(IntPtr canvas, IntPtr clip, MonitorProc visit, IntPtr data);

    [DllImport("shcore.dll")]
    private static extern int GetDpiForMonitor(IntPtr monitor, int type, out uint x, out uint y);

    [DllImport("user32.dll")]
    private static extern bool SetWindowDisplayAffinity(IntPtr window, uint affinity);

    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);

    [DllImport("user32.dll")]
    private static extern bool UpdateLayeredWindow(IntPtr window, IntPtr screen, ref Win32.POINT position, ref Win32.POINT size,
        IntPtr canvas, ref Win32.POINT origin, int key, ref int blend, int flags);

    [DllImport("gdi32.dll")]
    private static extern IntPtr CreateCompatibleDC(IntPtr canvas);

    [DllImport("gdi32.dll")]
    private static extern bool DeleteDC(IntPtr canvas);

    [DllImport("gdi32.dll")]
    private static extern IntPtr CreateDIBSection(IntPtr canvas, ref BITMAPINFOHEADER header, uint usage, out IntPtr bits,
        IntPtr section, uint offset);

    [DllImport("gdi32.dll")]
    private static extern IntPtr SelectObject(IntPtr canvas, IntPtr thing);

    [DllImport("gdi32.dll")]
    private static extern bool DeleteObject(IntPtr thing);
}
