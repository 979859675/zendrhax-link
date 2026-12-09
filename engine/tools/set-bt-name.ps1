#Requires -RunAsAdministrator
<#
Cambia el nombre con el que Windows anuncia la radio Bluetooth, para que la
app de Muse reconozca este equipo durante el emparejado. SIN PROBAR todavía en
este adaptador: úsalo solo si la app no encuentra el dispositivo.

  .\set-bt-name.ps1 -Name MuseGadgetA1B2C3   # fija el nombre
  .\set-bt-name.ps1 -Restore                 # vuelve al nombre del equipo

Escribe o borra el valor "Local Name" del adaptador en el registro y reinicia
el adaptador, lo que desconecta unos segundos los dispositivos Bluetooth
(ratón, teclado, auriculares).
#>
param(
    [string]$Name,
    [switch]$Restore
)
$ErrorActionPreference = 'Stop'

$enum = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey('SYSTEM\CurrentControlSet\Services\BTHUSB\Enum')
if ($null -eq $enum -or [int]$enum.GetValue('Count', 0) -lt 1) { throw 'No se encontró un adaptador Bluetooth USB.' }
$instance = [string]$enum.GetValue('0')

$key = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey("SYSTEM\CurrentControlSet\Enum\$instance\Device Parameters", $true)
if ($null -eq $key) { throw "No se pudo abrir la configuración del adaptador $instance." }

if ($Restore) {
    $key.DeleteValue('Local Name', $false)
    'Nombre restaurado al del equipo.'
} else {
    if ($Name -notmatch '^MuseGadget[0-9A-F]{6}$') { throw 'El nombre debe ser MuseGadget más seis dígitos hexadecimales (python -m musewin info).' }
    [byte[]]$bytes = [Text.Encoding]::UTF8.GetBytes($Name) + [byte]0
    $key.SetValue('Local Name', $bytes, [Microsoft.Win32.RegistryValueKind]::Binary)
    "Nombre fijado: $Name"
}
$key.Close()

Disable-PnpDevice -InstanceId $instance -Confirm:$false
Start-Sleep -Seconds 2
Enable-PnpDevice -InstanceId $instance -Confirm:$false
'Adaptador Bluetooth reiniciado.'
