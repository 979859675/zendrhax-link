namespace MuseWindows;

/// <summary>Un perfil de permisos: lo que fija para cada tipo de acción. Los define el motor.</summary>
public sealed record PermissionProfile(string Id, IReadOnlyDictionary<string, string> Modes);

/// <summary>Lo que cambiaría un permiso al aplicar un perfil.</summary>
public sealed record ProfileChange(string Command, string From, string To)
{
    /// <summary>Si deja a Muse hacer más que ahora: es lo único que se confirma.</summary>
    public bool Widens => PermissionProfiles.Rank(To) > PermissionProfiles.Rank(From);
}

/// <summary>Nombres y textos de los perfiles, y la cuenta de qué cambia al aplicar uno.</summary>
public static class PermissionProfiles
{
    public const string Mine = "mine";

    /// <summary>Lo que fija un perfil, en el orden en que se enseña. Lo demás no lo toca ninguno.</summary>
    public static readonly string[] Commands =
        ["system.run", "system.admin", "screen.capture", "screen.input", "file.read", "file.write"];

    public static int Rank(string mode) => mode switch { "allow" => 2, "ask" => 1, _ => 0 };

    public static string Name(string id) => id switch
    {
        "look" => Loc.T("Solo mirar"),
        "careful" => Loc.T("Preguntar todo"),
        "work" => Loc.T("Trabajo"),
        "free" => Loc.T("Manos libres"),
        Mine => Loc.T("Mi perfil"),
        _ => Loc.T("Personalizado"),
    };

    public static string About(string id) => id switch
    {
        "look" => Loc.T("Muse puede leer archivos y ver la pantalla, preguntándote cada vez. No ejecuta comandos ni cambia nada."),
        "careful" => Loc.T("Lo de fábrica: Muse te pregunta antes de cada comando, cada archivo y cada mirada. Sin ratón ni administrador."),
        "work" => Loc.T("Comandos y archivos sin preguntar, para que trabaje seguido. Te pregunta para ver la pantalla, usar el ratón o actuar como administrador."),
        "free" => Loc.T("Todo sin preguntar, también la pantalla y el ratón. Solo te pregunta para actuar como administrador."),
        Mine => Loc.T("Los permisos que guardaste como tuyos."),
        _ => Loc.T("Los permisos de ahora no coinciden con ningún perfil. Elige uno para cambiarlos todos de una vez, o guárdalos como «Mi perfil»."),
    };

    public static string CommandName(string command) => command switch
    {
        "system.run" => Loc.T("Ejecutar comandos"),
        "system.admin" => Loc.T("Actuar como administrador"),
        "screen.capture" => Loc.T("Ver la pantalla"),
        "screen.input" => Loc.T("Usar el ratón y el teclado"),
        "file.read" => Loc.T("Leer archivos"),
        _ => Loc.T("Crear y modificar archivos"),
    };

    public static string ModeName(string mode) => mode switch
    {
        "allow" => Loc.T("sin preguntar"),
        "ask" => Loc.T("preguntándote"),
        _ => Loc.T("apagado"),
    };

    /// <summary>Qué permisos cambiarían, en orden. Un permiso que el motor aún no ha dicho cuenta como apagado.</summary>
    public static List<ProfileChange> Changes(IReadOnlyDictionary<string, string> now, IReadOnlyDictionary<string, string> target)
    {
        var changes = new List<ProfileChange>();
        foreach (var command in Commands)
        {
            if (!target.TryGetValue(command, out var to)) continue;
            var from = now.TryGetValue(command, out var mode) ? mode : "deny";
            if (from != to) changes.Add(new ProfileChange(command, from, to));
        }
        return changes;
    }

    /// <summary>Una línea por cambio: «Ejecutar comandos: preguntándote → sin preguntar».</summary>
    public static string Explain(IEnumerable<ProfileChange> changes) => string.Join("\n",
        changes.Select(change => $"•  {CommandName(change.Command)}: {ModeName(change.From)} → {ModeName(change.To)}"));
}
