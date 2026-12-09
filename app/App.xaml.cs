using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.Windows.AppLifecycle;

namespace MuseWindows;

/// <summary>
/// La app vive en la bandeja: lanza el motor, muestra la ventana de Muse y
/// pregunta al usuario cada vez que Muse quiere hacer algo en el PC.
/// </summary>
public partial class App : Application
{
    /// <summary>Arrancar solo en la bandeja, sin abrir la ventana (inicio con Windows).</summary>
    public static bool StartHidden { get; set; }

    private readonly Dictionary<string, ApprovalWindow> _approvals = new();
    private DispatcherQueue _ui = null!;
    private EngineClient _engine = null!;
    private MainWindow _main = null!;
    private TrayIcon _tray = null!;
    private bool _quitting;

    public App()
    {
        Paths.EnsureDataFolder();
        AppSettings.Load();
        // muse.ai guarda su sesión aquí, no junto al .exe.
        Environment.SetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER", Paths.WebViewData);
        InitializeComponent();
        UnhandledException += (_, e) => Paths.LogAppError(e.Exception);
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        _ui = DispatcherQueue.GetForCurrentThread();
        _engine = new EngineClient(_ui);
        _main = new MainWindow(_engine);
        _tray = new TrayIcon(Paths.Icon, "Muse para Windows");

        _tray.Opened += ShowMain;
        _tray.MenuRequested += ShowTrayMenu;
        _engine.StatusChanged += () => _tray.SetTooltip("Muse para Windows: " + _engine.StatusText);
        _engine.Asked += ShowApproval;
        _engine.AskClosed += CloseApproval;
        AppInstance.GetCurrent().Activated += (_, _) => _ui.TryEnqueue(ShowMain);

        _engine.Start();
        if (!StartHidden)
        {
            ShowMain();
        }
    }

    private void ShowMain()
    {
        _main.AppWindow.Show();
        _main.Activate();
        Win32.SetForegroundWindow(Win32.Handle(_main));
    }

    private void ShowTrayMenu()
    {
        var choice = _tray.ShowMenu(
            (1, "Abrir Muse"),
            (2, "Actividad"),
            (3, "Permisos"),
            (4, "Configuración"),
            (0, ""),
            (9, "Cerrar Muse"));
        if (choice == 9)
        {
            Quit();
        }
        else if (choice != 0)
        {
            _main.Show(choice switch { 2 => "activity", 3 => "permissions", 4 => "settings", _ => "chat" });
            ShowMain();
        }
    }

    private void ShowApproval(AskRequest request)
    {
        var window = new ApprovalWindow(request);
        _approvals[request.Id] = window;
        window.Decided += decision =>
        {
            _approvals.Remove(request.Id);
            _engine.Answer(request.Id, decision);
        };
        window.Present();
    }

    private void CloseApproval(string id)
    {
        if (_approvals.Remove(id, out var window))
        {
            window.CloseWithoutAnswer();
        }
    }

    public void Quit()
    {
        if (_quitting)
        {
            return;
        }
        _quitting = true;
        foreach (var window in _approvals.Values.ToList())
        {
            window.CloseWithoutAnswer();
        }
        _engine.Stop();
        _tray.Dispose();
        _main.CloseForReal();
        Exit();
    }
}
