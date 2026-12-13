using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using MuseWindows.Controls;

namespace MuseWindows.Views;

/// <summary>Qué puede hacer Muse en este PC, con un interruptor por cada tipo de acción.</summary>
public sealed partial class PermissionsView : UserControl
{
    private EngineClient _engine = null!;
    private PermissionCard[] _cards = [];
    private bool _showingPause;

    public PermissionsView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _cards = [RunCard, AdminCard, ScreenCard, InputCard, ReadCard, WriteCard, HealthCard, ChatCard, ChatAdminCard];
        foreach (var card in _cards)
        {
            card.ModeRequested += OnModeRequested;
        }
        RulesList.ItemsSource = engine.Rules;
        engine.Rules.CollectionChanged += (_, _) => ShowRulesHint();
        SessionsList.ItemsSource = engine.Sessions;
        engine.Sessions.CollectionChanged += (_, _) => ShowRulesHint();
        engine.PermissionsChanged += ShowModes;
        engine.StatusChanged += ShowAvailability;
        engine.PauseChanged += ShowPause;
        ShowModes();
        ShowPause();
        ShowRulesHint();
    }

    /// <summary>
    /// Lo normal mientras el motor no ha dicho otra cosa: preguntar, el estado del PC
    /// permitido, y actuar como administrador y usar el ratón y el teclado apagados.
    /// </summary>
    private string Saved(PermissionCard card) =>
        _engine.Permissions.TryGetValue(card.Command, out var mode) ? mode
        : card.AlwaysAsks || card.Command is "screen.input" or "chat.approve" or "chat.approve.admin" ? "deny"
        : card.CanAsk ? "ask" : "allow";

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
        var ready = _engine.Permissions.Count > 0 && !_engine.SavingPermission &&
                    _engine.State is not (LinkState.Starting or LinkState.EngineMissing or LinkState.Stopped);
        foreach (var card in _cards)
        {
            card.SetEnabled(ready);
        }
        OfflineBar.IsOpen = !ready && !_engine.SavingPermission;
        // La pausa también la guarda el motor.
        PauseSwitch.IsEnabled = _engine.State is not (LinkState.Starting or LinkState.EngineMissing or LinkState.Stopped);
    }

    private void ShowPause()
    {
        _showingPause = true;
        PauseSwitch.IsOn = _engine.Paused;
        _showingPause = false;
    }

    private void OnPauseToggled(object sender, RoutedEventArgs e)
    {
        if (!_showingPause)
        {
            _engine.SetPaused(PauseSwitch.IsOn);
        }
    }

    private void ShowRulesHint()
    {
        NoRulesText.Visibility = _engine.Rules.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        NoSessionsText.Visibility = _engine.Sessions.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    private void OnViewSession(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is MuseSession session)
        {
            TerminalWindow.Show(_engine, session);
        }
    }

    private void OnStopSession(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is MuseSession session)
        {
            _engine.StopSession(session.Name);
        }
    }

    private async void OnModeRequested(PermissionCard card, string mode)
    {
        var confirmed = mode switch
        {
            "ask" when card.AlwaysAsks => await ConfirmAdministrator(),
            "ask" when card.Command == "screen.input" && Saved(card) == "deny" => await ConfirmInput(),
            "allow" when card.Command == "chat.approve" => await ConfirmChat(),
            "allow" when card.Command == "chat.approve.admin" => await ConfirmChatAdministrator(),
            "allow" when card.CanAsk => await ConfirmWithoutAsking(card),
            _ => true,
        };
        if (!confirmed)
        {
            card.Show(Saved(card));
            return;
        }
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

    /// <summary>Responder por el chat es menos seguro que hacerlo en el PC: se explica antes de encenderlo.</summary>
    private async Task<bool> ConfirmChat()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Responder a los permisos desde el chat?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Cuando Muse necesite un permiso te lo pedirá él en el chat, al momento, y no saldrá la ventana del PC. " +
                    "Si tu siguiente mensaje es «sí» o «no», valdrá como pulsar el botón.\n\n" +
                    "Aprobarás lo que Muse te cuente, con sus palabras: la app no puede comprobar que lo describa " +
                    "bien, así que es menos seguro que responder en el PC. Lo que se ejecute queda en Actividad. " +
                    "Para actuar como administrador hay un interruptor aparte. Puedes apagarlo cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Activar"),
            CloseButtonText = Loc.T("Dejarlo apagado"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    /// <summary>Un «sí» en el chat a un cambio como administrador: lo más abierto que se puede dejar esto.</summary>
    private async Task<bool> ConfirmChatAdministrator()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Aprobar también administrador desde el chat?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Como administrador, un comando puede cambiar cualquier cosa de este PC. Con esto encendido, " +
                    "tu «sí» en el chat bastará para que se ejecute, sin la ventana de Muse en el PC.\n\n" +
                    "Aprobarás lo que Muse te cuente, no el comando exacto. Si Windows está configurado para " +
                    "pedir confirmación, su aviso seguirá saliendo en el PC; si no lo está, tu «sí» será lo único " +
                    "que haya por medio. El comando que se ejecute queda en Actividad. Puedes apagarlo cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Activar"),
            CloseButtonText = Loc.T("Dejarlo apagado"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    /// <summary>Con el ratón y el teclado Muse actúa como el dueño en cualquier programa: se explica antes de encenderlo.</summary>
    private async Task<bool> ConfirmInput()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Dejar que Muse use el ratón y el teclado?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Muse podrá hacer clic y escribir en tus programas como si fueras tú: enviar un mensaje, " +
                    "aceptar un aviso, comprar o borrar algo.\n\n" +
                    "Te preguntará antes de cada acción y verás qué va a hacer. Mientras actúa, puedes pararlo " +
                    "moviendo el ratón. Puedes apagarlo cuando quieras."),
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
            "screen.input" => Loc.T(
                "Muse podrá hacer clic y escribir en tus programas sin que lo veas antes, como si fueras tú. " +
                "Podrás pararlo moviendo el ratón."),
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
