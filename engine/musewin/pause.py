"""La pausa general: mientras está puesta, este PC no hace nada de lo que pida Muse.

La pone y la quita el dueño, desde el icono de la bandeja o desde la app. Es
un freno, no un permiso más: no pregunta, no mira reglas y vale para todo.

- Cada orden de Muse se rechaza al momento con un texto que le dice por qué.
  Solo ``device.help`` y la guía siguen respondiendo, para que sepa que está
  en pausa.
- Lo que Muse tenía a medias se corta (``WindowsExecutor.interrupt``) y las
  preguntas de permiso abiertas se cierran como denegadas.
- El PC tampoco le escribe a Muse por su cuenta (encargos, vigilancia).

Se guarda en un archivo: una pausa sobrevive a reiniciar el motor, la app o
el PC. Pausar vale aunque no se pueda guardar; reanudar, solo si se guardó.
Lo que ya quedó en marcha en una terminal de ``muse-session`` no es Muse
actuando, y de fábrica no se toca: el dueño la cierra desde la app si quiere.
Si enciende «Cerrarlas al pausar a Muse» (``pause.terminals``), la pausa las
cierra también, con lo que hubiera en marcha dentro (``close_terminals``).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

from musewin import own_files

log = logging.getLogger(__name__)

# Lo único que sigue respondiendo en pausa: los ajustes de la app. (La guía, ``device.guide``,
# la contesta la sesión del SDK sin pasar por aquí: es texto fijo.)
ANSWERS_PAUSED = ("device.help",)

REFUSAL = ("the owner has paused Zendrhax Link on this PC: nothing you ask for runs here until they resume it "
           "(from the tray icon or the app). Nothing was run. Do not retry; tell the owner, in the chat, that "
           "you could not do it because this PC is paused.")
STOPPED = ("stopped: the owner paused Zendrhax Link on this PC while this was running, so it was cut off "
           "part-way and may have left things half done. Do not retry or clean up until they resume; tell "
           "the owner, in the chat, what you were doing.")


TERMINALS = "pause.terminals"       # el interruptor del dueño, guardado con los permisos


def close_terminals(brake: "Pause", mode: object, close: Callable[[], int]) -> int:
    """Cierra las terminales que Muse dejó abiertas, si hay pausa y el dueño lo eligió.

    ``close`` las cierra y dice cuántas eran. Sin pausa o con el interruptor apagado no se
    llama: una terminal solo se cierra sola cuando el dueño ha pedido las dos cosas.
    """
    if not brake.active or mode != "allow":
        return 0
    closed = close()
    if closed:
        log.info("pause: %d terminal(s) closed", closed)
    return closed


class Pause:
    def __init__(self, path: Path, on_change: Callable[[bool], None] | None = None) -> None:
        self.path = path
        self._on_change = on_change
        self._lock = threading.Lock()
        self._since = ""
        # El archivo de la pausa no es el que la app dejó (o falta el que dejó): en la duda, en pausa.
        self.tampered = own_files.broken(path)
        self._active = self._load()
        if self.tampered:
            log.warning("pause: the pause file is not the one this app left; staying paused")
            if not self._active:
                self._active, self._since = True, time.strftime("%Y-%m-%dT%H:%M:%S%z")
            try:
                self._write()
            except OSError:
                pass
        else:
            own_files.seal(path)

    def _write(self) -> None:
        """Deja el archivo como está la pausa en memoria."""
        if self._active:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps({"since": self._since}), encoding="utf-8")
            os.replace(temp, self.path)
        else:
            self.path.unlink(missing_ok=True)
        own_files.seal(self.path)

    def verify(self) -> bool:
        """True si la pausa del disco no es la que la app dejó (alguien la cambió por fuera): se repone."""
        with self._lock:
            if self.path.exists() == self._active and not own_files.broken(self.path):
                return False
            try:
                self._write()
            except OSError:
                pass
            return True

    def _load(self) -> bool:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        except OSError as exc:      # está, pero no se deja leer: en la duda, en pausa
            log.warning("pause: the pause file cannot be read (%s); staying paused", type(exc).__name__)
            return True
        try:
            saved = json.loads(raw)
            self._since = str(saved.get("since", "")) if isinstance(saved, dict) else ""
        except ValueError:
            pass
        return True

    @property
    def active(self) -> bool:
        return self._active

    @property
    def since(self) -> str:
        """Desde cuándo, como hora local ISO; vacío si no está en pausa o no se sabe."""
        return self._since if self._active else ""

    def set(self, paused: object) -> bool:
        """Pone o quita la pausa. Devuelve si quedó guardado en disco."""
        want = paused is True
        with self._lock:
            saved = True
            if want:
                if not self._active:
                    self._since = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                self._active = True
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    temp = self.path.with_suffix(".tmp")
                    temp.write_text(json.dumps({"since": self._since}), encoding="utf-8")
                    os.replace(temp, self.path)
                    own_files.seal(self.path)
                except OSError as exc:
                    saved = False
                    log.warning("pause: could not be saved (%s); it holds until the engine restarts",
                                type(exc).__name__)
            else:
                try:
                    self.path.unlink(missing_ok=True)
                    self._active = False
                    self._since = ""
                    own_files.seal(self.path)
                except OSError as exc:      # si no se puede guardar que se quitó, sigue puesta
                    saved = False
                    log.warning("pause: could not be lifted (%s); still paused", type(exc).__name__)
            active = self._active
        log.info("pause: %s", "on" if active else "off")
        if self._on_change is not None:
            self._on_change(active)
        return saved

    def snapshot(self, saved: bool = True) -> dict:
        return {"event": "pause", "paused": self.active, "since": self.since, "saved": saved}
