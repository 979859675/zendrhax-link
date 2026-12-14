using System.Collections.ObjectModel;
using System.Collections.Specialized;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Media;

namespace MuseWindows.Views;

/// <summary>El historial de lo que Muse ha pedido hacer en este PC, con buscador y filtros.</summary>
public sealed partial class ActivityView : UserControl
{
    private readonly DispatcherTimer _typing = new() { Interval = TimeSpan.FromMilliseconds(250) };
    private EngineClient? _engine;
    // Lo que coincide con el filtro, de lo más reciente a lo más antiguo, y la página que se enseña.
    private List<ActivityEntry> _matching = [];
    private ObservableCollection<ActivityEntry> _shown = new();
    private int _page;

    // El filtro en uso: las palabras buscadas, el tipo, el resultado y el tramo de fechas (hora local).
    private string[] _words = [];
    private string _kind = "all";
    private string _result = "all";
    private DateTime? _from;
    private DateTime? _until;

    public ActivityView()
    {
        InitializeComponent();
        Loc.Apply(Content);
        DateBox.SelectedIndex = 0;
        KindBox.SelectedIndex = 0;
        ResultBox.SelectedIndex = 0;
        _typing.Tick += (_, _) =>
        {
            _typing.Stop();
            Refresh();
        };
    }

    public void Initialize(EngineClient engine)
    {
        _engine = engine;
        engine.Activity.CollectionChanged += OnActivityChanged;
        engine.BackupCompared += OnBackupCompared;
        engine.BackupRestored += OnBackupRestored;
        Refresh();
    }

    // ------------------------------------------------------------ deshacer un cambio

    // La copia por la que se preguntó al motor, y la que se le pidió restaurar.
    private string? _comparing;
    private string? _restoring;
    private bool _undoOpen;

    private void OnUndo(object sender, RoutedEventArgs e)
    {
        if (_engine is null || _undoOpen || _restoring is not null
            || (sender as FrameworkElement)?.Tag is not ActivityEntry { HasBackup: true } entry)
        {
            return;
        }
        UndoNotice.IsOpen = false;
        _comparing = entry.Backup;
        _engine.CompareBackup(entry.Backup);
    }

