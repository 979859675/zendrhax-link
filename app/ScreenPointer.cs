using Microsoft.UI.Dispatching;
using Windows.UI.ViewManagement;

namespace MuseWindows;

/// <summary>
/// Lo que Muse señala: un recuadro alrededor de algo y un letrero con su texto. Se hace clic a través de él, no coge
/// el foco y se quita solo. El letrero empieza siempre por el nombre de Muse: nadie debe tomarlo por un aviso de Windows.
/// </summary>
internal sealed class ScreenPointer : IDisposable
{
    private const double TextHigh = 15, TextWide = 340, PadX = 14, PadY = 9, LabelRound = 10;
    private static readonly TimeSpan PulseFor = TimeSpan.FromSeconds(2.4), PulseStep = TimeSpan.FromMilliseconds(33);
    private const double PulseSeconds = 0.8;

    private readonly DispatcherQueueTimer _end, _pulse;
    private IntPtr _frame, _label;
    private long _began;

    public ScreenPointer(DispatcherQueue ui)
    {
        _end = ui.CreateTimer();
        _end.IsRepeating = false;
        _end.Tick += (_, _) => Hide();
        _pulse = ui.CreateTimer();
        _pulse.Interval = PulseStep;
        _pulse.Tick += (_, _) => Pulse();
    }

    public bool Visible => _frame != IntPtr.Zero;

    public void Show(PointMark mark, string who)
    {
        Hide();
        var target = mark.Target;
        int middleX = target.Left + target.Width / 2, middleY = target.Top + target.Height / 2;
        var screens = Overlay.Screens();
        var screen = screens.FirstOrDefault(item => middleX >= item.Area.Left && middleX < item.Area.Right
            && middleY >= item.Area.Top && middleY < item.Area.Bottom);
        if (screen.Monitor == IntPtr.Zero)
        {
            return;         // ese punto ya no está en ninguna pantalla
        }
        var scale = screen.Dpi / 96.0;
        _frame = Frame(target, new(screen.Area.Left, screen.Area.Top, screen.Area.Right - screen.Area.Left,
            screen.Area.Bottom - screen.Area.Top), scale);
        _label = Label(target, mark.Text.Length > 0 ? $"{who}: {mark.Text}" : who, new(screen.Work.Left, screen.Work.Top,
            screen.Work.Right - screen.Work.Left, screen.Work.Bottom - screen.Work.Top), scale);
        _end.Interval = TimeSpan.FromSeconds(mark.Seconds);
        _end.Start();
        _began = Environment.TickCount64;
        if (new UISettings().AnimationsEnabled)
        {
            _pulse.Start();
        }
    }

    public void Hide()
    {
        _end.Stop();
        _pulse.Stop();
        foreach (var window in (IntPtr[])[_frame, _label])
        {
            if (window != IntPtr.Zero)
            {
                Win32.DestroyWindow(window);
            }
        }
        _frame = _label = IntPtr.Zero;
    }

    public void Dispose() => Hide();

    /// <summary>Late tres veces para que se vea, y se queda quieto.</summary>
    private void Pulse()
    {
        var passed = TimeSpan.FromMilliseconds(Environment.TickCount64 - _began);
        if (passed >= PulseFor || _frame == IntPtr.Zero)
        {
            _pulse.Stop();
        }
        Overlay.Fade(_frame, passed >= PulseFor ? 1 : 0.65 + 0.35 * Math.Cos(passed.TotalSeconds / PulseSeconds * 2 * Math.PI));
    }

