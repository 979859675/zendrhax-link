using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using MuseWindows.Controls;

namespace MuseWindows.Views;

/// <summary>De qué se entera Muse sin que se lo digan: lo que el PC vigila y lo que Muse le encargó.</summary>
public sealed partial class WatchView : UserControl
{
    private EngineClient _engine = null!;
    private PermissionCard[] _cards = [];

    public WatchView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _cards = [NoticeCard, ActCard, DiskCard, CrashCard, DownloadsCard, RestartCard];
        foreach (var card in _cards)
        {
            card.ModeRequested += OnModeRequested;
        }
        PresenceCard.ModeRequested += OnPresenceRequested;
        PresenceAppCard.ModeRequested += OnPresenceRequested;
        WatchesList.ItemsSource = engine.Watches;
        engine.Watches.CollectionChanged += (_, _) => ShowWatchesHint();
        engine.PermissionsChanged += ShowModes;
        engine.StatusChanged += ShowAvailability;
        ShowModes();
        ShowWatchesHint();
    }

    /// <summary>Mientras el motor no diga otra cosa: los encargos de Muse permitidos y lo demás apagado.</summary>
    private string Saved(PermissionCard card) =>
        _engine.Permissions.TryGetValue(card.Command, out var mode) ? mode
        : card.Command is "pc.notice" or "device.presence" ? "allow" : "deny";

    private void ShowModes()
    {
        foreach (var card in _cards)
        {
            card.Show(Saved(card));
        }
        PresenceCard.Show(Saved(PresenceCard));
        PresenceAppCard.Show(Saved(PresenceAppCard));
        ShowAvailability();
    }

    private void ShowAvailability()
    {
        // Los interruptores los guarda el motor: sin él no harían nada. Y sin «Avisar a Muse» no sale ningún aviso.
        var ready = _engine.Permissions.Count > 0 &&
                    _engine.State is not (LinkState.Starting or LinkState.EngineMissing or LinkState.Stopped);
        var telling = Saved(NoticeCard) != "deny";
        foreach (var card in _cards)
        {
            card.SetEnabled(ready && (telling || ReferenceEquals(card, NoticeCard)));
        }
        // Qué programa hay delante solo tiene sentido si Muse puede saber si estás.
        PresenceCard.SetEnabled(ready);
        PresenceAppCard.SetEnabled(ready && Saved(PresenceCard) != "deny");
        OfflineBar.IsOpen = !ready;
        // Lo arriesgado se ve sin tener que leer el interruptor.
        ActingBar.IsOpen = telling && Saved(ActCard) == "allow";
    }

    private void ShowWatchesHint() =>
        NoWatchesText.Visibility = _engine.Watches.Count == 0 ? Visibility.Visible : Visibility.Collapsed;

    private void OnCancelWatch(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is Watch watch)
        {
            _engine.CancelWatch(watch);
        }
    }

    private void OnPresenceRequested(PermissionCard card, string mode)
    {
        card.Show(mode);
        _engine.SetPermission(card.Command, mode);
        if (ReferenceEquals(card, PresenceCard))
        {
            PresenceAppCard.SetEnabled(mode != "deny");
        }
    }

    private async void OnModeRequested(PermissionCard card, string mode)
    {
        if (mode == "allow" && card.Command == "sense.act" && !await ConfirmActing())
        {
            card.Show(Saved(card));
            return;
        }
        card.Show(mode);
        _engine.SetPermission(card.Command, mode);
        if (ReferenceEquals(card, ActCard))
        {
            ActingBar.IsOpen = mode == "allow";
        }
    }

    /// <summary>Ante un aviso del PC, Muse deja de preguntar y resuelve él: se explica antes de encenderlo.</summary>
    private async Task<bool> ConfirmActing()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Dejar que Muse actúe por su cuenta?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Con esto encendido, cuando el PC le avise de algo Muse podrá resolverlo sin preguntarte: cerrar programas, borrar o mover archivos, o lo que le dejen hacer tus permisos. Te contará después lo que hizo y quedará en Actividad.\n\n" +
                    "Solo afecta a los avisos de esta sección. Puedes apagarlo cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Activar"),
            CloseButtonText = Loc.T("Dejarlo apagado"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }
}
