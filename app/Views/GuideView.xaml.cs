using System.Diagnostics;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.Web.WebView2.Core;

namespace MuseWindows.Views;

/// <summary>
/// La guía para vincular el PC (docs/vincular.html), dentro de la app. Los
/// enlaces a otras webs se abren en el navegador del usuario, no aquí.
/// </summary>
public sealed partial class GuideView : UserControl
{
    private string? _shown;

    public GuideView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    /// <summary>El usuario quiere volver a «Primeros pasos».</summary>
    public event Action? BackRequested;

    public void Open()
    {
        var guide = Paths.PairingGuide();
        if (guide is null || guide == _shown)
        {
            return;
        }
        _shown = guide;
        Page.Source = new Uri(guide);
    }

    private void OnBack(object sender, RoutedEventArgs e) => BackRequested?.Invoke();

    private void OnOpenOutside(object sender, RoutedEventArgs e)
    {
        if (Paths.PairingGuide() is { } guide)
        {
            OpenOutside(guide);
        }
    }

    private void OnNavigationStarting(WebView2 sender, CoreWebView2NavigationStartingEventArgs args)
    {
        if (Uri.TryCreate(args.Uri, UriKind.Absolute, out var target) && !target.IsFile)
        {
            args.Cancel = true;
            if (target.Scheme == Uri.UriSchemeHttps)
            {
                OpenOutside(target.AbsoluteUri);
            }
        }
    }

    private static void OpenOutside(string target)
    {
        try
        {
            Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });
        }
        catch (Exception error)
        {
            Paths.LogAppError(error);
        }
    }
}
