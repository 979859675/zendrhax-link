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
        Loc.Apply(Content);
    }

    /// <summary>El usuario quiere abrir «Primeros pasos».</summary>
    public event Action? SetupRequested;

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _showing = true;
        StartupSwitch.IsOn = AppSettings.StartWithWindows;
        TraySwitch.IsOn = AppSettings.KeepInTray;
        NotifySwitch.IsOn = AppSettings.NotifyMessages;
        LanguageBox.SelectedItem = LanguageBox.Items.OfType<ComboBoxItem>()
            .First(item => (string)item.Tag == AppSettings.Language);
        _showing = false;
        var assembly = Assembly.GetExecutingAssembly();
        var version = assembly.GetName().Version?.ToString(3) ?? "";
        var built = assembly.GetCustomAttributes<AssemblyMetadataAttribute>()
            .FirstOrDefault(data => data.Key == "BuildTime")?.Value;
        if (DateTimeOffset.TryParse(built, System.Globalization.CultureInfo.InvariantCulture,
                System.Globalization.DateTimeStyles.AssumeUniversal, out var when))
        {
            version = Loc.T("{0} (compilada el {1})", version, Loc.DayAndTime(when));
        }
        VersionText.Text = Loc.T("Zendrhax Link {0}. App de la comunidad para Muse; no es un producto oficial de Meta.",
            version) + "\n" + Loc.T("Hecho por Zendrhax.");
        engine.StatusChanged += ShowConnection;
        engine.SetupChanged += ShowConnection;
        ShowConnection();
    }

    private void ShowConnection()
    {
        ConnectionCard.Description = string.IsNullOrEmpty(_engine.NodeId)
            ? _engine.StatusText
            : Loc.T("{0} · Dispositivo {1}", _engine.StatusText, _engine.NodeId);
        var help = _engine.State switch
        {
            LinkState.NotPaired => Loc.T(
                "Este PC todavía no está vinculado a tu cuenta de Muse. Abre «Token y vinculación» para ver cómo se hace."),
            LinkState.EngineMissing => Loc.T(
                "Falta una parte de la aplicación (el motor). Vuelve a instalar Zendrhax Link."),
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
            Title = Loc.T("¿Desvincular este PC?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Muse dejará de poder usar este PC. Para volver a usarlo tendrás que vincularlo otra vez " +
                    "con el móvil.\n\nQuítalo también en la app de Muse: Ajustes › Dispositivos."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Desvincular"),
            CloseButtonText = Loc.T("Cancelar"),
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

    private void OnNotifyToggled(object sender, RoutedEventArgs e)
    {
        if (!_showing)
        {
            AppSettings.NotifyMessages = NotifySwitch.IsOn;
        }
    }

    /// <summary>El idioma se elige al arrancar: cambiarlo ofrece reiniciar la app.</summary>
    private async void OnLanguageChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_showing || (LanguageBox.SelectedItem as ComboBoxItem)?.Tag is not string chosen)
        {
            return;
        }
        AppSettings.Language = chosen;
        var before = Loc.Language;
        Loc.Use(chosen);
        var after = Loc.Language;
        Loc.Use(before);        // la app sigue en el idioma con el que arrancó hasta reiniciarse
        if (after == before)
        {
            return;
        }
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Reiniciar Muse para cambiar el idioma?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "El idioma nuevo se aplica al reiniciar la app. Tu PC se desconecta de Muse unos segundos " +
                    "y las terminales que Muse tenga abiertas se cierran."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Reiniciar ahora"),
            CloseButtonText = Loc.T("Más tarde"),
            DefaultButton = ContentDialogButton.Primary,
        };
        if (await dialog.ShowAsync() == ContentDialogResult.Primary)
        {
            ((App)Application.Current).RestartApp();
        }
    }

    private void OnReconnect(object sender, RoutedEventArgs e) => _engine.Restart();

    private void OnOpenLogs(object sender, RoutedEventArgs e) =>
        Process.Start(new ProcessStartInfo("explorer.exe") { ArgumentList = { Paths.Data } });

    private void OnQuit(object sender, RoutedEventArgs e) => ((App)Application.Current).Quit();
}
