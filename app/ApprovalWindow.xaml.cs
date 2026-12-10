using Microsoft.UI.Dispatching;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;

namespace MuseWindows;

/// <summary>
/// La pregunta al usuario, para alguien que no sabe leer un comando: qué quiere
/// hacer Muse, para qué dice que lo quiere y de qué conviene estar avisado. Lo
/// exacto (el comando entero) queda a un clic. Cerrar la ventana es no permitir.
/// Si el tiempo se acaba, el motor la cierra.
/// </summary>
public sealed partial class ApprovalWindow : Window
{
    // Una ventana que aparece de golpe no debe aceptar el clic o la tecla que iba a otra cosa.
    private static readonly TimeSpan ArmDelay = TimeSpan.FromMilliseconds(800);

    private readonly DispatcherQueueTimer _clock;
    private readonly DateTimeOffset _deadline;
    private bool _answered;
    private int _height = 440;

    /// <summary>"allow", "always" o "deny".</summary>
    public event Action<string>? Decided;

    public ApprovalWindow(AskRequest request)
    {
        InitializeComponent();
        Title = Loc.T("Muse pide permiso");
        Loc.Apply(Content);
        Explain(request);
        RememberBox.Visibility = ShowIf(request.CanRemember);
        AllowButton.IsEnabled = false;
        _deadline = DateTimeOffset.Now.AddSeconds(request.TimeoutSeconds);

        AppWindow.SetIcon(Paths.Icon);
        if (AppWindow.Presenter is OverlappedPresenter presenter)
        {
            presenter.IsAlwaysOnTop = true;
            presenter.IsMaximizable = false;
            presenter.IsMinimizable = false;
        }

        _clock = DispatcherQueue.CreateTimer();
        _clock.Interval = TimeSpan.FromMilliseconds(250);
        var opened = DateTimeOffset.Now;
        _clock.Tick += (_, _) =>
        {
            if (!AllowButton.IsEnabled && DateTimeOffset.Now - opened >= ArmDelay)
            {
                AllowButton.IsEnabled = true;
            }
            ShowCountdown();
        };
        ShowCountdown();
        Closed += (_, _) =>
        {
            _clock.Stop();
            Answer("deny");
        };
    }

    public void Present()
    {
        Win32.ResizeAndCenter(this, 620, _height);
        _clock.Start();
        Activate();
        Win32.SetForegroundWindow(Win32.Handle(this));
        DenyButton.Focus(FocusState.Programmatic);
    }

    /// <summary>El motor ya no espera respuesta (se acabó el tiempo o la app se cierra).</summary>
    public void CloseWithoutAnswer()
    {
        _answered = true;
        Close();
    }

    private void ShowCountdown()
    {
        var left = _deadline - DateTimeOffset.Now;
        var seconds = Math.Max(0, (int)Math.Ceiling(left.TotalSeconds));
        var clock = $"{seconds / 60}:{seconds % 60:00}";
        CountdownText.Text = Loc.T("Si no respondes en {0}, no se hará.", clock);
    }

    /// <summary>Rellena la ventana según lo que pide Muse.</summary>
    private void Explain(AskRequest request)
    {
        var isCommand = request.Command is "system.run" or "system.admin";
        var isFile = request.Command is "file.read" or "file.write";
        var isScreen = request.Command == "screen.capture";
        var admin = request.Command == "system.admin";
        (TitleText.Text, KindIcon.Glyph) = request.Command switch
        {
            "system.run" => (Loc.T("Muse quiere ejecutar un comando en tu PC"), "\uE756"),
            "system.admin" => (Loc.T("Muse quiere hacer un cambio como administrador"), "\uE7EF"),
            "screen.capture" => (Loc.T("Muse quiere ver tu pantalla"), "\uE7F4"),
            "file.read" => (Loc.T("Muse quiere leer un archivo tuyo"), "\uE8E5"),
            "file.write" when request.Action == "overwrite" => (Loc.T("Muse quiere reemplazar un archivo tuyo"), "\uE70F"),
            "file.write" => (Loc.T("Muse quiere crear un archivo en tu PC"), "\uE70F"),
            _ => (request.Title, "\uE9CE"),
        };
        AdminBar.IsOpen = admin;

        // Para qué: la palabra de Muse. Sin ella, lo exacto se enseña abierto.
        ReasonCard.Visibility = ShowIf(isCommand || isScreen);
        var explained = request.Reason.Length > 0;
        ReasonCaption.Visibility = ShowIf(explained);
        ReasonText.Text = explained ? request.Reason : Loc.T("Muse no ha explicado para qué lo quiere.");
        if (!explained)
        {
            ReasonText.Foreground = (Microsoft.UI.Xaml.Media.Brush)Application.Current.Resources["TextFillColorSecondaryBrush"];
        }

        FileCard.Visibility = ShowIf(isFile);
        if (isFile)
        {
            var name = Path.GetFileName(request.Text);
            FileNameText.Text = name.Length > 0 ? name : request.Text;
            var folder = Path.GetDirectoryName(request.Text) ?? "";
            FileFolderText.Text = folder.Length > 0 ? Loc.T("En {0}", folder) : "";
            FileFolderText.Visibility = ShowIf(folder.Length > 0);
        }
        if (isScreen)
        {
            // La misma tarjeta dice qué se va a ver: una pantalla, todas o una sola ventana.
            FileCard.Visibility = Visibility.Visible;
            FileIcon.Glyph = "\uE7F4";
            FileNameText.Text = request.Action switch
            {
                "window" => Loc.T("La ventana «{0}»", request.Text),
                "all" => Loc.T("Todas tus pantallas"),
                _ when request.Text.Length > 0 => Loc.T("Tu pantalla {0}", request.Text),
                _ => Loc.T("Tu pantalla principal"),
            };
            FileFolderText.Text = Loc.T("Muse recibirá una imagen de lo que se vea en ese momento.");
        }

        var hints = request.Hints.Select(Loc.T).ToList();
        if (request.Action == "overwrite")
        {
            hints.Add(Loc.T("El archivo ya existe: lo que tiene ahora se perderá"));
        }
        HintsList.ItemsSource = hints;
        HintsPanel.Visibility = ShowIf(hints.Count > 0);

        WhereText.Text = Loc.T("Se ejecuta en la carpeta {0}", request.Where);
        WhereText.Visibility = ShowIf(isCommand && request.Where.Length > 0);

        // Un archivo ya se ve entero arriba; lo demás guarda aquí su texto exacto.
        DetailExpander.Visibility = ShowIf(!isFile && !isScreen);
        DetailExpander.Header = Loc.T(isCommand ? "Ver el comando exacto" : "Ver los detalles");
        DetailExpander.IsExpanded = !isCommand || !explained;
        DetailText.Text = isCommand ? request.Text : request.Detail;

        _height = 400 + (admin ? 90 : 0) + (isScreen ? 20 : 0) + (hints.Count > 0 ? 40 + 24 * hints.Count : 0)
                  + (isCommand && !explained ? 80 : 0) + (request.CanRemember ? 30 : 0);
    }

    private static Visibility ShowIf(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    private void OnAllow(object sender, RoutedEventArgs e) =>
        AnswerAndClose(RememberBox.Visibility == Visibility.Visible && RememberBox.IsChecked == true ? "always" : "allow");

    private void OnDeny(object sender, RoutedEventArgs e) => AnswerAndClose("deny");

    private void AnswerAndClose(string decision)
    {
        Answer(decision);
        Close();
    }

    private void Answer(string decision)
    {
        if (_answered)
        {
            return;
        }
        _answered = true;
        Decided?.Invoke(decision);
    }
}
