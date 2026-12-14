# Prepara el paquete de winget de una version ya publicada en GitHub.
#
#   powershell -ExecutionPolicy Bypass -File installer\winget.ps1              # la ultima de dist\
#   powershell -ExecutionPolicy Bypass -File installer\winget.ps1 -Version 0.1.44
#
# Resultado: dist\winget\manifests\z\Zendrhax\ZendrhaxLink\<version>\, con la
# misma estructura que github.com/microsoft/winget-pkgs. No instala ni envia
# nada: solo escribe los archivos y los valida con "winget validate".
#
# La huella sale del instalador de dist\ y se compara con la que GitHub publica
# para el de la release: si no coinciden, o la release no existe, se detiene.
param(
    [string]$Version,
    [string]$Repo = 'rody8708/zendrhax-link'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = Split-Path $PSScriptRoot -Parent
$dist = Join-Path $root 'dist'
$id = 'Zendrhax.ZendrhaxLink'

if (-not $Version) {
    $found = @(Get-ChildItem $dist -Filter 'ZendrhaxLink-Setup-*.exe' -ErrorAction SilentlyContinue |
        ForEach-Object { [version]($_.BaseName -replace '^ZendrhaxLink-Setup-', '') } | Sort-Object)
    if ($found.Count -eq 0) { throw "No hay ningun instalador en $dist" }
    $Version = $found[-1].ToString()
}
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Version no valida: $Version" }

$name = "ZendrhaxLink-Setup-$Version.exe"
$installer = Join-Path $dist $name
if (-not (Test-Path $installer)) { throw "Falta $installer" }
$hash = (Get-FileHash $installer -Algorithm SHA256).Hash.ToUpperInvariant()

# La release tiene que existir y llevar exactamente este instalador.
$json = & gh api "repos/$Repo/releases/tags/v$Version" 2>$null
if ($LASTEXITCODE -ne 0 -or -not $json) { throw "La release v$Version no esta publicada en $Repo" }
$release = $json | ConvertFrom-Json
if ($release.draft -or $release.prerelease) { throw "La release v$Version es un borrador o una version previa" }
$asset = @($release.assets | Where-Object { $_.name -eq $name })
if ($asset.Count -ne 1) { throw "La release v$Version no lleva $name" }
if ($asset[0].size -ne (Get-Item $installer).Length) { throw 'El instalador de dist\ no pesa lo mismo que el publicado' }
$digest = $asset[0].PSObject.Properties['digest']
if ($digest -and $digest.Value -and ($digest.Value -ne "sha256:$($hash.ToLowerInvariant())")) {
    throw 'El instalador de dist\ no es el publicado: la huella no coincide'
}
$date = ([datetime]$release.published_at).ToUniversalTime().ToString('yyyy-MM-dd')

$out = Join-Path $dist "winget\manifests\z\Zendrhax\ZendrhaxLink\$Version"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force $out | Out-Null

$utf8 = New-Object System.Text.UTF8Encoding($false)
$templates = @(Get-ChildItem (Join-Path $PSScriptRoot 'winget') -Filter "$id*.yaml")
if ($templates.Count -lt 3) { throw 'Faltan plantillas en installer\winget' }
foreach ($template in $templates) {
    $text = [System.IO.File]::ReadAllText($template.FullName, $utf8)
    $text = $text.Replace('__VERSION__', $Version).Replace('__SHA256__', $hash).Replace('__DATE__', $date)
    if ($text -match '__[A-Z0-9]+__') { throw "Queda un hueco sin rellenar en $($template.Name)" }
    [System.IO.File]::WriteAllText((Join-Path $out $template.Name), ($text -replace "`r`n", "`n"), $utf8)
}

Write-Host "Paquete de winget $Version en $out"
Write-Host "  huella: $hash"
Write-Host "  fecha:  $date"
if (Get-Command winget -ErrorAction SilentlyContinue) {
    & winget validate --manifest $out
    if ($LASTEXITCODE -ne 0) { throw 'winget no da por valido el paquete' }
}
