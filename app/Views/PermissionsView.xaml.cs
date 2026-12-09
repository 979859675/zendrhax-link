using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using MuseWindows.Controls;

namespace MuseWindows.Views;

/// <summary>Qué puede hacer Muse en este PC, con un interruptor por cada tipo de acción.</summary>
public sealed partial class PermissionsView : UserControl
{
    private EngineClient _engine = null!;
    private PermissionCard[] _cards = [];

    public PermissionsView()
    {
        InitializeComponent();
    }

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _cards = [RunCard, ReadCard, WriteCard, HealthCard];
        foreach (var card in _cards)
        {
            card.ModeRequested += OnModeRequested;
        }
        RulesList.ItemsSource = engine.Rules;
        engine.Rules.CollectionChanged += (_, _) => ShowRulesHint();
        engine.PermissionsChanged += ShowModes;
        engine.StatusChanged += ShowAvailability;
        ShowModes();
        ShowRulesHint();
    }

    /// <summary>Lo normal mientras el motor no ha dicho otra cosa: preguntar, y el estado del PC permitido.</summary>
    private string Saved(PermissionCard card) =>
        _engine.Permissions.TryGetValue(card.Command, out var mode) ? mode : card.CanAsk ? "ask" : "allow";

    private void ShowModes()
    {
        foreach (var card in _cards)
        {
            card.Show(Saved(card));
        }
        ShowAvailability();
    }

    private void ShowAvailability()
    {
        // Los permisos los guarda el motor: sin él, los interruptores no harían nada.
        var ready = _engine.Permissions.Count > 0 &&
                    _engine.State is not (LinkState.Starting or LinkState.EngineMissing or LinkState.Stopped);
        foreach (var card in _cards)
        {
            card.SetEnabled(ready);
        }
        OfflineBar.IsOpen = !ready;
    }

    private void ShowRulesHint() =>
        NoRulesText.Visibility = _engine.Rules.Count == 0 ? Visibility.Visible : Visibility.Collapsed;

    private async void OnModeRequested(PermissionCard card, string mode)
    {
        if (mode == "allow" && card.CanAsk && !await ConfirmWithoutAsking(card))
        {
            card.Show(Saved(card));
            return;
        }
        card.Show(mode);
        _engine.SetPermission(card.Command, mode);
    }

    /// <summary>Dejar de preguntar es lo único que quita protección: se confirma, con «seguir preguntando» por defecto.</summary>
    private async Task<bool> ConfirmWithoutAsking(PermissionCard card)
    {
        var what = card.Command switch
        {
            "system.run" => "Muse podrá ejecutar cualquier comando en tu PC sin que lo veas antes: " +
                            "abrir programas, borrar archivos o cambiar ajustes.",
            "file.write" => "Muse podrá crear y cambiar cualquier archivo tuyo sin que lo veas antes.",
            _ => "Muse podrá leer cualquier archivo tuyo sin que lo veas antes.",
        };
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = "¿Dejar de preguntar?",
            Content = new TextBlock
            {
                Text = what + "\n\nTodo lo que haga seguirá apareciendo en Actividad, y puedes volver a activar la pregunta cuando quieras.",
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = "Dejar de preguntar",
            CloseButtonText = "Seguir preguntando",
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    private void OnForgetRule(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is AllowRule rule)
        {
            _engine.ForgetRule(rule);
        }
    }
}
