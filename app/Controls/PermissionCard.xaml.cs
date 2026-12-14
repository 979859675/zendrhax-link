using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace MuseWindows.Controls;

/// <summary>Un único selector por permiso. Solo el motor confirma el modo activo.</summary>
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

    private bool _canAsk = true;
    private bool _alwaysAsks;

    public PermissionCard()
    {
        InitializeComponent();
        Loc.Apply(Content);
        Loaded += (_, _) => UpdateChoices();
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
            UpdateChoices();
        }
    }

    /// <summary>True para lo que, si se permite, se pregunta siempre (actuar como administrador).</summary>
    public bool AlwaysAsks
    {
        get => _alwaysAsks;
        set
        {
            _alwaysAsks = value;
            UpdateChoices();
        }
    }

    public string Mode { get; private set; } = "ask";
    public event Action<PermissionCard, string>? ModeRequested;

    public void Show(string mode)
    {
        Mode = mode;
        Deny.IsChecked = mode == "deny";
        Ask.IsChecked = mode == "ask";
        Allow.IsChecked = mode == "allow";
    }

    public void SetEnabled(bool enabled) => Deny.IsEnabled = Ask.IsEnabled = Allow.IsEnabled = enabled;

    private void UpdateChoices()
    {
        Ask.Visibility = CanAsk ? Visibility.Visible : Visibility.Collapsed;
        Allow.Visibility = AlwaysAsks ? Visibility.Collapsed : Visibility.Visible;
        Deny.Content = CanAsk ? Loc.T("Bloquear") : Loc.T("Apagado");
        Allow.Content = CanAsk ? Loc.T("Permitir") : Loc.T("Encendido");
        foreach (var choice in new[] { Deny, Ask, Allow })
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(choice, Header + " · " + choice.Content);
        if (AskHeader.Length != 0)
            ToolTipService.SetToolTip(Ask, AskHeader + "\n" + AskDescription);
    }

    private void SelectMode(object sender, RoutedEventArgs e)
    {
        var wanted = (string)((FrameworkElement)sender).Tag;
        Show(Mode);
        if (wanted != Mode) ModeRequested?.Invoke(this, wanted);
    }
}
