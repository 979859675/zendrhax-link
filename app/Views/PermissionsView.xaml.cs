using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using MuseWindows.Controls;

namespace MuseWindows.Views;

/// <summary>Qué puede hacer Muse en este PC, con un selector por cada tipo de acción.</summary>
public sealed partial class PermissionsView : UserControl
{
    private EngineClient _engine = null!;
    private PermissionCard[] _cards = [];
    private bool _showingPause;
    private bool _showingProfile;
    private bool _savingProfile;

    public PermissionsView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        _cards = [RunCard, BrakeCard, AdminCard, ScreenCard, InputCard, ReadCard, WriteCard, HealthCard, ChatCard, ChatAdminCard, PauseTerminalsCard];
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
        engine.ProfilesChanged += ShowProfile;
        engine.Projects.CollectionChanged += (_, _) => ShowProjects();
        ShowModes();
        ShowProfile();
        ShowPause();
        ShowRulesHint();
        ShowProjects();
    }

    /// <summary>
    /// Lo normal mientras el motor no ha dicho otra cosa: preguntar, el estado del PC
    /// permitido, y actuar como administrador y usar el ratón y el teclado apagados.
    /// </summary>
    private string Saved(PermissionCard card) =>
        _engine.Permissions.TryGetValue(card.Command, out var mode) ? mode
        : card.AlwaysAsks || card.Command is "screen.input" or "chat.approve" or "chat.approve.admin" or "pause.terminals" ? "deny"
        : card.CanAsk ? "ask" : "allow";

    private void ShowModes()
    {
        foreach (var card in _cards)
        {
            card.Show(Saved(card));
        }
        ShowRisk();
        ShowAvailability();
    }

    /// <summary>El riesgo no se dice solo al encenderlo: queda a la vista mientras dure.</summary>
    private void ShowRisk()
    {
        var risk = PermissionProfiles.Risk(_engine.Permissions);
        RiskBar.Title = risk?.Title ?? "";
        RiskBar.Message = risk?.Message ?? "";
        RiskBar.IsOpen = risk is not null;
    }

    /// <summary>Quien apaga algo aquí tiene que saber en qué carpetas sigue valiendo otra cosa.</summary>
    private void ShowProjects()
    {
        var own = _engine.Projects.Where(project => project.Access != "general").Select(project => project.Name).ToList();
        ProjectsBar.Message = own.Count > 0 ? Loc.T("Estos proyectos tienen permisos propios, que valen por encima de lo que elijas aquí: {0}.", string.Join(", ", own)) : "";
        ProjectsBar.IsOpen = own.Count > 0;
    }

    private bool BrakeOn => !_engine.Permissions.TryGetValue("system.brake", out var brake) || brake == "allow";

    private void ShowAvailability()
    {
        // Los permisos los guarda el motor: sin él, los selectores no harían nada.
        var ready = _engine.CanChangePermissions;
        foreach (var card in _cards)
        {
            card.SetEnabled(ready);
        }
        OfflineBar.IsOpen = !ready && !_engine.SavingPermission;
        ProfileBox.IsEnabled = ready && _engine.Profiles.Count > 0;
        SaveProfileButton.IsEnabled = ready;
        // La pausa también la guarda el motor.
        PauseSwitch.IsEnabled = _engine.State is not (LinkState.Starting or LinkState.EngineMissing or LinkState.Stopped);
    }

    /// <summary>El perfil que coincide con los permisos de ahora; si no coincide ninguno, «Personalizado».</summary>
    private void ShowProfile()
    {
        _showingProfile = true;
        MineItem.Visibility = _engine.Profiles.Any(profile => profile.Id == PermissionProfiles.Mine)
            ? Visibility.Visible : Visibility.Collapsed;
        ProfileBox.SelectedItem = ProfileBox.Items.OfType<ComboBoxItem>()
            .FirstOrDefault(item => (string)item.Tag == _engine.Profile && item.Visibility == Visibility.Visible);
        _showingProfile = false;
        ProfileCard.Description = PermissionProfiles.About(_engine.Profile) + " " +
            Loc.T("Un perfil no cambia el chat, la vigilancia ni lo demás.");
        // Guardar solo tiene sentido cuando lo de ahora no es ya un perfil.
        SaveProfileButton.Visibility = _engine.Profile.Length == 0 && _engine.Profiles.Count > 0
            ? Visibility.Visible : Visibility.Collapsed;
        if (_savingProfile && _engine.Profile == PermissionProfiles.Mine)
        {
            _savingProfile = false;
            ProfileSavedBar.IsOpen = true;
        }
        else if (_engine.Profile != PermissionProfiles.Mine)
        {
            ProfileSavedBar.IsOpen = false;
        }
        ShowAvailability();
    }

    private void OnSaveProfile(object sender, RoutedEventArgs e)
    {
        _savingProfile = true;
        _engine.SaveMyProfile();
    }

    /// <summary>Aplicar un perfil: lo que quita permisos se aplica ya; lo que da más, se confirma enseñando qué cambia.</summary>
    private void OnProfileChosen(object sender, SelectionChangedEventArgs e)
    {
        if (_showingProfile || (ProfileBox.SelectedItem as ComboBoxItem)?.Tag is not string chosen) return;
        ChooseProfile(chosen);
    }

    public async void ChooseProfile(string chosen)
    {
        if (!_engine.CanChangePermissions) return;
        var profile = _engine.Profiles.FirstOrDefault(known => known.Id == chosen);
        if (profile is null || chosen == _engine.Profile)
        {
            ShowProfile();
            return;
        }
        var changes = PermissionProfiles.Changes(_engine.Permissions, profile.Modes);
        if (changes.Any(change => change.Widens) && !await ConfirmProfile(chosen, changes))
        {
            ShowProfile();
            return;
        }
        _engine.SetProfile(chosen);
    }

    private async Task<bool> ConfirmProfile(string profile, List<ProfileChange> changes)
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Cambiar al perfil «{0}»?", PermissionProfiles.Name(profile)),
            Content = new TextBlock
            {
                Text = Loc.T("Este perfil deja a Muse hacer más que ahora. Cambia esto:") + "\n\n" +
                    PermissionProfiles.Explain(changes) + "\n\n" +
                    (changes.Any(change => change is { Command: "system.run", To: "allow" })
                        ? PermissionProfiles.RunRisk(BrakeOn) + " " +
                          Loc.T("Con los comandos sin preguntar, Muse puede cambiar cualquier archivo de este PC, incluidos estos permisos.") + "\n\n"
                        : "") +
                    (changes.Any(change => change is { Command: "screen.input", To: "allow" })
                        ? PermissionProfiles.InputRisk() + "\n\n"
                        : "") +
                    Loc.T("«Sin preguntar» quiere decir que Muse lo hará sin que lo veas antes. " +
                          "Todo seguirá apareciendo en Actividad, y puedes cambiar de perfil cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Aplicar el perfil"),
            CloseButtonText = Loc.T("Cancelar"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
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
        ShowSectionNames();
    }

    /// <summary>Los nombres de las pestañas. Las que tienen lista dicen cuántas cosas hay, para no tener que entrar a mirar.</summary>
    private void ShowSectionNames()
    {
        ActionsTab.Text = Loc.T("Qué puede hacer");
        ChatTab.Text = Loc.T("Desde el chat");
        SessionsTab.Text = _engine.Sessions.Count > 0 ? Loc.T("Terminales ({0})", _engine.Sessions.Count) : Loc.T("Terminales");
        RulesTab.Text = _engine.Rules.Count > 0 ? Loc.T("Ya aceptado ({0})", _engine.Rules.Count) : Loc.T("Ya aceptado");
    }

    // El acceso directo y la pestaña comparten la misma lista y sus controladores.
    public void Open(bool sessions)
    {
        var general = sessions ? Visibility.Collapsed : Visibility.Visible;
        Heading.Text = sessions ? Loc.T("Terminales") : Loc.T("Permisos");
        Intro.Visibility = ProfileCard.Visibility = PauseCard.Visibility = Sections.Visibility = general;
        ProfileSavedBar.Visibility = RiskBar.Visibility = ProjectsBar.Visibility = general;
        if (sessions || Sections.SelectedItem == SessionsTab)
            Sections.SelectedItem = sessions ? SessionsTab : ActionsTab;
        Scroller.ChangeView(null, 0, null, true);
    }

    private void OnSectionChanged(SelectorBar sender, SelectorBarSelectionChangedEventArgs args)
    {
        var chosen = sender.SelectedItem;
        ActionsPanel.Visibility = chosen == ActionsTab ? Visibility.Visible : Visibility.Collapsed;
        ChatPanel.Visibility = chosen == ChatTab ? Visibility.Visible : Visibility.Collapsed;
        SessionsPanel.Visibility = chosen == SessionsTab ? Visibility.Visible : Visibility.Collapsed;
        RulesPanel.Visibility = chosen == RulesTab ? Visibility.Visible : Visibility.Collapsed;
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
            "deny" when card.Command == "system.brake" => await ConfirmBrakeOff(),
            "allow" when card.Command == "chat.approve" => await ConfirmChat(),
            "allow" when card.Command == "chat.approve.admin" => await ConfirmChatAdministrator(),
            "allow" when card.Command == "pause.terminals" && _engine.Paused && _engine.Sessions.Count > 0
                => await ConfirmCloseTerminalsNow(),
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

    /// <summary>Sin el freno, con los comandos sin preguntar nadie ve antes lo que no tiene vuelta atrás: se dice al apagarlo.</summary>
    private async Task<bool> ConfirmBrakeOff()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Dejar de preguntar lo que no tiene vuelta atrás?"),
            Content = new TextBlock
            {
                Text = Loc.T(
                    "Con esto apagado y los comandos en «sin preguntar», Muse podrá borrar carpetas enteras, formatear " +
                    "un disco o desinstalar programas sin que nadie lo vea antes.\n\n" +
                    "Las copias de 14 días solo cubren lo que Muse cambia con sus herramientas de archivos, no lo " +
                    "que borra un comando."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Apagarlo"),
            CloseButtonText = Loc.T("Dejarlo encendido"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
    }

    /// <summary>Encenderlo ya en pausa cierra las terminales abiertas en ese momento: se avisa antes.</summary>
    private async Task<bool> ConfirmCloseTerminalsNow()
    {
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = Loc.T("¿Cerrar ahora las terminales abiertas?"),
            Content = new TextBlock
            {
                Text = Loc.T("Muse está en pausa, así que al encenderlo se cierran ya las terminales que dejó abiertas, con lo que esté en marcha dentro. No se puede deshacer."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Cerrarlas"),
            CloseButtonText = Loc.T("Cancelar"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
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
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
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
                    "Para actuar como administrador hay un permiso aparte. Puedes apagarlo cuando quieras."),
                TextWrapping = TextWrapping.Wrap,
            },
            PrimaryButtonText = Loc.T("Activar"),
            CloseButtonText = Loc.T("Dejarlo apagado"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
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
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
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
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
    }

    /// <summary>Dejar de preguntar es lo único que quita protección: se confirma, con «seguir preguntando» por defecto.</summary>
    private async Task<bool> ConfirmWithoutAsking(PermissionCard card)
    {
        var what = card.Command switch
        {
            "system.run" => Loc.T(
                "Muse podrá ejecutar cualquier comando en tu PC sin que lo veas antes: " +
                "abrir programas, borrar archivos o cambiar ajustes.") + "\n\n" +
                PermissionProfiles.RunRisk(BrakeOn) + "\n\n" + Loc.T(
                "Con los comandos sin preguntar, Muse puede cambiar cualquier archivo de este PC, incluidos estos permisos."),
            "screen.capture" => Loc.T(
                "Muse podrá mirar tu pantalla cuando quiera, sin avisarte antes. Verá lo que tengas a la vista " +
                "en ese momento, también lo privado."),
            "screen.input" => Loc.T(
                "Muse podrá hacer clic y escribir en tus programas sin que lo veas antes, como si fueras tú. " +
                "Podrás pararlo moviendo el ratón.") + "\n\n" + PermissionProfiles.InputRisk(),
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
            CloseButtonText = Saved(card) == "deny" ? Loc.T("Dejarlo apagado") : Loc.T("Seguir preguntando"),
            DefaultButton = ContentDialogButton.Close,
        };
        return await dialog.ShowThemed() == ContentDialogResult.Primary;
    }

    private void OnForgetRule(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is AllowRule rule)
        {
            _engine.ForgetRule(rule);
        }
    }
}
