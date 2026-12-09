using System.Diagnostics;
using System.Reflection;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace MuseWindows.Views;

/// <summary>Ajustes generales de la app y el estado de la conexión de este PC con Muse.</summary>
public sealed partial class SettingsView : UserControl
{
    private EngineClient _engine = null!;
    private bool _showing;

    public SettingsView()
    {
        InitializeComponent();
    }

    /// <summary>El usuario quiere abrir «Primeros pasos».</summary>
    public event Action? SetupRequested;

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _showing = true;
        StartupSwitch.IsOn = AppSettings.StartWithWindows;
        TraySwitch.IsOn = AppSettings.KeepInTray;
        _showing = false;
        var version = Assembly.GetExecutingAssembly().GetName().Version;
        VersionText.Text = $"Muse para Windows {version?.ToString(3)}. App de la comunidad; no es un producto oficial de Meta.";
        engine.StatusChanged += ShowConnection;
        engine.SetupChanged += ShowConnection;
        ShowConnection();
    }

    private void ShowConnection()
    {
        ConnectionCard.Description = string.IsNullOrEmpty(_engine.NodeId)
            ? _engine.StatusText
            : $"{_engine.StatusText} · Dispositivo {_engine.NodeId}";
        var help = _engine.State switch
        {
            LinkState.NotPaired =>
                "Este PC todavía no está vinculado a tu cuenta de Muse. Abre «Token y vinculación» para ver cómo se hace.",
            LinkState.EngineMissing =>
                "Falta una parte de la aplicación (el motor). Vuelve a instalar Muse para Windows.",
            _ => "",
        };
        HelpBar.Message = help;
        HelpBar.IsOpen = help.Length > 0;
        UnpairCard.Visibility = _engine.Paired ? Visibility.Visible : Visibility.Collapsed;
    }

    private void OnOpenSetup(object sender, RoutedEventArgs e) => SetupRequested?.Invoke();

    private async void OnUnpair(object sender, RoutedEventArgs e)
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = "¿Desvincular este PC?",
            Content = new TextBlock
            {
                Text = "Muse dejará de poder usar este PC. Para volver a usarlo tendrás que vincularlo otra vez " +
                       "con el móvil.\n\nQuítalo también en la app de Muse: Ajustes › Dispositivos.",
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = "Desvincular",
            CloseButtonText = "Cancelar",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await dialog.ShowAsync() == ContentDialogResult.Primary)
        {
            _engine.Unpair();
        }
    }

    private void OnStartupToggled(object sender, RoutedEventArgs e)
    {
        if (_showing)
        {
            return;
        }
        AppSettings.StartWithWindows = StartupSwitch.IsOn;
        // Si Windows no dejó guardarlo, el interruptor vuelve a decir la verdad.
        _showing = true;
        StartupSwitch.IsOn = AppSettings.StartWithWindows;
        _showing = false;
    }

    private void OnTrayToggled(object sender, RoutedEventArgs e)
    {
        if (!_showing)
        {
            AppSettings.KeepInTray = TraySwitch.IsOn;
        }
    }

    private void OnReconnect(object sender, RoutedEventArgs e) => _engine.Restart();

    private void OnOpenLogs(object sender, RoutedEventArgs e) =>
        Process.Start(new ProcessStartInfo("explorer.exe") { ArgumentList = { Paths.Data } });

    private void OnQuit(object sender, RoutedEventArgs e) => ((App)Application.Current).Quit();
}
