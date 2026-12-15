namespace MuseWindows;

/// <summary>
/// Qué hace la app cuando el chat pide una ventana nueva. Un enlace externo va al
/// navegador del dueño, donde tiene sus sesiones; lo de Muse y su inicio de sesión
/// se queda en la app, que es donde está abierta su cuenta.
/// </summary>
public static class ChatLinks
{
    // Muse y las páginas de cuenta de Meta: abrirlas fuera rompería el inicio de sesión.
    private static readonly string[] Inside = ["muse.ai", "meta.com", "meta.ai", "facebook.com", "instagram.com"];

    /// <summary>
    /// La dirección que hay que abrir en el navegador del dueño, o null si la ventana
    /// se queda en la app. Solo sale un enlace http(s) que el dueño pulsó y que no
    /// pide una ventana con medidas: así se abren los diálogos de inicio de sesión.
    /// </summary>
    public static string? Outside(string? address, bool byOwner, bool sized) =>
        Decide(address, byOwner, sized).Target;

    /// <summary>
    /// Lo mismo, con el motivo cuando se queda dentro. El motivo va al registro de la app;
    /// la dirección no, que es de lo que el dueño lee.
    /// </summary>
    public static (string? Target, string Why) Decide(string? address, bool byOwner, bool sized)
    {
        if (!byOwner)
        {
            return (null, "the page opened it without a click");
        }
        if (sized)
        {
            return (null, "it asks for a window with a size, like a sign-in dialog");
        }
        if (!Uri.TryCreate(address, UriKind.Absolute, out var target) || !IsWeb(target))
        {
            return (null, "it is not a web address");
        }
        // Meta no enlaza directo: pasa por su redirección (l.facebook.com/l.php?u=…). El destino es el de dentro.
        if (Ours(target) && Wrapped(target) is { } inner)
        {
            target = inner;
        }
        return Ours(target) ? (null, "it is a page of Muse or Meta") : (target.AbsoluteUri, "");
    }

    private static bool IsWeb(Uri address) => address.Scheme == Uri.UriSchemeHttps || address.Scheme == Uri.UriSchemeHttp;

    private static bool Ours(Uri address)
    {
        var host = address.IdnHost.TrimEnd('.').ToLowerInvariant();
        foreach (var kept in Inside)
        {
            if (host == kept || host.EndsWith("." + kept, StringComparison.Ordinal))
            {
                return true;
            }
        }
        return false;
    }

    // Solo «u» y «url»: los de un inicio de sesión (redirect_uri, next) tienen que seguir dentro.
    private static Uri? Wrapped(Uri address)
    {
        foreach (var part in address.Query.TrimStart('?').Split('&'))
        {
            var pair = part.Split('=', 2);
            if (pair.Length == 2 && pair[0] is "u" or "url"
                && Uri.TryCreate(Uri.UnescapeDataString(pair[1].Replace('+', ' ')), UriKind.Absolute, out var inner) && IsWeb(inner))
            {
                return inner;
            }
        }
        return null;
    }
}
