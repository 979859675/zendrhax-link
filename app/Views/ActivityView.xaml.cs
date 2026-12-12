using System.Collections.ObjectModel;
using System.Collections.Specialized;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace MuseWindows.Views;

/// <summary>El historial de lo que Muse ha pedido hacer en este PC, con buscador y filtros.</summary>
public sealed partial class ActivityView : UserControl
{
    private readonly DispatcherTimer _typing = new() { Interval = TimeSpan.FromMilliseconds(250) };
    private EngineClient? _engine;
    private ObservableCollection<ActivityEntry> _shown = new();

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
        Refresh();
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
        _shown = new ObservableCollection<ActivityEntry>(_engine.Activity.Where(Matches));
        List.ItemsSource = _shown;
        ShowCount();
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
        NoMatchText.Visibility = total > 0 && _shown.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        ClearButton.Visibility = filtering ? Visibility.Visible : Visibility.Collapsed;
        CountText.Text = filtering ? Loc.T("Mostrando {0} de {1}", _shown.Count, total) : "";
    }

    private void OnActivityChanged(object? sender, NotifyCollectionChangedEventArgs e)
    {
        // Lo normal es una acción nueva arriba o una vieja que sale por abajo: no hace falta rehacer la lista.
        if (e.Action == NotifyCollectionChangedAction.Add && e.NewStartingIndex == 0 && e.NewItems is [ActivityEntry added])
        {
            if (Matches(added))
            {
                _shown.Insert(0, added);
            }
            ShowCount();
        }
        else if (e.Action == NotifyCollectionChangedAction.Remove && e.OldItems is [ActivityEntry removed])
        {
            _shown.Remove(removed);
            ShowCount();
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
