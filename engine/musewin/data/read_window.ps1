# Lee lo que hay en una o varias ventanas con UI Automation: botones, casillas y
# textos, con su posición en píxeles reales de la pantalla. Lo usa screen_text.py.
#
# Sale una línea por elemento, con campos separados por tabuladores:
#   tipo, izquierda, arriba, ancho, alto, marcas, nombre, valor, identidad
# Marcas: f tiene el foco, d desactivado, c marcado, s seleccionado, x desplegado,
# p contraseña (ni su nombre ni su valor salen de aquí). La última línea es "#" y si se recortó.
# La identidad es el número que Windows le da a cada cosa: la sigue aunque se mueva.
#
# Con -Follow no lee ventanas: se queda abierto y, por cada "x,y" que le llega, dice qué hay
# en ese punto y dentro de qué está, con las mismas líneas. Así se comprueba un clic antes de darlo.
#
# La lectura va en C# y no en PowerShell por tres motivos, los tres vistos en pruebas:
# - En PowerShell, $true -eq <cualquier objeto> da verdadero, y al comparar con NotSupported
#   se perdía todo lo que Windows responde con un «sí»: seleccionado, con foco, contraseña.
# - Desde PowerShell los programas clásicos (Win32, Windows Forms) salían sin tipos: ni un botón.
# - Pide la ventana entera de una vez, en lugar de elemento a elemento.
param(
    [string]$Handles = "",
    [int]$MaxElements = 300,
    [int]$MaxNodes = 20000,
    [int]$MaxMs = 5000,
    [switch]$Follow
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

Add-Type -ReferencedAssemblies UIAutomationClient, UIAutomationTypes, WindowsBase -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Automation;

namespace MuseWin
{
    public static class Reader
    {
        [DllImport("user32.dll")] private static extern bool SetProcessDpiAwarenessContext(IntPtr value);
        [DllImport("user32.dll")] private static extern bool SetProcessDPIAware();

        // Lo que sirve para saber qué hay y dónde pulsar; los contenedores sin más se saltan.
        private static readonly HashSet<string> Wanted = new HashSet<string>((
            "Button CheckBox ComboBox Edit Hyperlink ListItem MenuItem RadioButton TabItem TreeItem Text Document " +
            "Slider SplitButton DataItem HeaderItem Image Spinner Calendar").Split(' '));
        private static readonly Regex Breaks = new Regex(@"[\t\r\n\u0085\u2028\u2029]+");

        private const int AfterFirstLookMs = 80;

        // Sin esto Windows le daría a este proceso posiciones "escaladas", no píxeles reales.
        private static void RealPixels()
        {
            try { if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return; } catch (EntryPointNotFoundException) { }
            SetProcessDPIAware();
        }

        private static CacheRequest Everything(TreeScope scope)
        {
            var cache = new CacheRequest { TreeScope = scope };
            foreach (var property in new[] {
                AutomationElement.NameProperty, AutomationElement.ControlTypeProperty,
                AutomationElement.BoundingRectangleProperty, AutomationElement.IsEnabledProperty,
                AutomationElement.IsOffscreenProperty, AutomationElement.HasKeyboardFocusProperty,
                AutomationElement.IsPasswordProperty, AutomationElement.RuntimeIdProperty, ValuePattern.ValueProperty, TogglePattern.ToggleStateProperty,
                SelectionItemPattern.IsSelectedProperty, ExpandCollapsePattern.ExpandCollapseStateProperty })
            {
                cache.Add(property);
            }
            return cache;
        }

        private static object Cached(AutomationElement element, AutomationProperty property)
        {
            try
            {
                var value = element.GetCachedPropertyValue(property, true);
                return ReferenceEquals(value, AutomationElement.NotSupported) ? null : value;
            }
            catch (Exception) { return null; }
        }

        private static bool Is(AutomationElement element, AutomationProperty property, bool wanted)
        {
            var value = Cached(element, property);
            return value is bool && (bool)value == wanted;
        }

        private static string Clean(object text, int limit)
        {
            if (text == null) return "";
            var flat = Breaks.Replace(text.ToString(), " ").Trim();
            return flat.Length > limit ? flat.Substring(0, limit - 1) + "\u2026" : flat;
        }

        private static string Marks(AutomationElement element, bool secret)
        {
            var marks = "";
            if (Is(element, AutomationElement.HasKeyboardFocusProperty, true)) marks += "f";
            if (Is(element, AutomationElement.IsEnabledProperty, false)) marks += "d";
            if (Equals(Cached(element, TogglePattern.ToggleStateProperty), ToggleState.On)) marks += "c";
            if (Is(element, SelectionItemPattern.IsSelectedProperty, true)) marks += "s";
            if (Equals(Cached(element, ExpandCollapsePattern.ExpandCollapseStateProperty), ExpandCollapseState.Expanded)) marks += "x";
            return secret ? marks + "p" : marks;
        }

        public static string Read(string handles, int maxElements, int maxNodes, int maxMs)
        {
            RealPixels();
            var cache = Everything(TreeScope.Subtree);
            var watch = Stopwatch.StartNew();
            int nodes = 0, count = 0;
            var cut = false;
            var lines = new StringBuilder();
            foreach (var handle in handles.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                AutomationElement root;
                try { root = AutomationElement.FromHandle(new IntPtr(long.Parse(handle))).GetUpdatedCache(cache); }
                catch (Exception) { continue; }      // se cerró mientras tanto, o no se deja leer
                var frame = Cached(root, AutomationElement.BoundingRectangleProperty);
                var window = frame is Rect ? (Rect)frame : Rect.Empty;
                var pending = new Stack<AutomationElement>();
                pending.Push(root);
                while (pending.Count > 0)
                {
                    if (nodes >= maxNodes || count >= maxElements || watch.ElapsedMilliseconds > maxMs)
                    {
                        cut = true;
                        break;
                    }
                    var element = pending.Pop();
                    nodes++;
                    var secret = Is(element, AutomationElement.IsPasswordProperty, true);
                    if (Write(lines, element, window, secret)) count++;
                    if (secret) continue;            // lo que lleva dentro es la propia contraseña
                    try
                    {
                        var children = element.CachedChildren;
                        for (var index = children.Count - 1; index >= 0; index--) pending.Push(children[index]);
                    }
                    catch (InvalidOperationException) { }
                }
                if (cut) break;
            }
            return lines.Append("#\t").Append(cut ? "cut" : "whole").Append('\t').Append(nodes).Append('\n').ToString();
        }

        // Lo que hay ahora mismo en cada punto que se le pregunta, de dentro afuera.
        public static void Follow(TextReader questions, TextWriter answers)
        {
            RealPixels();
            var cache = Everything(TreeScope.Element);
            answers.Write("#\tready\n");
            answers.Flush();
            string question;
            while ((question = questions.ReadLine()) != null)
            {
                var lines = new StringBuilder();
                var state = "seen";
                try
                {
                    var point = question.Split(',');
                    var place = new Point(int.Parse(point[0]), int.Parse(point[1]));
                    // Los navegadores contestan la primera vez con lo que recordaban y miran después:
                    // esa respuesta no vale, la buena es la segunda.
                    AutomationElement.FromPoint(place);
                    Thread.Sleep(AfterFirstLookMs);
                    AutomationElement element;
                    using (cache.Activate()) element = AutomationElement.FromPoint(place);
                    for (var depth = 0; element != null && depth < 25; depth++)
                    {
                        Write(lines, element, Rect.Empty, Is(element, AutomationElement.IsPasswordProperty, true));
                        element = TreeWalker.ControlViewWalker.GetParent(element, cache);
                    }
                }
                catch (Exception) { state = "failed"; }
                answers.Write(lines.Append("#\t").Append(state).Append('\n').ToString());
                answers.Flush();
            }
        }

        private static string Identity(AutomationElement element)
        {
            var parts = Cached(element, AutomationElement.RuntimeIdProperty) as int[];
            return parts == null ? "" : string.Join(".", parts);
        }

        private static bool Write(StringBuilder lines, AutomationElement element, Rect window, bool secret)
        {
            // Solo él: hay contenedores que se dicen fuera de la vista y llevan dentro cosas que se ven.
            if (Is(element, AutomationElement.IsOffscreenProperty, true)) return false;
            var control = Cached(element, AutomationElement.ControlTypeProperty) as ControlType;
            var type = control == null ? "" : control.ProgrammaticName.Replace("ControlType.", "");
            if (!Wanted.Contains(type)) return false;
            // En los programas clásicos el "nombre" de un campo de contraseña es lo escrito en él.
            var name = secret ? "" : Clean(Cached(element, AutomationElement.NameProperty), 120);
            var limit = type == "Edit" || type == "Document" ? 600 : 200;
            var text = secret ? "" : Clean(Cached(element, ValuePattern.ValueProperty), limit);
            if (name.Length == 0 && text.Length == 0 && (type == "Text" || type == "Image")) return false;
            var place = Cached(element, AutomationElement.BoundingRectangleProperty);
            if (!(place is Rect)) return false;
            // Lo que asoma a medias se queda con su parte visible: su centro es donde se pulsa.
            var box = (Rect)place;
            if (!window.IsEmpty) box.Intersect(window);
            if (box.IsEmpty || box.Width < 1 || box.Height < 1) return false;
            lines.Append(type).Append('\t').Append((int)Math.Round(box.Left)).Append('\t').Append((int)Math.Round(box.Top))
                 .Append('\t').Append((int)Math.Round(box.Width)).Append('\t').Append((int)Math.Round(box.Height))
                 .Append('\t').Append(Marks(element, secret)).Append('\t').Append(name).Append('\t').Append(text)
                 .Append('\t').Append(Identity(element)).Append('\n');
            return true;
        }
    }
}
"@
if ($Follow) { [MuseWin.Reader]::Follow([Console]::In, [Console]::Out); exit }
[Console]::Out.Write([MuseWin.Reader]::Read($Handles, $MaxElements, $MaxNodes, $MaxMs))
