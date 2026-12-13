"""Perfiles de permisos: conjuntos listos que el dueño aplica de una vez.

Un perfil fija los seis permisos con los que Muse actúa en el PC (comandos,
administrador, ver la pantalla, ratón y teclado, leer y escribir archivos). Lo
demás —el chat, la vigilancia, la presencia— no lo toca ningún perfil.

- ``look``: solo mirar, preguntando; no ejecuta ni cambia nada.
- ``careful``: lo de fábrica; pregunta antes de cada cosa.
- ``work``: comandos y archivos sin preguntar; pantalla, ratón y administrador, preguntando.
- ``free``: todo sin preguntar, menos administrador, que pregunta siempre.
- ``mine``: lo que el dueño guardó con «Guardar como Mi perfil».

Solo la app los aplica, a petición del dueño: no hay comando con el que Muse
pueda cambiar de perfil. «Mi perfil» se guarda en
``%LOCALAPPDATA%\\MuseWindows\\profiles.json``; un archivo dañado o con un
valor que no existe se ignora entero, nunca se aplica a medias.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .permissions import ALLOW, ASK, DEFAULTS, DENY, MODES

# Lo que fija un perfil, y en este orden se enseña.
COMMANDS = ("system.run", "system.admin", "screen.capture", "screen.input", "file.read", "file.write")

BUILT_IN = {
    "look": {"system.run": DENY, "system.admin": DENY, "screen.capture": ASK, "screen.input": DENY,
             "file.read": ASK, "file.write": DENY},
    "careful": {command: DEFAULTS[command] for command in COMMANDS},
    "work": {"system.run": ALLOW, "system.admin": ASK, "screen.capture": ASK, "screen.input": ASK,
             "file.read": ALLOW, "file.write": ALLOW},
    "free": {"system.run": ALLOW, "system.admin": ASK, "screen.capture": ALLOW, "screen.input": ALLOW,
             "file.read": ALLOW, "file.write": ALLOW},
}
ORDER = ("look", "careful", "work", "free")
MINE = "mine"


def valid(modes: object) -> dict | None:
    """Los seis permisos, cada uno con un modo que existe; si no, nada."""
    if not isinstance(modes, dict) or set(modes) != set(COMMANDS):
        return None
    if any(modes[command] not in MODES[command] for command in COMMANDS):
        return None
    return {command: modes[command] for command in COMMANDS}


class Profiles:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = None
        self._mine = valid(saved.get(MINE)) if isinstance(saved, dict) else None

    def modes(self, name: object) -> dict | None:
        """Lo que fija ese perfil, o None si no existe (o «Mi perfil» no está guardado)."""
        if name == MINE:
            with self._lock:
                return dict(self._mine) if self._mine else None
        return dict(BUILT_IN[name]) if isinstance(name, str) and name in BUILT_IN else None

    def save_mine(self, current: dict) -> bool:
        """Guarda como «Mi perfil» los permisos de ahora. False si no se pudo escribir."""
        modes = valid({command: current.get(command) for command in COMMANDS})
        if modes is None:
            return False
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                partial = self.path.with_suffix(".tmp")
                partial.write_text(json.dumps({MINE: modes}, indent=1), encoding="utf-8")
                os.replace(partial, self.path)
            except OSError:
                return False
            self._mine = modes
        return True

    def current(self, permissions: dict) -> str:
        """El perfil que coincide con los permisos de ahora; "" si no coincide ninguno."""
        now = {command: permissions.get(command) for command in COMMANDS}
        for name in ORDER:
            if BUILT_IN[name] == now:
                return name
        with self._lock:
            return MINE if self._mine == now else ""

    def snapshot(self, permissions: dict, saved: bool | None = None) -> dict:
        with self._lock:
            mine = dict(self._mine) if self._mine else None
        message = {"event": "profiles", "current": self.current(permissions),
                   "profiles": [{"id": name, "modes": dict(BUILT_IN[name])} for name in ORDER], "mine": mine}
        if saved is not None:
            message["saved"] = saved
        return message
