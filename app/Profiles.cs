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
        "work" => Loc.T("Comandos y archivos sin preguntar, para que trabaje seguido. Te pregunta para ver la pantalla, usar el ratón o actuar como administrador. Nadie ve sus comandos antes: un error suyo puede borrar o cambiar cosas tuyas."),
        "free" => Loc.T("Todo sin preguntar, también la pantalla y el ratón. Solo te pregunta para actuar como administrador. Es dejarle tu sitio en el PC: actúa como tú en todo lo que tengas abierto."),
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

    /// <summary>Qué puede pasar con los comandos sin preguntar, y si el freno sigue puesto.</summary>
    public static string RunRisk(bool brake) =>
        Loc.T("Un error suyo puede borrar o estropear cosas de tu cuenta de Windows: archivos, programas, ajustes. Lo que borra un comando no tiene copia.") + " " +
        (brake ? Loc.T("Lo que no tiene vuelta atrás se te sigue preguntando.") : Loc.T("Tampoco se pregunta lo que no tiene vuelta atrás: ese freno está apagado."));

    /// <summary>Qué quiere decir el ratón y el teclado sin preguntar.</summary>
    public static string InputRisk() =>
        Loc.T("Con el ratón y el teclado actúa como tú en cualquier programa o web donde tengas la sesión abierta: puede enviar un mensaje o confirmar una compra.");

    /// <summary>
    /// El aviso que queda a la vista en Permisos mientras Muse actúa sin que nadie lo vea antes;
    /// null si todo lo que cambia cosas se pregunta.
    /// </summary>
    public static (string Title, string Message)? Risk(IReadOnlyDictionary<string, string> modes)
    {
        bool Is(string command, string mode, string unset) => (modes.TryGetValue(command, out var now) ? now : unset) == mode;
        var run = Is("system.run", "allow", "ask");
        var input = Is("screen.input", "allow", "deny");
        if (!run && !input)
        {
            return null;
        }
        var title = run && input ? Loc.T("Muse actúa en este PC sin que lo veas antes") : run ? Loc.T("Muse ejecuta comandos sin que los veas antes") : Loc.T("Muse usa el ratón y el teclado sin que lo veas antes");
        var parts = new List<string>();
        if (run)
        {
            parts.Add(RunRisk(Is("system.brake", "allow", "allow")));
        }
        if (input)
        {
            parts.Add(InputRisk());
        }
        parts.Add(Loc.T("Pasa con cualquier IA que actúa sin revisión: mira Actividad de vez en cuando."));
        return (title, string.Join(" ", parts));
    }

    /// <summary>Una línea por cambio: «Ejecutar comandos: preguntándote → sin preguntar».</summary>
    public static string Explain(IEnumerable<ProfileChange> changes) => string.Join("\n",
        changes.Select(change => $"•  {CommandName(change.Command)}: {ModeName(change.From)} → {ModeName(change.To)}"));
}
