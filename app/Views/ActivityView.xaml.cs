using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace MuseWindows.Views;

/// <summary>El historial de lo que Muse ha pedido hacer en este PC.</summary>
public sealed partial class ActivityView : UserControl
{
    public ActivityView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    public void Initialize(EngineClient engine)
    {
        List.ItemsSource = engine.Activity;
        engine.Activity.CollectionChanged += (_, _) => ShowEmpty(engine);
        ShowEmpty(engine);
    }

    private void ShowEmpty(EngineClient engine) =>
        EmptyText.Visibility = engine.Activity.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
}
