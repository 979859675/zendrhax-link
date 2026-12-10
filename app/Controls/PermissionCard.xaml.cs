using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace MuseWindows.Controls;

/// <summary>
/// Un tipo de acción de Muse con sus dos interruptores: si está permitida y si
/// hay que preguntar cada vez. Juntos dan el modo del motor: "deny", "ask" o "allow".
/// </summary>
public sealed partial class PermissionCard : UserControl
{
    public static readonly DependencyProperty GlyphProperty = DependencyProperty.Register(
        nameof(Glyph), typeof(string), typeof(PermissionCard), new PropertyMetadata(""));

    public static readonly DependencyProperty HeaderProperty = DependencyProperty.Register(
        nameof(Header), typeof(string), typeof(PermissionCard), new PropertyMetadata(""));

    public static readonly DependencyProperty DescriptionProperty = DependencyProperty.Register(
        nameof(Description), typeof(string), typeof(PermissionCard), new PropertyMetadata(""));

    public static readonly DependencyProperty AskHeaderProperty = DependencyProperty.Register(
        nameof(AskHeader), typeof(string), typeof(PermissionCard), new PropertyMetadata(""));

    public static readonly DependencyProperty AskDescriptionProperty = DependencyProperty.Register(
        nameof(AskDescription), typeof(string), typeof(PermissionCard), new PropertyMetadata(""));

    private bool _showing;
    private bool _canAsk = true;
    private bool _alwaysAsks;

    public PermissionCard()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    /// <summary>El nombre del comando en el motor, como "system.run".</summary>
    public string Command { get; set; } = "";

    public string Glyph
    {
        get => (string)GetValue(GlyphProperty);
        set => SetValue(GlyphProperty, value);
    }

    public string Header
    {
        get => (string)GetValue(HeaderProperty);
        set => SetValue(HeaderProperty, value);
    }

    public string Description
    {
        get => (string)GetValue(DescriptionProperty);
        set => SetValue(DescriptionProperty, value);
    }

    public string AskHeader
    {
        get => (string)GetValue(AskHeaderProperty);
        set => SetValue(AskHeaderProperty, value);
    }

    public string AskDescription
    {
        get => (string)GetValue(AskDescriptionProperty);
        set => SetValue(AskDescriptionProperty, value);
    }

    /// <summary>False para lo que solo se permite o no, sin preguntar (el estado del PC).</summary>
    public bool CanAsk
    {
        get => _canAsk;
        set
        {
            _canAsk = value;
            ShowAskCard();
        }
    }

    /// <summary>True para lo que, si se permite, se pregunta siempre (actuar como administrador).</summary>
    public bool AlwaysAsks
    {
        get => _alwaysAsks;
        set
        {
            _alwaysAsks = value;
            ShowAskCard();
        }
    }

    /// <summary>El modo que muestran ahora los interruptores.</summary>
    public string Mode { get; private set; } = "ask";

    /// <summary>El usuario movió un interruptor y pide este modo. Quien escucha decide y llama a <see cref="Show"/>.</summary>
    public event Action<PermissionCard, string>? ModeRequested;

    /// <summary>Pone los interruptores en un modo, sin avisar a nadie.</summary>
    public void Show(string mode)
    {
        _showing = true;
        Mode = mode;
        AllowSwitch.IsOn = mode != "deny";
        AskSwitch.IsOn = mode != "allow";
        ShowAskCard();
        _showing = false;
    }

    public void SetEnabled(bool enabled)
    {
        AllowSwitch.IsEnabled = enabled;
        AskSwitch.IsEnabled = enabled;
    }

    private void ShowAskCard() =>
        AskCard.Visibility = _canAsk && !_alwaysAsks && AllowSwitch.IsOn ? Visibility.Visible : Visibility.Collapsed;

    private void OnToggled(object sender, RoutedEventArgs e)
    {
        if (_showing)
        {
            return;
        }
        // Al volver a permitir algo, se empieza siempre preguntando.
        var askFirst = _alwaysAsks || (_canAsk && (AskSwitch.IsOn || ReferenceEquals(sender, AllowSwitch)));
        var wanted = !AllowSwitch.IsOn ? "deny" : askFirst ? "ask" : "allow";
        ModeRequested?.Invoke(this, wanted);
    }
}
