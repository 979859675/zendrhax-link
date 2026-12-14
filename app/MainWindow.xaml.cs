using Microsoft.UI;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.Web.WebView2.Core;

namespace MuseWindows;

/// <summary>
/// La ventana principal: el chat oficial de Muse y, en el menú de la izquierda,
/// la actividad, los permisos y la configuración.
/// </summary>
public sealed partial class MainWindow : Window
{
    private const string ChatAddress = "https://muse.ai";

    // Lo que tarda en soltarse el chat con la ventana cerrada: reabrirla enseguida no lo recarga.
    private static readonly TimeSpan ReleaseAfter = TimeSpan.FromSeconds(60);

    private readonly EngineClient _engine;
    private readonly Microsoft.UI.Dispatching.DispatcherQueueTimer _releaseTimer;
    private WebView2? _web;
    private bool _closeForReal;
    private bool _setupOffered;

    public MainWindow(EngineClient engine)
    {
        _engine = engine;
        InitializeComponent();
        Loc.Apply(Content);
        _releaseTimer = DispatcherQueue.CreateTimer();
        _releaseTimer.Interval = ReleaseAfter;
        _releaseTimer.IsRepeating = false;
        _releaseTimer.Tick += (_, _) => ReleaseChat();

        ExtendsContentIntoTitleBar = true;
        SetTitleBar(AppTitleBar);
        AppWindow.TitleBar.PreferredHeightOption = TitleBarHeightOption.Tall;
        AppWindow.SetIcon(Paths.Icon);
        Win32.ResizeAndCenter(this, 1180, 820);
        AppWindow.Closing += OnClosing;

        ActivityPage.Initialize(engine);
        PermissionsPage.Initialize(engine);
        ProjectsPage.Initialize(engine, this);
        WatchPage.Initialize(engine);
        SettingsPage.Initialize(engine);
        DiagnosisPage.Initialize(engine);
        DiagnosisPage.PageRequested += Show;
        SetupPage.Initialize(engine);
        SetupPage.ChatRequested += () => Show("chat");
        SetupPage.GuideRequested += () => ShowGuide(true);
        GuidePage.BackRequested += () => ShowGuide(false);
        SettingsPage.SetupRequested += () => Show("setup");
        engine.SetupChanged += OnSetupChanged;
        engine.StatusChanged += ShowStatus;
        engine.PermissionsChanged += ShowPermissionStatus;
        engine.PauseChanged += ShowPause;
        ShowStatus();
        ShowPause();
        Show("chat");
    }

    /// <summary>Abre una página: "chat", "setup", "activity", "permissions", "projects", "watch", "diagnosis" o "settings".</summary>
    public void Show(string page)
    {
        if (page == "setup")
        {
            SetupItem.Visibility = Visibility.Visible;
        }
        Nav.SelectedItem = page switch
        {
            "setup" => SetupItem,
            "activity" => ActivityItem,
            "permissions" => PermissionsItem,
            "projects" => ProjectsItem,
            "watch" => WatchItem,
            "diagnosis" => DiagnosisItem,
            "settings" => SettingsItem,
            _ => ChatItem,
        };
    }

    /// <summary>True si el usuario tiene el chat a la vista: la ventana delante y en la página de Muse.</summary>
    public bool ChatInFront =>
        AppWindow.IsVisible && ReferenceEquals(Nav.SelectedItem, ChatItem) &&
        Win32.GetForegroundWindow() == Win32.Handle(this);

    /// <summary>True si el usuario tiene Configuración a la vista.</summary>
    public bool SettingsInFront =>
        AppWindow.IsVisible && ReferenceEquals(Nav.SelectedItem, SettingsItem) &&
        Win32.GetForegroundWindow() == Win32.Handle(this);

    /// <summary>La ventana se va a mostrar: el chat vuelve si se había soltado.</summary>
    public void Reveal()
    {
        _releaseTimer.Stop();
        if (_web is null)
        {
            _web = new WebView2 { Source = new Uri(ChatAddress) };
            _web.CoreWebView2Initialized += OnChatReady;
            WebHost.Children.Add(_web);
        }
    }

    private static void OnChatReady(WebView2 sender, CoreWebView2InitializedEventArgs args)
    {
        if (args.Exception is null && sender.CoreWebView2 is { } chat)
        {
            chat.NewWindowRequested += OnNewWindow;
        }
    }

