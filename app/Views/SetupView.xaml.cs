using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;

namespace MuseWindows.Views;

/// <summary>
/// La primera configuración: guardar el token de Muse y saber si el PC está
/// vinculado. La vinculación se hace fuera de la app (ver docs/vincular.html):
/// Windows no puede emitir el anuncio Bluetooth que la app de Muse busca.
/// </summary>
public sealed partial class SetupView : UserControl
{
    private const string TokenPage = "https://gadgets.muse.ai/settings/sdk-tokens";

    private EngineClient _engine = null!;
    private bool _changingToken;
    private bool _savingToken;
    private bool _checking;
    private string _pairProblem = "";

    public SetupView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    /// <summary>El usuario quiere ir al chat de Muse.</summary>
    public event Action? ChatRequested;

    /// <summary>El usuario quiere leer la guía para vincular el PC.</summary>
    public event Action? GuideRequested;

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        engine.SetupChanged += OnSetupChanged;
        engine.StatusChanged += Show;
        engine.TokenSaved += OnTokenSaved;
        Show();
    }

    private void Show()
    {
        var ready = _engine.SetupKnown;
        IntroText.Text = Loc.T(!ready
            ? "Un momento, la app está arrancando…"
            : _engine.NeedsSetup
                ? "Dos pasos para que Muse pueda usar este PC. Solo se hacen una vez."
                : "Este PC ya está listo. Desde aquí puedes cambiar el token.");

        // Paso 1
        var editing = ready && (!_engine.HasToken || _changingToken);
        Badge(TokenBadge, TokenBadgeText, "1", _engine.HasToken);
        TokenDonePanel.Visibility = ShowIf(ready && !editing);
        TokenEditPanel.Visibility = ShowIf(editing);
        CancelTokenButton.Visibility = ShowIf(_engine.HasToken);
        TokenBox.IsEnabled = !_savingToken;
        SaveTokenButton.IsEnabled = !_savingToken && TokenBox.Password.Trim().Length > 0;

        // Paso 2
        var done = _engine.Paired;
        var guide = Paths.PairingGuide() is not null;
        Badge(PairBadge, PairBadgeText, "2", done);
        PairDonePanel.Visibility = ShowIf(ready && done);
        PairIdlePanel.Visibility = ShowIf(ready && !done);
        PairNeedsToken.Visibility = ShowIf(!_engine.HasToken);
        GuideButton.Visibility = ShowIf(guide);
        GuideLink.Visibility = ShowIf(guide);
        CheckButton.IsEnabled = !_checking;
        PairProblem.Message = _pairProblem;
        PairProblem.IsOpen = _pairProblem.Length > 0;
        PairDoneText.Text = _engine.State == LinkState.Connected
            ? Loc.T("Vinculado. {0}.", _engine.StatusText)
            : Loc.T("Este PC ya está vinculado con tu Muse.");
    }

    private void OnSetupChanged()
    {
        if (_checking)
        {
            _checking = false;
            _pairProblem = _engine.Paired
                ? ""
                : Loc.T("Este PC todavía no aparece vinculado. Si acabas de hacerlo, revisa el último paso de la guía.");
        }
        Show();
    }

    private static void Badge(Border badge, TextBlock text, string number, bool done)
    {
        text.FontFamily = done
            ? (FontFamily)Application.Current.Resources["SymbolThemeFontFamily"]
            : FontFamily.XamlAutoFontFamily;
        text.Text = done ? "" : number;
        text.FontSize = done ? 14 : 13;
        badge.Opacity = done ? 0.75 : 1;
    }

    private static Visibility ShowIf(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    // --- Paso 1: el token ----------------------------------------------------

    private async void OnOpenTokenPage(object sender, RoutedEventArgs e) =>
        await Windows.System.Launcher.LaunchUriAsync(new Uri(TokenPage));

    private void OnChangeToken(object sender, RoutedEventArgs e)
    {
        _changingToken = true;
        TokenError.IsOpen = false;
        Show();
        TokenBox.Focus(FocusState.Programmatic);
    }

    private void OnCancelToken(object sender, RoutedEventArgs e)
    {
        _changingToken = false;
        TokenBox.Password = "";
        TokenError.IsOpen = false;
        Show();
    }

    private void OnTokenChanged(object sender, RoutedEventArgs e) =>
        SaveTokenButton.IsEnabled = !_savingToken && TokenBox.Password.Trim().Length > 0;

    private void OnTokenKeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == Windows.System.VirtualKey.Enter && SaveTokenButton.IsEnabled)
        {
            OnSaveToken(sender, e);
        }
    }

    private void OnSaveToken(object sender, RoutedEventArgs e)
    {
        var token = TokenBox.Password.Trim();
        if (token.Length == 0)
        {
            return;
        }
        _savingToken = true;
        TokenError.IsOpen = false;
        _engine.SetToken(token);
        Show();
    }

    private void OnTokenSaved(bool saved, string problem)
    {
        _savingToken = false;
        if (saved)
        {
            _changingToken = false;
            TokenBox.Password = "";
        }
        else
        {
            var notSaved = problem == "not_saved";
            TokenError.Message = Loc.T(notSaved
                ? "No se pudo guardar el token en este PC. Inténtalo de nuevo."
                : "Eso no parece un token de Muse. Cópialo entero desde la página de tokens (empieza por mgst_) y pégalo otra vez.");
            TokenError.IsOpen = true;
        }
        Show();
    }

    // --- Paso 2: la vinculación ---------------------------------------------

    private void OnOpenGuide(object sender, RoutedEventArgs e) => GuideRequested?.Invoke();

    private void OnCheckPairing(object sender, RoutedEventArgs e)
    {
        _checking = true;
        _pairProblem = "";
        _engine.RefreshSetup();
        Show();
    }

    private void OnGoToChat(object sender, RoutedEventArgs e) => ChatRequested?.Invoke();
}
