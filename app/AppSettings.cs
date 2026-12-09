using System.Text.Json;
using Microsoft.Win32;

namespace MuseWindows;

/// <summary>Los ajustes de la app que no son permisos: inicio con Windows y qué pasa al cerrar la ventana.</summary>
public static class AppSettings
{
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string RunName = "MuseWindows";

    private static readonly string File = Path.Combine(Paths.Data, "app-settings.json");
    private static bool _keepInTray = true;

    /// <summary>Lo que Windows ejecuta al iniciar sesión: la app, directa a la bandeja.</summary>
    private static string StartupCommand => $"\"{Environment.ProcessPath}\" --tray";

    public static void Load()
    {
        try
        {
            using var document = JsonDocument.Parse(System.IO.File.ReadAllText(File));
            if (document.RootElement.TryGetProperty("keep_in_tray", out var keep) &&
                keep.ValueKind is JsonValueKind.True or JsonValueKind.False)
            {
                _keepInTray = keep.GetBoolean();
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
            try
            {
                System.IO.File.WriteAllText(File, JsonSerializer.Serialize(new { keep_in_tray = value }));
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                Paths.LogAppError(error);
            }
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
