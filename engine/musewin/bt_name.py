"""Nombre con el que Windows anuncia este equipo por Bluetooth.

La app de Muse reconoce un dispositivo por su nombre: ``MuseGadget`` más seis
dígitos hexadecimales que deben coincidir con el final del id del dispositivo.
Windows anuncia el nombre de la radio Bluetooth, que por defecto es el nombre
del equipo, salvo que el adaptador tenga un valor ``Local Name`` en el
registro. Este módulo solo lee; cambiarlo requiere permisos de administrador
(``tools/set-bt-name.ps1``).
"""

from __future__ import annotations

import os
import winreg

_SERVICE_ENUM = r"SYSTEM\CurrentControlSet\Services\BTHUSB\Enum"
_DEVICE_PARAMETERS = r"SYSTEM\CurrentControlSet\Enum\{instance}\Device Parameters"
LOCAL_NAME_VALUE = "Local Name"


def adapter_instance_ids() -> list[str]:
    """Ids de instancia de los adaptadores Bluetooth USB presentes."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _SERVICE_ENUM) as key:
            count, _ = winreg.QueryValueEx(key, "Count")
            return [str(winreg.QueryValueEx(key, str(i))[0]) for i in range(int(count))]
    except OSError:
        return []


def local_name_override(instance_id: str) -> str | None:
    """El nombre fijado en el registro para ese adaptador, si lo hay."""
    try:
        path = _DEVICE_PARAMETERS.format(instance=instance_id)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, kind = winreg.QueryValueEx(key, LOCAL_NAME_VALUE)
    except OSError:
        return None
    if kind != winreg.REG_BINARY or not value:
        return None
    return bytes(value).split(b"\x00", 1)[0].decode("utf-8", errors="replace") or None


def advertised_name() -> str:
    """El nombre que verá el móvil, según la configuración actual."""
    for instance_id in adapter_instance_ids():
        override = local_name_override(instance_id)
        if override:
            return override
    return os.environ.get("COMPUTERNAME", "")
