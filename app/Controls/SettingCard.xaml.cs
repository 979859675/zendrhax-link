using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Markup;

namespace MuseWindows.Controls;

/// <summary>Una fila de ajustes: lo que se escribe dentro de la etiqueta es el control de la derecha.</summary>
[ContentProperty(Name = nameof(ActionContent))]
public sealed partial class SettingCard : UserControl
{
    public static readonly DependencyProperty GlyphProperty = DependencyProperty.Register(
        nameof(Glyph), typeof(string), typeof(SettingCard), new PropertyMetadata("", OnTextChanged));

    public static readonly DependencyProperty HeaderProperty = DependencyProperty.Register(
        nameof(Header), typeof(string), typeof(SettingCard), new PropertyMetadata(""));

    public static readonly DependencyProperty DescriptionProperty = DependencyProperty.Register(
        nameof(Description), typeof(string), typeof(SettingCard), new PropertyMetadata("", OnTextChanged));

    public static readonly DependencyProperty ActionContentProperty = DependencyProperty.Register(
        nameof(ActionContent), typeof(object), typeof(SettingCard), new PropertyMetadata(null));

    public SettingCard()
    {
        InitializeComponent();
        HideEmptyParts();
    }

    /// <summary>Un icono de Segoe Fluent Icons; vacío para no mostrar ninguno.</summary>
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

    public object? ActionContent
    {
        get => GetValue(ActionContentProperty);
        set => SetValue(ActionContentProperty, value);
    }

    private static void OnTextChanged(DependencyObject sender, DependencyPropertyChangedEventArgs args) =>
        ((SettingCard)sender).HideEmptyParts();

    private void OnLayout(object sender, SizeChangedEventArgs e)
    {
        var stacked = e.NewSize.Width < 620;
        Grid.SetRow(ActionHost, stacked ? 1 : 0);
        Grid.SetColumn(ActionHost, stacked ? 0 : 2);
        Grid.SetColumnSpan(ActionHost, stacked ? 3 : 1);
        ActionHost.Margin = stacked ? new Thickness(0, 10, 0, 0) : default;
    }

    private void HideEmptyParts()
    {
        Tile.Visibility = string.IsNullOrEmpty(Glyph) ? Visibility.Collapsed : Visibility.Visible;
        DescriptionText.Visibility = string.IsNullOrEmpty(Description) ? Visibility.Collapsed : Visibility.Visible;
    }
}
