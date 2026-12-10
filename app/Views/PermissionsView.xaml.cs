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
        Loc.Apply(Content);
    }

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _cards = [RunCard, AdminCard, ScreenCard, ReadCard, WriteCard, HealthCard];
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

    /// <summary>
    /// Lo normal mientras el motor no ha dicho otra cosa: preguntar, el estado del PC
    /// permitido y actuar como administrador apagado.
    /// </summary>
    private string Saved(PermissionCard card) =>
        _engine.Permissions.TryGetValue(card.Command, out var mode) ? mode
        : card.AlwaysAsks ? "deny" : card.CanAsk ? "ask" : "allow";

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
        var confirmed = mode switch
        {
            "ask" when card.AlwaysAsks => await ConfirmAdministrator(),
            "allow" when card.CanAsk => await ConfirmWithoutAsking(card),
            _ => true,
        };
        if (!confirmed)
        {
            card.Show(Saved(card));
            return;
        }
        card.Show(mode);
        _engine.SetPermission(card.Command, mode);
    }

    /// <summary>Como administrador Muse llega a todo el PC: se explica antes de encenderlo.</summary>
    private async Task<bool> ConfirmAdministrator()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Dejar que Muse actúe como administrador?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Como administrador, un comando puede cambiar cualquier cosa de este PC: instalar o quitar " +
                    "programas, cambiar ajustes de Windows o tocar archivos de otras personas que lo usan.\n\n" +
                    "Nada se hará sin ti. Verás cada petición en una ventana de Muse y, si la aceptas, " +
                    "Windows te pedirá confirmación otra vez. Puedes apagarlo cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Activar"),
            CloseButtonText = Loc.T("Dejarlo apagado"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    /// <summary>Dejar de preguntar es lo único que quita protección: se confirma, con «seguir preguntando» por defecto.</summary>
    private async Task<bool> ConfirmWithoutAsking(PermissionCard card)
    {
        var what = card.Command switch
        {
            "system.run" => Loc.T(
                "Muse podrá ejecutar cualquier comando en tu PC sin que lo veas antes: " +
                "abrir programas, borrar archivos o cambiar ajustes."),
            "screen.capture" => Loc.T(
                "Muse podrá mirar tu pantalla cuando quiera, sin avisarte antes. Verá lo que tengas a la vista " +
                "en ese momento, también lo privado."),
            "file.write" => Loc.T("Muse podrá crear y cambiar cualquier archivo tuyo sin que lo veas antes."),
            _ => Loc.T("Muse podrá leer cualquier archivo tuyo sin que lo veas antes."),
        };
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Dejar de preguntar?"),
            Content = new TextBlock
            {
                Text = what + "\n\n" + Loc.T(
                    "Todo lo que haga seguirá apareciendo en Actividad, y puedes volver a activar la pregunta cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Dejar de preguntar"),
            CloseButtonText = Loc.T("Seguir preguntando"),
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
