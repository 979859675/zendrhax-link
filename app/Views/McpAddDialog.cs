using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace MuseWindows.Views;

/// <summary>
/// Añadir un servidor MCP: importarlo de otro programa, pegar su bloque de configuración o escribirlo a mano.
/// Lo que se añade entra apagado; las claves las guarda el motor cifradas y Muse no las ve.
/// </summary>
internal sealed class McpAddDialog
{
    private readonly EngineClient _engine;
    private readonly ContentDialog _dialog;
    private readonly SelectorBar _sections;
    private readonly SelectorBarItem _importTab, _pasteTab, _handTab;
    private readonly StackPanel _importPanel, _pastePanel, _handPanel, _found;
    private readonly TextBlock _foundNote;
    private readonly TextBox _pasted, _name, _command, _args, _url, _keys;
    private readonly RadioButtons _kind;
    private readonly List<(CheckBox Box, McpFound Server)> _boxes = [];
    private string _waitingFor = "";

    public McpAddDialog(EngineClient engine, XamlRoot root)
    {
        _engine = engine;
        _importTab = new SelectorBarItem { Text = Loc.T("Importar"), IsSelected = true };
        _pasteTab = new SelectorBarItem { Text = Loc.T("Pegar configuración") };
        _handTab = new SelectorBarItem { Text = Loc.T("A mano") };
        _sections = new SelectorBar { Margin = new Thickness(-12, 0, 0, 0) };
        _sections.Items.Add(_importTab);
        _sections.Items.Add(_pasteTab);
        _sections.Items.Add(_handTab);
        _sections.SelectionChanged += (_, _) => ShowSection();

        _found = new StackPanel { Spacing = 6 };
        _foundNote = Caption("");

        var search = new Button { Content = Loc.T("Buscar en este PC") };
        search.Click += (_, _) => Ask("mcp_find", () => _engine.FindMcp());
        _importPanel = new StackPanel { Spacing = 8 };
        _importPanel.Children.Add(Caption(Loc.T("Busca los servidores que ya tienes apuntados en Claude Desktop, Codex, Cursor o VS Code. Solo se leen: esos programas no cambian.")));
        _importPanel.Children.Add(search);

        _pasted = new TextBox
        {
            AcceptsReturn = true,
            Height = 150,
            FontFamily = new Microsoft.UI.Xaml.Media.FontFamily("Cascadia Mono, Consolas"),
            PlaceholderText = Loc.T("Pega aquí el bloque de configuración que trae el servidor en sus instrucciones."),
            TextWrapping = TextWrapping.Wrap,
        };
        var read = new Button { Content = Loc.T("Leer") };
        read.Click += (_, _) => Ask("mcp_parse", () => _engine.ParseMcp(_pasted.Text));
        _pastePanel = new StackPanel { Spacing = 8, Visibility = Visibility.Collapsed };
        _pastePanel.Children.Add(_pasted);
        _pastePanel.Children.Add(read);

        _name = new TextBox { Header = Loc.T("Nombre"), PlaceholderText = "Blender" };
        _kind = new RadioButtons { MaxColumns = 2, SelectedIndex = 0 };
        _kind.Items.Add(Loc.T("Un programa"));
        _kind.Items.Add(Loc.T("Una dirección"));
        _kind.SelectionChanged += (_, _) => ShowKind();
        _command = new TextBox { Header = Loc.T("Programa"), PlaceholderText = "uvx" };
        _args = new TextBox { Header = Loc.T("Argumentos"), PlaceholderText = "blender-mcp" };
        _url = new TextBox { Header = Loc.T("Dirección"), PlaceholderText = "http://localhost:8000/mcp", Visibility = Visibility.Collapsed };
        _keys = new TextBox
        {
            Header = Loc.T("Claves (si las pide)"),
            AcceptsReturn = true,
            Height = 80,
            PlaceholderText = Loc.T("NOMBRE=valor, una por línea"),
        };
        _handPanel = new StackPanel { Spacing = 8, Visibility = Visibility.Collapsed };
        foreach (var part in new UIElement[] { _name, _kind, _command, _args, _url, _keys,
                     Caption(Loc.T("Las claves se guardan cifradas en este PC. Muse no las ve.")) })
        {
            _handPanel.Children.Add(part);
        }

        var body = new StackPanel { Spacing = 10, MinWidth = 460 };
        body.Children.Add(_sections);
        body.Children.Add(_importPanel);
        body.Children.Add(_pastePanel);
        body.Children.Add(_handPanel);
        body.Children.Add(_foundNote);
        body.Children.Add(_found);
        body.Children.Add(Caption(Loc.T("Lo que añadas entra apagado. Tú eliges después si Muse lo usa preguntándote o sin preguntar.")));

        _dialog = new ContentDialog
        {
            XamlRoot = root,
            Title = Loc.T("Añadir un servidor MCP"),
            Content = new ScrollViewer { Content = body, MaxHeight = 520 },
            PrimaryButtonText = Loc.T("Añadir"),
            CloseButtonText = Loc.T("Cancelar"),
            DefaultButton = ContentDialogButton.Primary,
            IsPrimaryButtonEnabled = false,
        };
        _dialog.PrimaryButtonClick += OnAdd;
    }

