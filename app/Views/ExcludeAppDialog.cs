using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Storage.Pickers;

namespace MuseWindows.Views;

/// <summary>
/// Elegir un programa que Muse no podrá leer, fotografiar ni controlar: de los abiertos ahora, de los
/// instalados o buscando su .exe. Se guarda su nombre de ejecutable, como «block.notepad.exe».
/// </summary>
internal sealed class ExcludeAppDialog
{
    private readonly ContentDialog _dialog;
    private readonly SelectorBar _sections;
    private readonly SelectorBarItem _openTab, _installedTab, _fileTab;
    private readonly TextBox _filter;
    private readonly ListView _list;
    private readonly TextBlock _note;
    private readonly StackPanel _filePanel;
    private readonly TextBlock _fileChosen;
    private readonly HashSet<string> _already;
    private List<AppChoice> _shown = [];
    private AppChoice? _file;

    public AppChoice? Chosen { get; private set; }

    public ExcludeAppDialog(XamlRoot root, IEnumerable<string> already)
    {
        _already = new HashSet<string>(already, StringComparer.OrdinalIgnoreCase);
        _openTab = new SelectorBarItem { Text = Loc.T("Abiertas ahora"), IsSelected = true };
        _installedTab = new SelectorBarItem { Text = Loc.T("Instaladas") };
        _fileTab = new SelectorBarItem { Text = Loc.T("Buscar el .exe") };
        _sections = new SelectorBar { Margin = new Thickness(-12, 0, 0, 0) };
        _sections.Items.Add(_openTab);
        _sections.Items.Add(_installedTab);
        _sections.Items.Add(_fileTab);
        _sections.SelectionChanged += async (_, _) => await ShowSection();

        _filter = new TextBox { PlaceholderText = Loc.T("Buscar por nombre") };
        _filter.TextChanged += (_, _) => Fill();
        _list = new ListView { SelectionMode = ListViewSelectionMode.Single, Height = 300 };
        _list.SelectionChanged += (_, _) => Pick();
        _note = Caption("");

        var browse = new Button { Content = Loc.T("Elegir archivo .exe…") };
        browse.Click += async (_, _) => await Browse();
        _fileChosen = new TextBlock { TextWrapping = TextWrapping.Wrap };
        _filePanel = new StackPanel { Spacing = 8, Visibility = Visibility.Collapsed };
        _filePanel.Children.Add(Caption(Loc.T("Para un programa que no sale en las otras listas: elige su archivo .exe.")));
        _filePanel.Children.Add(browse);
        _filePanel.Children.Add(_fileChosen);

        var body = new StackPanel { Spacing = 10, MinWidth = 460 };
        body.Children.Add(_sections);
        body.Children.Add(_filter);
        body.Children.Add(_list);
        body.Children.Add(_note);
        body.Children.Add(_filePanel);
        body.Children.Add(Caption(Loc.T("Se excluye el programa entero, por su ejecutable: todas sus ventanas, su programa y sus carpetas. Muse no podrá verlo, usarlo, abrirlo ni leer sus archivos.")));

        _dialog = new ContentDialog
        {
            XamlRoot = root,
            Title = Loc.T("Excluir una aplicación"),
            Content = body,
            PrimaryButtonText = Loc.T("Excluir"),
            CloseButtonText = Loc.T("Cancelar"),
            DefaultButton = ContentDialogButton.Primary,
            IsPrimaryButtonEnabled = false,
        };
    }

    public async Task<AppChoice?> Show()
    {
        await ShowSection();
        var answer = await _dialog.ShowThemed();
        return answer == ContentDialogResult.Primary ? Chosen : null;
    }

    private static TextBlock Caption(string text) => new()
    {
        Text = text,
        TextWrapping = TextWrapping.Wrap,
        Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
        Foreground = (Microsoft.UI.Xaml.Media.Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
    };

    private async Task ShowSection()
    {
        var chosen = _sections.SelectedItem;
        var file = chosen == _fileTab;
        _filter.Visibility = _list.Visibility = _note.Visibility = file ? Visibility.Collapsed : Visibility.Visible;
        _filePanel.Visibility = file ? Visibility.Visible : Visibility.Collapsed;
        Chosen = file ? _file : null;
        _dialog.IsPrimaryButtonEnabled = Chosen is not null;
        if (file) return;
        _shown = [];
        Fill();
        _note.Text = Loc.T("Buscando…");
        var installed = chosen == _installedTab;
        var apps = await Task.Run(() => installed ? AppCatalog.Installed() : AppCatalog.Open());
        if (_sections.SelectedItem != chosen) return;       // cambió de pestaña mientras se buscaba
        _shown = apps;
        Fill();
    }

    private void Fill()
    {
        var words = _filter.Text.Trim();
        _list.Items.Clear();
        foreach (var app in _shown)
        {
            if (words.Length > 0 && !app.Name.Contains(words, StringComparison.CurrentCultureIgnoreCase)
                && !app.Exe.Contains(words, StringComparison.OrdinalIgnoreCase)) continue;
            var excluded = _already.Contains(app.Exe);
            var row = new StackPanel { Padding = new Thickness(0, 4, 0, 4) };
            row.Children.Add(new TextBlock { Text = app.Name, TextTrimming = TextTrimming.CharacterEllipsis });
            row.Children.Add(Caption(excluded ? Loc.T("{0} · ya excluida", app.Exe) : app.Exe));
            _list.Items.Add(new ListViewItem { Content = row, Tag = app, IsEnabled = !excluded });
        }
        _note.Text = _shown.Count == 0 ? "" : _list.Items.Count == 0 ? Loc.T("Ninguna coincide.") : "";
    }

    private void Pick()
    {
        Chosen = (_list.SelectedItem as ListViewItem)?.Tag as AppChoice;
        _dialog.IsPrimaryButtonEnabled = Chosen is not null;
    }

    private async Task Browse()
    {
        var picker = new FileOpenPicker { SuggestedStartLocation = PickerLocationId.ComputerFolder };
        picker.FileTypeFilter.Add(".exe");
        var window = Microsoft.UI.Win32Interop.GetWindowFromWindowId(_dialog.XamlRoot.ContentIslandEnvironment.AppWindowId);
        WinRT.Interop.InitializeWithWindow.Initialize(picker, window);
        var file = await picker.PickSingleFileAsync();
        if (file is null || string.IsNullOrEmpty(file.Path)) return;
        var app = AppCatalog.FromFile(file.Path);
        if (_already.Contains(app.Exe))
        {
            _fileChosen.Text = Loc.T("{0} ya está excluida.", app.Exe);
            return;
        }
        _file = Chosen = app;
        _fileChosen.Text = $"{app.Name} ({app.Exe})";
        _dialog.IsPrimaryButtonEnabled = true;
    }
}
