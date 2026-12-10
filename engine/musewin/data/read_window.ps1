# Lee lo que hay en una o varias ventanas con UI Automation: botones, casillas y
# textos, con su posición en píxeles reales de la pantalla. Lo usa screen_text.py.
#
# Sale una línea por elemento, con campos separados por tabuladores:
#   tipo, izquierda, arriba, ancho, alto, marcas, nombre, valor
# Marcas: f tiene el foco, d desactivado, c marcado, s seleccionado, x desplegado,
# p contraseña (su valor nunca se lee). La última línea es "#" y si se recortó.
param(
    [string]$Handles = "",
    [int]$MaxElements = 300,
    [int]$MaxNodes = 4000,
    [int]$MaxMs = 5000
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

# Sin esto Windows le daría a este proceso posiciones "escaladas", no píxeles reales.
Add-Type -Namespace MuseWin -Name Dpi -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(System.IntPtr value);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
'@
try {
    if (-not [MuseWin.Dpi]::SetProcessDpiAwarenessContext([IntPtr](-4))) { [void][MuseWin.Dpi]::SetProcessDPIAware() }
} catch {
    try { [void][MuseWin.Dpi]::SetProcessDPIAware() } catch { }
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$value = [System.Windows.Automation.ValuePattern]::ValueProperty
$toggle = [System.Windows.Automation.TogglePattern]::ToggleStateProperty
$selected = [System.Windows.Automation.SelectionItemPattern]::IsSelectedProperty
$expanded = [System.Windows.Automation.ExpandCollapsePattern]::ExpandCollapseStateProperty
$cache = New-Object System.Windows.Automation.CacheRequest
foreach ($property in $AE::NameProperty, $AE::ControlTypeProperty, $AE::BoundingRectangleProperty,
        $AE::IsEnabledProperty, $AE::IsOffscreenProperty, $AE::HasKeyboardFocusProperty,
        $AE::IsPasswordProperty, $value, $toggle, $selected, $expanded) {
    $cache.Add($property)
}
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker

# Lo que sirve para saber qué hay y dónde pulsar; los contenedores sin más se saltan.
$wanted = @{}
foreach ($kind in 'Button', 'CheckBox', 'ComboBox', 'Edit', 'Hyperlink', 'ListItem', 'MenuItem', 'RadioButton',
        'TabItem', 'TreeItem', 'Text', 'Document', 'Slider', 'SplitButton', 'DataItem', 'HeaderItem', 'Image',
        'Spinner', 'Calendar') {
    $wanted[$kind] = $true
}

function Clean([object]$text, [int]$limit) {
    if ($null -eq $text) { return '' }
    $flat = ([string]$text) -replace '[\t\r\n]+', ' '
    $flat = $flat.Trim()
    if ($flat.Length -gt $limit) { return $flat.Substring(0, $limit - 1) + [char]0x2026 }
    return $flat
}

function Cached($element, $property) {
    try {
        $got = $element.GetCachedPropertyValue($property, $true)
        if ($got -eq $AE::NotSupported) { return $null }
        return $got
    } catch { return $null }
}

$watch = [System.Diagnostics.Stopwatch]::StartNew()
$nodes = 0
$count = 0
$cut = $false
$lines = New-Object System.Text.StringBuilder
foreach ($handle in ($Handles -split ',' | Where-Object { $_ })) {
    try { $root = $AE::FromHandle([IntPtr][long]$handle).GetUpdatedCache($cache) } catch { continue }
    $stack = New-Object System.Collections.Stack
    $stack.Push($root)
    while ($stack.Count -gt 0) {
        if ($nodes -ge $MaxNodes -or $count -ge $MaxElements -or $watch.ElapsedMilliseconds -gt $MaxMs) {
            $cut = $true
            break
        }
        $element = $stack.Pop()
        $nodes++
        if ((Cached $element $AE::IsOffscreenProperty) -eq $true) { continue }   # ni él ni lo que lleva dentro

        $type = ''
        $control = Cached $element $AE::ControlTypeProperty
        if ($control) { $type = $control.ProgrammaticName -replace '^ControlType\.', '' }
        if ($wanted.ContainsKey($type)) {
            $box = Cached $element $AE::BoundingRectangleProperty
            $name = Clean (Cached $element $AE::NameProperty) 120
            $secret = (Cached $element $AE::IsPasswordProperty) -eq $true
            $text = ''
            if (-not $secret) {
                $limit = 200
                if ($type -eq 'Edit' -or $type -eq 'Document') { $limit = 600 }
                $text = Clean (Cached $element $value) $limit
            }
            $worth = $name.Length -gt 0 -or $text.Length -gt 0 -or ($type -ne 'Text' -and $type -ne 'Image')
            if ($worth -and $box -and -not $box.IsEmpty -and $box.Width -ge 1 -and $box.Height -ge 1) {
                $marks = ''
                if ((Cached $element $AE::HasKeyboardFocusProperty) -eq $true) { $marks += 'f' }
                if ((Cached $element $AE::IsEnabledProperty) -eq $false) { $marks += 'd' }
                if ([string](Cached $element $toggle) -eq 'On') { $marks += 'c' }
                if ((Cached $element $selected) -eq $true) { $marks += 's' }
                if ([string](Cached $element $expanded) -eq 'Expanded') { $marks += 'x' }
                if ($secret) { $marks += 'p' }
                [void]$lines.Append($type).Append("`t").Append([int]$box.Left).Append("`t").Append([int]$box.Top)
                [void]$lines.Append("`t").Append([int]$box.Width).Append("`t").Append([int]$box.Height)
                [void]$lines.Append("`t").Append($marks).Append("`t").Append($name).Append("`t").Append($text).Append("`n")
                $count++
            }
        }

        $children = New-Object System.Collections.ArrayList
        try {
            $child = $walker.GetFirstChild($element, $cache)
            while ($null -ne $child) {
                [void]$children.Add($child)
                $child = $walker.GetNextSibling($child, $cache)
            }
        } catch { }
        for ($index = $children.Count - 1; $index -ge 0; $index--) { $stack.Push($children[$index]) }
    }
    if ($cut) { break }
}
[void]$lines.Append("#`t").Append($(if ($cut) { 'cut' } else { 'whole' })).Append("`t").Append($nodes).Append("`n")
[Console]::Out.Write($lines.ToString())