    public async Task Show()
    {
        _engine.McpFoundArrived += OnFound;
        try
        {
            await _dialog.ShowThemed();
        }
        finally
        {
            _engine.McpFoundArrived -= OnFound;
        }
    }

    private static TextBlock Caption(string text) => new()
    {
        Text = text,
        TextWrapping = TextWrapping.Wrap,
        Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
        Foreground = (Microsoft.UI.Xaml.Media.Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
    };

    private void ShowSection()
    {
        var chosen = _sections.SelectedItem;
        _importPanel.Visibility = chosen == _importTab ? Visibility.Visible : Visibility.Collapsed;
        _pastePanel.Visibility = chosen == _pasteTab ? Visibility.Visible : Visibility.Collapsed;
        _handPanel.Visibility = chosen == _handTab ? Visibility.Visible : Visibility.Collapsed;
        // Lo encontrado es de la última búsqueda: al cambiar de pestaña se empieza de nuevo.
        _waitingFor = "";
        _boxes.Clear();
        _found.Children.Clear();
        _foundNote.Text = "";
        Refresh();
    }

    private void ShowKind()
    {
        var program = _kind.SelectedIndex != 1;
        _command.Visibility = _args.Visibility = program ? Visibility.Visible : Visibility.Collapsed;
        _url.Visibility = program ? Visibility.Collapsed : Visibility.Visible;
        _keys.PlaceholderText = program ? Loc.T("NOMBRE=valor, una por línea") : Loc.T("Authorization: Bearer …, una por línea");
    }

    private void Ask(string what, Action send)
    {
        _waitingFor = what;
        _boxes.Clear();
        _found.Children.Clear();
        _foundNote.Text = Loc.T("Buscando…");
        send();
        Refresh();
    }

    private void OnFound(string asked, IReadOnlyList<McpFound> found)
    {
        if (asked != _waitingFor) return;
        _boxes.Clear();
        _found.Children.Clear();
        _foundNote.Text = found.Count == 0
            ? (asked == "mcp_find" ? Loc.T("No hay servidores apuntados en Claude Desktop, Codex, Cursor ni VS Code.")
                                   : Loc.T("No he encontrado ningún servidor en ese texto. Comprueba que sea el bloque JSON completo."))
            : Loc.T("Marca los que quieras añadir:");
        foreach (var server in found)
        {
            var lines = new List<string> { server.Origin.Length > 0 ? $"{server.Name} · {server.Origin}" : server.Name, server.Where };
            if (server.Keys.Count > 0) lines.Add(Loc.T("Con claves: {0}", string.Join(", ", server.Keys)));
            if (server.Listed) lines.Add(Loc.T("Ya tienes uno con este nombre."));
            var box = new CheckBox { Content = new TextBlock { Text = string.Join("\n", lines), TextWrapping = TextWrapping.Wrap } };
            box.Checked += (_, _) => Refresh();
            box.Unchecked += (_, _) => Refresh();
            _boxes.Add((box, server));
            _found.Children.Add(box);
        }
        Refresh();
    }

    private void Refresh() => _dialog.IsPrimaryButtonEnabled = _sections.SelectedItem == _handTab || _boxes.Any(item => item.Box.IsChecked == true);

    private void OnAdd(ContentDialog sender, ContentDialogButtonClickEventArgs args)
    {
        if (_sections.SelectedItem != _handTab)
        {
            _engine.AddMcp(_boxes.Where(item => item.Box.IsChecked == true).Select(item => item.Server.Index));
            return;
        }
        var program = _kind.SelectedIndex != 1;
        var name = _name.Text.Trim();
        var url = program ? "" : _url.Text.Trim();
        var command = program ? _command.Text.Trim() : "";
        if (name.Length == 0 || (program ? command.Length == 0 : !Uri.TryCreate(url, UriKind.Absolute, out var parsed) || parsed.Scheme is not ("http" or "https")))
        {
            _foundNote.Text = Loc.T("Falta el nombre, el programa o una dirección que empiece por http.");
            args.Cancel = true;
            return;
        }
        var keys = new Dictionary<string, string>();
        foreach (var line in _keys.Text.Split('\n', '\r'))
        {
            var cut = line.IndexOfAny(program ? ['='] : [':', '=']);
            if (cut > 0)
            {
                keys[line[..cut].Trim()] = line[(cut + 1)..].Trim();
            }
        }
        _engine.AddMcp(name, command, _args.Text.Trim(), url, keys);
    }
}
