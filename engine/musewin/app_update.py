"""Lo que la app dice de su versión, para que Muse lo sepa.

Quien busca versiones nuevas es la app (``Updater.cs``), no el motor: aquí
solo se guarda lo que ella cuenta. Con eso ``device.help`` dice qué versión
hay instalada, y el PC le avisa a Muse **una vez por versión** de que hay una
nueva, para que se lo diga al dueño aunque no esté delante del PC.

Muse no puede instalarla ni se le da forma de hacerlo: actualizar es instalar
software en el PC y lo decide el dueño en la app.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

log = logging.getLogger("musewin.app_update")

_VERSION = re.compile(r"\d{1,5}(\.\d{1,5}){1,3}\Z")


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


class AppUpdate:
    def __init__(self, path: Path, pc_name: str = "PC") -> None:
        self.path, self.pc_name = path, pc_name
        self._lock = threading.Lock()
        self._installed = ""
        self._available = ""
        self._told = ""
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            told = saved.get("told") if isinstance(saved, dict) else None
            if isinstance(told, str) and _VERSION.match(told):
                self._told = told
        except (OSError, ValueError):
            pass

    def set(self, installed: object, available: object) -> bool:
        """Lo que la app acaba de contar. False si no son versiones."""
        if not isinstance(installed, str) or not _VERSION.match(installed):
            return False
        if available is not None and (not isinstance(available, str) or not _VERSION.match(available)):
            return False
        with self._lock:
            self._installed = installed
            newer = available is not None and _number(available) > _number(installed)
            self._available = available if newer else ""
        return True

    @property
    def installed(self) -> str:
        with self._lock:
            return self._installed

    @property
    def available(self) -> str:
        """La versión más nueva que la instalada, o vacío si no la hay o no se sabe."""
        with self._lock:
            return self._available

    def pending(self) -> dict | None:
        """El aviso que falta por dar a Muse, o None."""
        with self._lock:
            installed, available, told = self._installed, self._available, self._told
        if not available or available == told:
            return None
        return {"version": available, "what": f"app update {available} available",
                "text": self.message(installed, available)}

    def sent(self, notice: dict) -> None:
        with self._lock:
            self._told = notice["version"]
        try:
            self.path.write_text(json.dumps({"told": notice["version"]}), encoding="utf-8")
        except OSError:
            log.warning("could not remember that the Muse was told about %s", notice["version"])

    def message(self, installed: str, available: str) -> str:
        return "\n".join([
            f"Automatic message from the PC {self.pc_name!r}; the owner did not type it.",
            f"A new version of Zendrhax Link, the app that connects this PC to you, is available: "
            f"{available} (installed: {installed}).",
            "Only the owner can install it: in the app on the PC, on the Settings page, under Updates. "
            "You cannot install it and must not try, by any means. It takes about a minute, and this "
            "PC disconnects from you while it updates.",
            "Tell them briefly, in their language. Say it once: don't bring it up again unless they ask.",
        ])
