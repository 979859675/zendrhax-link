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
    public static string? Outside(string? address, bool byOwner, bool sized)
    {
        if (!byOwner || sized || !Uri.TryCreate(address, UriKind.Absolute, out var target))
        {
            return null;
        }
        if (target.Scheme != Uri.UriSchemeHttps && target.Scheme != Uri.UriSchemeHttp)
        {
            return null;
        }
        var host = target.IdnHost.TrimEnd('.').ToLowerInvariant();
        foreach (var kept in Inside)
        {
            if (host == kept || host.EndsWith("." + kept, StringComparison.Ordinal))
            {
                return null;
            }
        }
        return target.AbsoluteUri;
    }
}