    private async void OnBackupCompared(BackupComparison seen)
    {
        if (seen.Asked != _comparing || _undoOpen || XamlRoot is null)
        {
            return;
        }
        _comparing = null;
        var panel = new StackPanel { Spacing = 10, MinWidth = 420 };
        if (seen.Path.Length > 0)
        {
            panel.Children.Add(new TextBlock
            {
                Text = seen.Path,
                FontFamily = new FontFamily("Cascadia Mono, Consolas"),
                FontSize = 13,
                IsTextSelectionEnabled = true,
                TextWrapping = TextWrapping.Wrap,
            });
        }
        if (seen.CanUndo && DateTimeOffset.TryParse(seen.Time, out var when))
        {
            panel.Children.Add(Note(Loc.T("Copia guardada el {0}, justo antes de este cambio.", Loc.DayAndTime(when))));
        }
        panel.Children.Add(new TextBlock { Text = Explain(seen), TextWrapping = TextWrapping.Wrap });
        if (seen is { State: "changed", Kind: "text" })
        {
            panel.Children.Add(Note(Loc.T("Rojo (−): como estaba en la copia y como volverá. Verde (+): como está ahora; se quitará.")));
            panel.Children.Add(Difference(seen));
            if (seen.More > 0)
            {
                panel.Children.Add(Note(Loc.T("Y {0} líneas más que no caben aquí.", seen.More)));
            }
        }
        if (seen.CanUndo)
        {
            panel.Children.Add(Note(Loc.T(
                "Se compara con el archivo tal como está ahora, con todo lo que cambió después. Antes de deshacer se guarda otra copia, así que podrás volver atrás desde aquí.")));
        }
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = seen.CanUndo ? Loc.T("Deshacer este cambio") : Loc.T("No hay nada que deshacer"),
            Content = panel,
            CloseButtonText = seen.CanUndo ? Loc.T("Cancelar") : Loc.T("Cerrar"),
            DefaultButton = ContentDialogButton.Close,
        };
        dialog.Resources["ContentDialogMaxWidth"] = 860.0;
        if (seen.CanUndo)
        {
            dialog.PrimaryButtonText = seen.State == "created" ? Loc.T("Quitar el archivo") : Loc.T("Deshacer");
        }
        _undoOpen = true;
        ContentDialogResult answer;
        try
        {
            answer = await dialog.ShowAsync();
        }
        catch (Exception)       // ya hay otro diálogo abierto
        {
            return;
        }
        finally
        {
            _undoOpen = false;
        }
        if (answer == ContentDialogResult.Primary && _engine is not null)
        {
            _restoring = seen.Asked;
            _engine.RestoreBackup(seen.Asked);
        }
    }

    private static TextBlock Note(string text) => new()
    {
        Text = text,
        TextWrapping = TextWrapping.Wrap,
        Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
        Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
    };

    private static string Size(long bytes) => bytes < 1024
        ? Loc.T("{0} bytes", bytes)
        : bytes < 1024 * 1024 ? Loc.T("{0:N0} KB", bytes / 1024.0) : Loc.T("{0:N1} MB", bytes / (1024.0 * 1024));

    /// <summary>Qué pasaría al deshacer, o por qué no se puede, dicho para quien no programa.</summary>
    private static string Explain(BackupComparison seen) => seen.State switch
    {
        "created" => Loc.T("Este archivo no existía antes de ese cambio. Deshacer lo quita de su carpeta."),
        "deleted" => Loc.T("Este archivo ya no existe. Deshacer lo devuelve como estaba en la copia."),
        "changed" when seen.Kind == "text" => Loc.T(
            "Líneas añadidas desde esa copia: {0}. Líneas quitadas: {1}. Deshacer lo deja como estaba.",
            seen.Added, seen.Removed),
        "changed" when seen.Kind == "big" => Loc.T(
            "El archivo cambió, pero es demasiado grande para enseñarlo línea a línea (antes {0}, ahora {1}). Deshacer lo deja como estaba.",
            Size(seen.SizeBefore), Size(seen.SizeNow)),
        "changed" => Loc.T(
            "El archivo cambió, pero no es texto que se pueda enseñar línea a línea (antes {0}, ahora {1}). Deshacer lo deja como estaba.",
            Size(seen.SizeBefore), Size(seen.SizeNow)),
        "same" => Loc.T("El archivo ya está igual que en esa copia."),
        "already" => Loc.T("Ese archivo no existía antes de ese cambio, y ahora tampoco."),
        "folder" => Loc.T("Ahora hay una carpeta con ese nombre, así que el archivo no se puede devolver."),
        "unreadable" => Loc.T("No se pudo leer el archivo o su copia. Puede que otro programa lo tenga abierto."),
        _ => Loc.T("Esa copia ya no se guarda. Las copias se borran a los 14 días, o antes si entre todas pasan de 1 GB."),
    };

    private static ScrollViewer Difference(BackupComparison seen)
    {
        var gone = Themed("SystemFillColorCriticalBrush");
        var added = Themed("SystemFillColorSuccessBrush");
        var quiet = Themed("TextFillColorSecondaryBrush");
        var lines = new Paragraph();
        foreach (var line in seen.Diff)
        {
            if (lines.Inlines.Count > 0)
            {
                lines.Inlines.Add(new LineBreak());
            }
            // «@@ -3,4 +3,6 @@» es jerga: se dice solo por qué línea del archivo de ahora va el trozo.
            var place = System.Text.RegularExpressions.Regex.Match(line, @"^@@ -\d+(?:,\d+)? \+(\d+)");
            var run = new Run
            {
                Text = place.Success ? Loc.T("— Línea {0} —", place.Groups[1].Value)
                    : line.StartsWith('-') ? "−" + line[1..] : line.Length == 0 ? " " : line,
            };
            var brush = line.StartsWith("@@", StringComparison.Ordinal) ? quiet
                : line.StartsWith('+') ? added : line.StartsWith('-') ? gone : null;
            if (brush is not null)
            {
                run.Foreground = brush;
            }
            lines.Inlines.Add(run);
        }
        var text = new RichTextBlock
        {
            FontFamily = new FontFamily("Cascadia Mono, Consolas"),
            FontSize = 12.5,
            TextWrapping = TextWrapping.NoWrap,
            IsTextSelectionEnabled = true,
            Margin = new Thickness(10),
        };
        text.Blocks.Add(lines);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(text, Loc.T("Qué cambió"));
        return new ScrollViewer
        {
            Content = text,
            MaxHeight = 340,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            Background = Themed("LayerFillColorDefaultBrush"),
            CornerRadius = new CornerRadius(6),
        };
    }

    private static Brush? Themed(string name) =>
        Application.Current.Resources.TryGetValue(name, out var found) ? found as Brush : null;

    private void OnBackupRestored(BackupRestoreResult done)
    {
        if (done.Asked != _restoring)
        {
            return;
        }
        _restoring = null;
        UndoNotice.Severity = done.Ok ? InfoBarSeverity.Success : InfoBarSeverity.Warning;
        UndoNotice.Message = done switch
        {
            { Ok: true, Removed: true } => Loc.T("Hecho: se quitó {0}.", done.Path),
            { Ok: true } => Loc.T("Hecho: {0} vuelve a estar como antes.", done.Path),
            { Code: "same" } => Loc.T("El archivo ya está igual que en esa copia."),
            { Code: "missing" or "gone" } => Loc.T("Esa copia ya no se guarda."),
            _ => Loc.T("No se pudo deshacer; el archivo no se ha tocado. Puede que otro programa lo tenga abierto."),
        };
        UndoNotice.IsOpen = true;
    }

    private static string Chosen(ComboBox box) => (box.SelectedItem as ComboBoxItem)?.Tag as string ?? "all";

    private bool Filtering => _words.Length > 0 || _kind != "all" || _result != "all" || Chosen(DateBox) != "all";

    /// <summary>Lee los controles y vuelve a llenar la lista con lo que coincide.</summary>
    private void Refresh()
    {
        if (_engine is null)
        {
            return;
        }
        _words = SearchBox.Text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries);
        _kind = Chosen(KindBox);
        _result = Chosen(ResultBox);
        var today = DateTime.Today;
        (_from, _until) = Chosen(DateBox) switch
        {
            "today" => (today, (DateTime?)null),
            "yesterday" => (today.AddDays(-1), today),
            "week" => (today.AddDays(-6), null),
            "month" => (today.AddDays(-29), null),
            "day" when DayPicker.Date is { } day => (day.LocalDateTime.Date, day.LocalDateTime.Date.AddDays(1)),
            _ => ((DateTime?)null, (DateTime?)null),
        };
        _matching = _engine.Activity.Where(Matches).ToList();
        _page = 0;
        ShowPage();
    }

    /// <summary>Pone en la lista la página actual y dice cuál es.</summary>
    private void ShowPage()
    {
        _page = Paging.Clamp(_page, _matching.Count);
        var (first, last) = Paging.Range(_page, _matching.Count);
        _shown = new ObservableCollection<ActivityEntry>(first == 0 ? [] : _matching.GetRange(first - 1, last - first + 1));
        List.ItemsSource = _shown;
        ShowPager();
    }

    private void ShowPager()
    {
        var pages = Paging.Pages(_matching.Count);
        foreach (var (pager, text, newer, older) in new[] { (PagerTop, PageTextTop, NewerTop, OlderTop), (PagerBottom, PageTextBottom, NewerBottom, OlderBottom) })
        {
            pager.Visibility = pages > 1 ? Visibility.Visible : Visibility.Collapsed;
            text.Text = Loc.T("Página {0} de {1}", _page + 1, pages);
            newer.IsEnabled = _page > 0;
            older.IsEnabled = _page < pages - 1;
        }
        ShowCount();
    }

    private void OnNewer(object sender, RoutedEventArgs e) => Turn(-1);

    private void OnOlder(object sender, RoutedEventArgs e) => Turn(1);

    private void Turn(int by)
    {
        var target = Paging.Clamp(_page + by, _matching.Count);
        if (target == _page)
        {
            return;
        }
        if (target == 0)
        {
            Refresh();      // recoge también lo que llegó mientras se miraba otra página
        }
        else
        {
            _page = target;
            ShowPage();
        }
        Scroller.ChangeView(null, 0, null, true);       // la página nueva se empieza por arriba
    }

    private bool Matches(ActivityEntry entry)
    {
        if (_kind != "all" && entry.Group != _kind)
        {
            return false;
        }
        if (_result != "all" && entry.Result != _result)
        {
            return false;
        }
        if (_from is not null || _until is not null)
        {
            if (entry.When?.LocalDateTime is not { } when || when < _from || when >= _until)
            {
                return false;
            }
        }
        return _words.All(entry.Mentions);
    }

    private void ShowCount()
    {
        var total = _engine?.Activity.Count ?? 0;
        var filtering = Filtering;
        EmptyText.Visibility = total == 0 ? Visibility.Visible : Visibility.Collapsed;
        NoMatchText.Visibility = total > 0 && _matching.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        ClearButton.Visibility = filtering ? Visibility.Visible : Visibility.Collapsed;
        var (first, last) = Paging.Range(_page, _matching.Count);
        CountText.Text = _matching.Count == 0 ? ""
            : filtering ? Loc.T("{0}–{1} de {2} que coinciden ({3} en total)", first, last, _matching.Count, total)
            : Loc.T("{0}–{1} de {2}", first, last, _matching.Count);
    }

    private void OnActivityChanged(object? sender, NotifyCollectionChangedEventArgs e)
    {
        // Lo normal es una acción nueva arriba o una vieja que sale por abajo: no hace falta rehacer la lista.
        if (e.Action == NotifyCollectionChangedAction.Add && e.NewStartingIndex == 0 && e.NewItems is [ActivityEntry added])
        {
            // En la primera página lo nuevo aparece arriba. En las demás espera, para no mover lo que se
            // está leyendo: entra al volver a la primera.
            if (_page == 0 && Matches(added))
            {
                _matching.Insert(0, added);
                _shown.Insert(0, added);
                if (_shown.Count > Paging.Size)
                {
                    _shown.RemoveAt(_shown.Count - 1);
                }
            }
            ShowPager();
        }
        else if (e.Action == NotifyCollectionChangedAction.Remove && e.OldItems is [ActivityEntry removed])
        {
            _matching.Remove(removed);
            _shown.Remove(removed);
            if (_shown.Count == 0 && _matching.Count > 0)
            {
                ShowPage();
            }
            else
            {
                ShowPager();
            }
        }
        else
        {
            Refresh();
        }
    }

    private void OnSearchChanged(AutoSuggestBox sender, AutoSuggestBoxTextChangedEventArgs args)
    {
        // Se espera a que deje de escribir para no rehacer la lista en cada letra.
        _typing.Stop();
        _typing.Start();
    }

    private void OnFilterChanged(object sender, SelectionChangedEventArgs e)
    {
        if (DayPicker is not null && DateBox is not null)
        {
            DayPicker.Visibility = Chosen(DateBox) == "day" ? Visibility.Visible : Visibility.Collapsed;
        }
        Refresh();
    }

    private void OnDayChanged(CalendarDatePicker sender, CalendarDatePickerDateChangedEventArgs args) => Refresh();

    private void OnClear(object sender, RoutedEventArgs e)
    {
        _typing.Stop();
        SearchBox.Text = "";
        DayPicker.Date = null;
        DateBox.SelectedIndex = 0;
        KindBox.SelectedIndex = 0;
        ResultBox.SelectedIndex = 0;
        Refresh();
    }
}
