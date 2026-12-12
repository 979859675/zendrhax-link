using System.Text.Json;
using Microsoft.Win32;

namespace MuseWindows;

/// <summary>Los ajustes de la app que no son permisos: inicio con Windows, qué pasa al cerrar la ventana, idioma, avisos y actualizaciones.</summary>
public static class AppSettings
{
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string RunName = "MuseWindows";

    private static readonly string File = Path.Combine(Paths.Data, "app-settings.json");
    private static bool _keepInTray = true;
    private static bool _notifyMessages = true;
    private static string _language = Loc.Auto;
    private static bool _checkUpdates = true;
    private static string _notifiedVersion = "";

    /// <summary>Lo que Windows ejecuta al iniciar sesión: la app, directa a la bandeja.</summary>
    private static string StartupCommand => $"\"{Environment.ProcessPath}\" --tray";

    public static void Load()
    {
        try
        {
            using var document = JsonDocument.Parse(System.IO.File.ReadAllText(File));
            var saved = document.RootElement;
            if (saved.TryGetProperty("keep_in_tray", out var keep) &&
                keep.ValueKind is JsonValueKind.True or JsonValueKind.False)
            {
                _keepInTray = keep.GetBoolean();
            }
            if (saved.TryGetProperty("notify_messages", out var notify) &&
                notify.ValueKind is JsonValueKind.True or JsonValueKind.False)
            {
                _notifyMessages = notify.GetBoolean();
            }
            if (saved.TryGetProperty("language", out var language) &&
                language.GetString() is Loc.Spanish or Loc.English)
            {
                _language = language.GetString()!;
            }
            if (saved.TryGetProperty("check_updates", out var updates) &&
                updates.ValueKind is JsonValueKind.True or JsonValueKind.False)
            {
                _checkUpdates = updates.GetBoolean();
            }
            if (saved.TryGetProperty("notified_version", out var notified) &&
                notified.ValueKind is JsonValueKind.String)
            {
                _notifiedVersion = notified.GetString()!;
            }
        }
        catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException)
        {
        }
        // Si la app se movió de carpeta, el inicio con Windows debe apuntar a la nueva.
        if (StartWithWindows && !string.Equals(ReadStartup(), StartupCommand, StringComparison.OrdinalIgnoreCase))
        {
            StartWithWindows = true;
        }
    }

    /// <summary>Al cerrar la ventana, la app sigue en la bandeja con el PC conectado.</summary>
    public static bool KeepInTray
    {
        get => _keepInTray;
        set
        {
            _keepInTray = value;
            Save();
        }
    }

    /// <summary>Un aviso de Windows cuando Muse escribe y su ventana no está delante.</summary>
    public static bool NotifyMessages
    {
        get => _notifyMessages;
        set
        {
            _notifyMessages = value;
            Save();
        }
    }

    /// <summary>"auto" (el de Windows), "es" o "en". Se aplica al arrancar la app.</summary>
    public static string Language
    {
        get => _language;
        set
        {
            _language = value;
            Save();
        }
    }

    /// <summary>Preguntar a GitHub, una vez al día, si hay una versión nueva de la app.</summary>
    public static bool CheckUpdates
    {
        get => _checkUpdates;
        set
        {
            _checkUpdates = value;
            Save();
        }
    }

    /// <summary>La versión nueva de la que ya se avisó, para no repetir el aviso.</summary>
    public static string NotifiedVersion
    {
        get => _notifiedVersion;
        set
        {
            _notifiedVersion = value;
            Save();
        }
    }

    private static void Save()
    {
        try
        {
            System.IO.File.WriteAllText(File, JsonSerializer.Serialize(new
            {
                keep_in_tray = _keepInTray, notify_messages = _notifyMessages, language = _language,
                check_updates = _checkUpdates, notified_version = _notifiedVersion,
            }));
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Paths.LogAppError(error);
        }
    }

    /// <summary>Solo para este usuario de Windows; no necesita permisos de administrador.</summary>
    public static bool StartWithWindows
    {
        get => ReadStartup() is not null;
        set
        {
            try
            {
                using var key = Registry.CurrentUser.CreateSubKey(RunKey);
                if (value)
                {
                    key.SetValue(RunName, StartupCommand);
                }
                else
                {
                    key.DeleteValue(RunName, throwOnMissingValue: false);
                }
            }
            catch (Exception error) when (error is UnauthorizedAccessException or IOException or System.Security.SecurityException)
            {
                Paths.LogAppError(error);
            }
        }
    }

    private static string? ReadStartup()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(RunKey);
            return key?.GetValue(RunName) as string;
        }
        catch (Exception error) when (error is UnauthorizedAccessException or IOException or System.Security.SecurityException)
        {
            return null;
        }
    }
}
