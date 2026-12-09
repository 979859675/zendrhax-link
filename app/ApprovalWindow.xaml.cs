using Microsoft.UI.Dispatching;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;

namespace MuseWindows;

/// <summary>
/// La pregunta al usuario: qué quiere hacer Muse, entero, y tres respuestas.
/// Cerrar la ventana es denegar. Si el tiempo se acaba, el motor la cierra.
/// </summary>
public sealed partial class ApprovalWindow : Window
{
    // Una ventana que aparece de golpe no debe aceptar el clic o la tecla que iba a otra cosa.
    private static readonly TimeSpan ArmDelay = TimeSpan.FromMilliseconds(800);

    private readonly DispatcherQueueTimer _clock;
    private readonly DateTimeOffset _deadline;
    private bool _answered;

    /// <summary>"allow", "always" o "deny".</summary>
    public event Action<string>? Decided;

    public ApprovalWindow(AskRequest request)
    {
        InitializeComponent();
        TitleText.Text = request.Title;
        DetailText.Text = request.Detail;
        AlwaysButton.Visibility = request.CanRemember ? Visibility.Visible : Visibility.Collapsed;
        AllowButton.IsEnabled = false;
        AlwaysButton.IsEnabled = false;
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
                AlwaysButton.IsEnabled = true;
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
        Win32.ResizeAndCenter(this, 620, 440);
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
        // Que nadie apruebe un comando largo habiendo visto solo el principio.
        var more = DetailScroll.ScrollableHeight > 0 ? " Es largo: desplázate para verlo entero." : "";
        CountdownText.Text = $"Si no respondes en {seconds / 60}:{seconds % 60:00}, no se ejecuta.{more}";
    }

    private void OnAllow(object sender, RoutedEventArgs e) => AnswerAndClose("allow");

    private void OnAlways(object sender, RoutedEventArgs e) => AnswerAndClose("always");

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