    /// <summary>
    /// Un enlace externo del chat se abre en el navegador del dueño. Sin esto, el
    /// navegador interno abre una ventana suelta que no tiene sus sesiones.
    /// </summary>
    private static void OnNewWindow(CoreWebView2 sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        var features = args.WindowFeatures;
        var target = ChatLinks.Outside(args.Uri, args.IsUserInitiated, features.HasSize || features.HasPosition);
        if (target is null)
        {
            return;
        }
        try
        {
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(target) { UseShellExecute = true });
            args.Handled = true;
        }
        catch (Exception error) when (error is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            // Sin navegador que lo abra, se queda como antes: en una ventana de la app.
            Paths.LogAppError(error);
        }
    }

    /// <summary>Suelta el chat (y la memoria de su navegador) mientras la ventana sigue cerrada.</summary>
    private void ReleaseChat()
    {
        if (_web is null || AppWindow.IsVisible)
        {
            return;
        }
        WebHost.Children.Clear();
        _web.Close();
        _web = null;
    }

    public void ShowShutdown()
    {
        Nav.IsEnabled = false;
        RetrySave.Visibility = Visibility.Collapsed;
        SaveNotice.Severity = InfoBarSeverity.Informational;
        SaveNotice.Message = Loc.T("Cerrando Zendrhax Link y finalizando las tareas pendientes…");
        SaveNotice.IsOpen = true;
    }

    private void RetryPermission(object sender, RoutedEventArgs args) => _engine.RetryPermission();

    private void ResumeMuse(object sender, RoutedEventArgs args) => _engine.SetPaused(false);

    private void ShowPause() => PauseNotice.IsOpen = _engine.Paused;

    private void ShowPermissionStatus()
    {
        if (!Nav.IsEnabled) return;
        RetrySave.Visibility = ShowIf(_engine.PermissionError && _engine.Permissions.Count > 0);
        SaveNotice.Severity = _engine.SavingPermission ? InfoBarSeverity.Informational : InfoBarSeverity.Warning;
        SaveNotice.Message = _engine.SavingPermission ? Loc.T("Guardando permiso…")
            : Loc.T("No se confirmó el permiso. Reintenta antes de cerrar. Al reiniciar se usarán los últimos permisos guardados.");
        SaveNotice.IsOpen = _engine.SavingPermission || _engine.PermissionError;
    }

    public void CloseForReal()
    {
        _closeForReal = true;
        Close();
    }

    private void OnClosing(AppWindow sender, AppWindowClosingEventArgs args)
    {
        if (_closeForReal)
        {
            return;
        }
        args.Cancel = true;
        if (AppSettings.KeepInTray)
        {
            sender.Hide();
            _releaseTimer.Start();
        }
        else
        {
            ((App)Application.Current).Quit();
        }
    }

    private void OnSelectionChanged(NavigationView sender, NavigationViewSelectionChangedEventArgs args)
    {
        var page = (args.SelectedItem as NavigationViewItem)?.Tag as string ?? "chat";
        WebHost.Visibility = ShowIf(page == "chat");
        ActivityPage.Visibility = ShowIf(page == "activity");
        PermissionsPage.Visibility = ShowIf(page == "permissions");
        ProjectsPage.Visibility = ShowIf(page == "projects");
        WatchPage.Visibility = ShowIf(page == "watch");
        SettingsPage.Visibility = ShowIf(page == "settings");
        DiagnosisPage.Visibility = ShowIf(page == "diagnosis");
        if (page == "diagnosis")
        {
            DiagnosisPage.Open();
        }
        ReloadItem.Visibility = ShowIf(page == "chat");
        SetupPage.Visibility = ShowIf(page == "setup");
        GuidePage.Visibility = Visibility.Collapsed;
        // «Primeros pasos» solo ocupa sitio en el menú mientras hace falta o está abierta.
        SetupItem.Visibility = ShowIf(page == "setup" || _engine.NeedsSetup);
    }

    /// <summary>La guía para vincular ocupa el sitio de «Primeros pasos» mientras se lee.</summary>
    private void ShowGuide(bool shown)
    {
        if (shown)
        {
            GuidePage.Open();
        }
        GuidePage.Visibility = ShowIf(shown);
        SetupPage.Visibility = ShowIf(!shown);
    }

    private void OnSetupChanged()
    {
        if (_engine.NeedsSetup)
        {
            SetupItem.Visibility = Visibility.Visible;
            if (!_setupOffered)
            {
                // Un PC sin configurar empieza por aquí, no por un chat que aún no puede usarlo.
                _setupOffered = true;
                Show("setup");
            }
        }
    }

    private void OnItemInvoked(NavigationView sender, NavigationViewItemInvokedEventArgs args)
    {
        if (ReferenceEquals(args.InvokedItemContainer, ReloadItem))
        {
            // Recién creado, el navegador aún no está listo y recargar lanza: ya está cargando, no hay nada que hacer.
            if (_web is { CoreWebView2: not null } web)
            {
                try
                {
                    web.Reload();
                }
                catch (Exception error) when (error is InvalidOperationException or System.Runtime.InteropServices.COMException)
                {
                }
            }
        }
    }

    private static Visibility ShowIf(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    private void ShowStatus()
    {
        StatusText.Text = _engine.StatusText;
        StatusDot.Fill = new SolidColorBrush(_engine.State switch
        {
            LinkState.Connected when _engine.Paused => Colors.Goldenrod,
            LinkState.Connected => Colors.MediumSeaGreen,
            LinkState.Starting or LinkState.Connecting => Colors.Goldenrod,
            _ => Colors.IndianRed,
        });
    }
}
