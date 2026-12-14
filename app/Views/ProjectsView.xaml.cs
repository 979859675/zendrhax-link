using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Storage.Pickers;

namespace MuseWindows.Views;

/// <summary>Las carpetas donde trabaja el dueño: Muse las ve en su ayuda y sabe dónde está cada cosa.</summary>
public sealed partial class ProjectsView : UserControl
{
    private EngineClient _engine = null!;
    private Window _window = null!;
    private bool _adding;

    public ProjectsView()
    {
        InitializeComponent();
        Loc.Apply(Content);
    }

    public void Initialize(EngineClient engine, Window window)
    {
        _engine = engine;
        _window = window;
        ProjectsList.ItemsSource = engine.Projects;
        engine.Projects.CollectionChanged += (_, _) => ShowHint();
        engine.ProjectProblem += ShowProblem;
        engine.StatusChanged += ShowAvailability;
        ShowHint();
        ShowAvailability();
    }

    private void ShowHint() =>
        NoProjectsText.Visibility = _engine.Projects.Count == 0 ? Visibility.Visible : Visibility.Collapsed;

    // La lista la guarda el motor: sin él no se puede añadir nada.
    private void ShowAvailability() => AddButton.IsEnabled = !_adding &&
        _engine.State is not (LinkState.Starting or LinkState.EngineMissing or LinkState.Stopped);

    private void ShowProblem(string problem)
    {
        ProblemBar.Message = problem switch
        {
            "already_listed" => Loc.T("Esa carpeta ya está en la lista."),
            "too_many" => Loc.T("Ya hay demasiados proyectos. Quita alguno antes de añadir otro."),
            "too_wide" => Loc.T("Esa carpeta es demasiado amplia para abrirla sin preguntar: contiene cosas tuyas o de Windows que no son del proyecto. Se queda con los permisos que tenía."),
            "not_saved" => Loc.T("No se pudo guardar el cambio. Si ibas a quitar preguntas, se siguen haciendo."),
            _ => Loc.T("Esa carpeta no se puede añadir. Elige una carpeta de este PC."),
        };
        ProblemBar.IsOpen = true;
    }

    private async void OnAdd(object sender, RoutedEventArgs e)
    {
        if (_adding)
        {
            return;     // un segundo clic abriría otro selector de carpetas
        }
        _adding = true;
        ShowAvailability();
        ProblemBar.IsOpen = false;
        try
        {
            var picker = new FolderPicker { SuggestedStartLocation = PickerLocationId.DocumentsLibrary };
            picker.FileTypeFilter.Add("*");
            WinRT.Interop.InitializeWithWindow.Initialize(picker, Win32.Handle(_window));
            var folder = await picker.PickSingleFolderAsync();
            if (folder is null || string.IsNullOrEmpty(folder.Path))
            {
                return;
            }
            var name = System.IO.Path.GetFileName(folder.Path.TrimEnd('\\', '/'));
            var answer = await AskDetails(Loc.T("Añadir proyecto"), folder.Path, name, "", "general");
            if (answer is var (newName, note, access))
            {
                _engine.AddProject(folder.Path, newName, note, access);
            }
        }
        finally
        {
            _adding = false;
            ShowAvailability();
        }
    }

    /// <summary>Abre la carpeta del proyecto en el Explorador.</summary>
    private void OnOpen(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is not Project project)
        {
            return;
        }
        ProblemBar.IsOpen = false;
        try
        {
            if (!System.IO.Directory.Exists(project.Path))
            {
                throw new System.IO.DirectoryNotFoundException(project.Path);
            }
            // El Explorador, con la ruta como argumento aparte: nunca se ejecuta lo que haya dentro.
            System.Diagnostics.Process.Start(
                new System.Diagnostics.ProcessStartInfo("explorer.exe") { ArgumentList = { project.Path } });
        }
        catch (Exception)
        {
            ProblemBar.Message = Loc.T("No se pudo abrir esa carpeta: ya no está en ese sitio.");
            ProblemBar.IsOpen = true;
        }
    }

    private async void OnEdit(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is not Project project)
        {
            return;
        }
        ProblemBar.IsOpen = false;
        var answer = await AskDetails(Loc.T("Cambiar proyecto"), project.Path, project.Name, project.Note, project.Access);
        if (answer is var (name, note, access))
        {
            _engine.UpdateProject(project, name, note, access);
        }
    }

    private void OnRemove(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is Project project)
        {
            _engine.RemoveProject(project);
        }
    }

    /// <summary>El nombre, la nota y los permisos de un proyecto. Null si el dueño cancela.</summary>
    private async Task<(string Name, string Note, string Access)?> AskDetails(
        string title, string path, string name, string note, string access)
    {
        var nameBox = new TextBox { Header = Loc.T("Nombre"), Text = name, MaxLength = 60 };
        var noteBox = new TextBox
        {
            Header = Loc.T("Nota para Muse (opcional)"),
            PlaceholderText = Loc.T("Qué es, cómo se compila o se prueba, qué no debe tocar…"),
            Text = note,
            MaxLength = 600,
            AcceptsReturn = true,
            TextWrapping = TextWrapping.Wrap,
            MinHeight = 96,
            MaxHeight = 200,
        };
        var panel = new StackPanel { Spacing = 12, MinWidth = 420 };
        panel.Children.Add(new TextBlock
        {
            Text = path,
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
            Foreground = (Microsoft.UI.Xaml.Media.Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
        });
        panel.Children.Add(nameBox);
        panel.Children.Add(noteBox);
        var levels = new ComboBox
        {
            Header = Loc.T("Qué puede hacer Muse en esta carpeta"),
            ItemsSource = Project.AccessLevels.Select(Project.AccessName).ToList(),
            SelectedIndex = Math.Max(0, Array.IndexOf(Project.AccessLevels, access)),
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        var meaning = new TextBlock
        {
            Text = Project.AccessMeaning(Project.AccessLevels[levels.SelectedIndex]),
            TextWrapping = TextWrapping.Wrap,
            MaxWidth = 460,
            HorizontalAlignment = HorizontalAlignment.Left,
            MinHeight = 80,     // que el cuadro no salte al cambiar de opción
            Foreground = (Microsoft.UI.Xaml.Media.Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
        };
        levels.SelectionChanged += (_, _) =>
            meaning.Text = Project.AccessMeaning(Project.AccessLevels[Math.Max(0, levels.SelectedIndex)]);
        panel.Children.Add(levels);
        panel.Children.Add(meaning);
        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = title,
            Content = new ScrollViewer { Content = panel },
            PrimaryButtonText = Loc.T("Guardar"),
            CloseButtonText = Loc.T("Cancelar"),
            DefaultButton = ContentDialogButton.Primary,
        };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary)
        {
            return null;
        }
        return (nameBox.Text.Trim(), noteBox.Text.Replace("\r\n", "\n").Replace('\r', '\n').Trim(),
            Project.AccessLevels[Math.Max(0, levels.SelectedIndex)]);
    }
}