    private static IntPtr Frame(Box target, Box screen, double scale)
    {
        double gap = PointMark.Gap * scale, around = (PointMark.Gap + PointMark.Glow) * scale;
        int left = Math.Max(screen.Left, (int)(target.Left - around)), top = Math.Max(screen.Top, (int)(target.Top - around));
        int width = Math.Min(screen.Right, (int)(target.Right + around)) - left;
        int height = Math.Min(screen.Bottom, (int)(target.Bottom + around)) - top;
        if (width < 1 || height < 1)
        {
            return IntPtr.Zero;
        }
        // Lo que está pegado al filo de la pantalla (una ventana a pantalla completa) lleva el recuadro por dentro.
        var line = (PointMark.Line + 1) * scale;
        double boxLeft = Math.Max(screen.Left + line, target.Left - gap), boxTop = Math.Max(screen.Top + line, target.Top - gap);
        double boxWidth = Math.Min(screen.Right - line, target.Right + gap) - boxLeft;
        double boxHeight = Math.Min(screen.Bottom - line, target.Bottom + gap) - boxTop;
        var round = Math.Min(PointMark.Round * scale, Math.Min(boxWidth, boxHeight) / 2);
        var pixels = new int[width * height];
        for (var y = 0; y < height; y++)
        {
            for (var x = 0; x < width; x++)
            {
                var away = PointMark.Distance(left + x + 0.5, top + y + 0.5, boxLeft, boxTop, boxWidth, boxHeight, round);
                pixels[y * width + x] = PointMark.Color(PointMark.Frame(away, scale), Overlay.Red, Overlay.Green, Overlay.Blue);
            }
        }
        return Overlay.Create(left, top, width, height, pixels, hiddenFromCaptures: false);
    }

    private static IntPtr Label(Box target, string text, Box screen, double scale)
    {
        int padX = (int)(PadX * scale), padY = (int)(PadY * scale), tail = (int)(PointMark.Tail * scale);
        var room = Math.Max(40, Math.Min((int)(TextWide * scale), screen.Width - 4 * padX));
        var (textWidth, textHeight, letters) = Overlay.Text(text, room, (int)(TextHigh * scale));
        if (letters.Length == 0)
        {
            return IntPtr.Zero;
        }
        int bodyWidth = textWidth + 2 * padX, bodyHeight = textHeight + 2 * padY;
        var (place, points) = PointMark.Label(target, bodyWidth, bodyHeight, screen, scale);
        int width = bodyWidth, height = bodyHeight + tail, bodyTop = points < 0 ? tail : 0;
        var tip = Math.Clamp(target.Left + target.Width / 2.0 - place.Left, (LabelRound + PointMark.Tail) * scale,
            Math.Max((LabelRound + PointMark.Tail) * scale, bodyWidth - (LabelRound + PointMark.Tail) * scale));
        bool Inside(double x, double y, double inset)
        {
            if (PointMark.Distance(x, y, inset, bodyTop + inset, bodyWidth - 2 * inset, bodyHeight - 2 * inset, LabelRound * scale - inset) <= 0)
            {
                return true;
            }
            var fromTip = points < 0 ? y - inset * 1.4 : bodyHeight + tail - y - inset * 1.4;      // lo que falta hasta la punta
            return points != 0 && fromTip >= 0 && fromTip <= tail + 2 * scale + inset && Math.Abs(x - tip) <= fromTip;
        }
        var pixels = new int[width * height];
        var edge = 1.6 * scale;
        for (var y = 0; y < height; y++)
        {
            for (var x = 0; x < width; x++)
            {
                double covered = 0, filled = 0;
                foreach (var (dx, dy) in ((double, double)[])[(0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)])
                {
                    covered += Inside(x + dx, y + dy, 0) ? 0.25 : 0;
                    filled += Inside(x + dx, y + dy, edge) ? 0.25 : 0;
                }
                if (covered == 0)
                {
                    continue;
                }
                int textX = x - padX, textY = y - bodyTop - padY;
                var letter = textX >= 0 && textX < textWidth && textY >= 0 && textY < textHeight
                    ? (letters[textY * textWidth + textX] & 0xFF) / 255.0 : 0;
                // Fondo oscuro con filo verde; la letra, blanca.
                double Mix(int dark, int green) => (green * (1 - filled) + dark * filled) * (1 - letter) + 255 * letter;
                pixels[y * width + x] = PointMark.Color(covered, (int)Mix(0x10, Overlay.Red), (int)Mix(0x20, Overlay.Green), (int)Mix(0x1B, Overlay.Blue));
            }
        }
        return Overlay.Create(place.Left, place.Top - (points < 0 ? tail : 0), width, height, pixels, hiddenFromCaptures: false);
    }
}
