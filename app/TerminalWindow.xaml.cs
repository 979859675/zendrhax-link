using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Input;

namespace MuseWindows;

/// <summary>
/// Una terminal de Muse a la vista del dueño. Las terminales de muse-session no
/// tienen ventana: aquí se ve lo mismo que lee Muse, se puede escribir en ella
/// (una contraseña, por ejemplo, que Muse no debe teclear) y cerrarla.
/// </summary>
public sealed partial class TerminalWindow : Window
{
    private static readonly Dictionary<string, TerminalWindow> Open = new();

    private readonly EngineClient _engine;
    private readonly string _name;
    private readonly bool _terminal;
    private readonly DispatcherQueueTimer _clock;
    private long _seq = -1;
    private bool _ended;

    /// <summary>Abre la ventana de esa sesión, o trae al frente la que ya hay.</summary>
    public static void Show(EngineClient engine, MuseSession session)
    {
        if (!Open.TryGetValue(session.Name, out var window))
        {
            window = new TerminalWindow(engine, session);
            Open[session.Name] = window;
            Win32.ResizeAndCenter(window, 980, 640);
        }
        window.Activate();
        Win32.SetForegroundWindow(Win32.Handle(window));
    }

    private TerminalWindow(EngineClient engine, MuseSession session)
    {
        InitializeComponent();
        AppSettings.ApplyTheme(this);
        _engine = engine;
        _name = session.Name;
        _terminal = session.IsTerminal;
        Title = session.Title;
        Loc.Apply(Content);
        HeaderText.Text = session.Title;
        AppWindow.SetIcon(Paths.Icon);
        if (!_terminal)
        {
            // Una sesión sin consola: solo se le puede contestar a lo que esté preguntando.
            BreakButton.Visibility = Visibility.Collapsed;
            StatusText.Text = Loc.T("Esto es lo último que ha salido. Lo que escribas se entrega a lo que esté en marcha.");
        }

        engine.SessionScreenArrived += OnScreen;
        _clock = DispatcherQueue.CreateTimer();
        _clock.Interval = TimeSpan.FromMilliseconds(700);
        _clock.Tick += (_, _) => _engine.RequestSessionScreen(_name);
        _clock.Start();
        _engine.RequestSessionScreen(_name);
        Closed += (_, _) =>
        {
            _clock.Stop();
            engine.SessionScreenArrived -= OnScreen;
            Open.Remove(_name);
        };
    }

    private void OnScreen(SessionScreen screen)
    {
        if (screen.Name != _name || _ended)
        {
            return;
        }
        if (screen.Gone || !screen.Open)
        {
            _ended = true;
            _clock.Stop();
            StatusText.Text = Loc.T("Esta terminal ya está cerrada.");
            InputBox.IsEnabled = SecretBox.IsEnabled = false;
            SendButton.IsEnabled = BreakButton.IsEnabled = StopButton.IsEnabled = false;
        }
        if (screen.Gone || screen.Seq == _seq)
        {
            return;
        }
        _seq = screen.Seq;
        ScreenText.Text = string.Join("\n", screen.Lines);
        if (!_terminal)
        {
            // Lo nuevo sale por abajo.
            DispatcherQueue.TryEnqueue(() => ScreenScroll.ChangeView(null, ScreenScroll.ScrollableHeight, null, true));
        }
    }

    private void OnInputKey(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == Windows.System.VirtualKey.Enter)
        {
            e.Handled = true;
            OnSend(sender, e);
        }
    }

    private void OnSend(object sender, RoutedEventArgs e)
    {
        if (_ended)
        {
            return;
        }
        var hidden = HideBox.IsChecked == true;
        _engine.TypeInSession(_name, hidden ? SecretBox.Password : InputBox.Text, true);
        InputBox.Text = "";
        SecretBox.Password = "";
        _engine.RequestSessionScreen(_name);
    }

    private void OnBreak(object sender, RoutedEventArgs e) => _engine.TypeInSession(_name, "\u0003", false);

    private void OnHideChanged(object sender, RoutedEventArgs e)
    {
        var hidden = HideBox.IsChecked == true;
        InputBox.Text = "";
        SecretBox.Password = "";
        InputBox.Visibility = hidden ? Visibility.Collapsed : Visibility.Visible;
        SecretBox.Visibility = hidden ? Visibility.Visible : Visibility.Collapsed;
        if (hidden)
        {
            SecretBox.Focus(FocusState.Programmatic);
        }
        else
        {
            InputBox.Focus(FocusState.Programmatic);
        }
    }

    private void OnStop(object sender, RoutedEventArgs e) => _engine.StopSession(_name);
}
