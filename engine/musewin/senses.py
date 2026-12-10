"""Los sentidos del PC: lo que vigila por su cuenta para contárselo a Muse.

Con ``muse-watch`` Muse se entera de lo que él mismo encargó. Esto es lo otro:
cosas que el dueño quiere tener vigiladas siempre, sin que nadie las encargue.
Cuando pasa alguna, el motor se lo escribe a Muse en el chat y Muse se lo
cuenta al dueño.

- Cada sentido tiene su interruptor en la app, apagado de fábrica: un aviso
  despierta a Muse y es un mensaje en el chat del dueño.
- **El dueño decide.** El aviso le dice a Muse que mire lo que haga falta sin
  cambiar nada, que cuente qué pasó y qué propone, y que espere. Solo si el
  dueño enciende "Actuar por su cuenta" el aviso le deja arreglarlo él. Es una
  instrucción, no un candado: lo que Muse puede ejecutar lo siguen decidiendo
  los permisos de siempre.
- Lo que ocurre junto sale en un solo mensaje, y entre dos mensajes pasan al
  menos unos minutos.
- Vigilar cuesta poco: unas llamadas al sistema cada tanto, y ``wevtutil``
  cada cinco minutos para los fallos de programas.
- Lo ya contado se recuerda en ``senses.json``: un disco que sigue lleno o un
  reinicio que sigue pendiente no se repiten al reabrir la app.
"""

from __future__ import annotations

import contextlib
import ctypes
import html
import json
import os
import re
import shutil
import subprocess
import time
import uuid
import winreg
from pathlib import Path
from typing import Callable

SENSES = ("disk", "crash", "downloads", "restart")
EVERY_S = {"disk": 60, "crash": 300, "downloads": 20, "restart": 1800}
POLL_S = 5.0
GATHER_S = 45               # lo que un suceso espera a que se le junten otros
MIN_GAP_S = 300             # entre dos mensajes a Muse
MAX_PER_HOUR = 6
MAX_PENDING = 12            # sucesos en un mensaje; del resto solo se dice cuántos eran
LOW_DISK_GB = 10.0          # menos libre que esto (o que la décima parte, en discos pequeños): casi lleno
REARM = 1.2                 # el disco tiene que recuperarse hasta aquí para volver a avisar de él
SETTLE_S = 3.0              # una descarga recién escrita: se espera a que deje de cambiar
MAX_TOLD = 300              # descargas ya contadas que se recuerdan
_PARTIAL = (".crdownload", ".part", ".partial", ".download", ".tmp", ".opdownload")
_REBOOT_KEYS = (
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired", "Windows Update"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending", "a Windows component"),
)
_EVENT = re.compile(r"<Event[ >].*?</Event>", re.DOTALL)
_RECORD = re.compile(r"<EventRecordID>(\d+)</EventRecordID>")
_PROVIDER = re.compile(r"<Provider Name=['\"]([^'\"]+)['\"]")
_DATA = re.compile(r"<Data[^>]*>([^<]*)</Data>")


def _size(count: int) -> str:
    if count >= 1024 ** 3:
        return f"{count / 1024 ** 3:.1f} GB"
    if count >= 1024 ** 2:
        return f"{count / 1024 ** 2:.0f} MB"
    return f"{max(1, round(count / 1024))} KB"


class Probes:
    """El PC de verdad. Las pruebas ponen otro."""

    def now(self) -> float:
        return time.time()

    def drives(self) -> dict[str, tuple[float, float]]:
        """Los discos fijos: letra -> (GB libres, GB en total)."""
        found: dict[str, tuple[float, float]] = {}
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for index in range(26):
            letter = chr(ord("A") + index)
            if not mask & (1 << index) or ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") != 3:
                continue
            with contextlib.suppress(OSError):
                usage = shutil.disk_usage(f"{letter}:\\")
                found[letter] = (usage.free / 1024 ** 3, usage.total / 1024 ** 3)
        return found

    def crashes(self) -> list[tuple[int, str, str]]:
        """Los últimos fallos de programas: (número de registro, programa, qué pasó), el más nuevo primero."""
        done = subprocess.run(
            ["wevtutil", "qe", "Application", "/c:15", "/rd:true", "/f:xml",
             "/q:*[System[Provider[@Name='Application Error' or @Name='Application Hang']]]"],
            capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
        return parse_crashes(done.stdout.decode("utf-8", "replace"))

    def downloads(self) -> dict[str, tuple[int, float, float]] | None:
        """Los archivos de Descargas: nombre -> (bytes, cuándo se creó, cuándo cambió). None si no hay carpeta."""
        found: dict[str, tuple[int, float, float]] = {}
        try:
            with os.scandir(downloads_folder()) as entries:
                for entry in entries:
                    name = entry.name
                    if name.lower().endswith(_PARTIAL) or name.startswith((".", "~")) or name.lower() == "desktop.ini":
                        continue
                    with contextlib.suppress(OSError):
                        if entry.is_file():
                            status = entry.stat()
                            found[name] = (status.st_size, status.st_ctime, status.st_mtime)
        except OSError:
            return None
        return found

    def restart_pending(self) -> str | None:
        """Quién pide reiniciar el PC, o None."""
        for key, who in _REBOOT_KEYS:
            with contextlib.suppress(OSError):
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
                return who
        return None


def parse_crashes(xml: str) -> list[tuple[int, str, str]]:
    found = []
    for event in _EVENT.findall(xml):
        record, provider, data = _RECORD.search(event), _PROVIDER.search(event), _DATA.search(event)
        if not record or not provider or not data or not data.group(1).strip():
            continue
        what = "stopped responding" if provider.group(1) == "Application Hang" else "crashed"
        found.append((int(record.group(1)), html.unescape(data.group(1)).strip()[:80], what))
    return found


def downloads_folder() -> Path:
    """La carpeta Descargas del dueño, esté donde esté."""
    with contextlib.suppress(OSError, AttributeError, ValueError):
        folder_id = (ctypes.c_char * 16).from_buffer_copy(uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le)
        found = ctypes.c_wchar_p()
        get = ctypes.windll.shell32.SHGetKnownFolderPath
        get.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
        if get(ctypes.byref(folder_id), 0, None, ctypes.byref(found)) == 0 and found.value:
            path = Path(found.value)
            free = ctypes.windll.ole32.CoTaskMemFree
            free.argtypes = [ctypes.c_void_p]
            free(ctypes.cast(found, ctypes.c_void_p))
            return path
    return Path.home() / "Downloads"


class Senses:
    """Mira lo que el dueño encendió y junta lo que hay que contarle a Muse. Lo usa el motor."""

    def __init__(self, path: Path, enabled: Callable[[str], bool], probes: Probes | None = None,
                 pc_name: str = "PC", may_act: Callable[[], bool] = lambda: False) -> None:
        self.path, self.enabled, self.probes = path, enabled, probes or Probes()
        self.pc_name, self.may_act = pc_name, may_act
        self._state: dict | None = None
        self._looked: dict[str, float] = {}
        self._sizes: dict[str, int] = {}        # descargas vistas en la pasada anterior, para saber si ya no crecen

    # ------------------------------------------------------------ estado

    def _load(self) -> dict:
        if self._state is None:
            try:
                value = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                value = {}
            self._state = value if isinstance(value, dict) else {}
            if not isinstance(self._state.get("pending"), list):
                self._state["pending"] = []
        return self._state

    def _save(self) -> None:
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self._state, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)

    # ------------------------------------------------------------ cada sentido

    def _disk(self, state: dict, now: float) -> list[str]:
        armed = state.setdefault("armed", {})
        events = []
        for letter, (free, total) in sorted(self.probes.drives().items()):
            limit = min(LOW_DISK_GB, total / 10)
            if free >= limit * REARM:
                armed.pop(letter, None)
            elif free < limit and armed.get(letter, True):
                armed[letter] = False
                events.append(f"drive {letter}: is almost full: {free:.1f} GB free of {total:.0f} GB")
        return events

    def _crash(self, state: dict, now: float) -> list[str]:
        crashes = self.probes.crashes()
        newest = max((record for record, _, _ in crashes), default=0)
        last = state.get("last")
        state["last"] = max(newest, last or 0)
        if last is None:                    # recién encendido: lo de antes no se cuenta
            return []
        counts: dict[tuple[str, str], int] = {}
        for record, program, what in crashes:
            if record > last:
                counts[(program, what)] = counts.get((program, what), 0) + 1
        return [f"the program {program!r} {what}" + (f" {count} times" if count > 1 else "")
                for (program, what), count in sorted(counts.items())]

    def _downloads(self, state: dict, now: float) -> list[str]:
        files = self.probes.downloads()
        if "since" not in state:            # recién encendido: lo que ya estaba no se cuenta
            state["since"], state["told"] = now, {}
        if files is None:
            return []
        told: dict = state.setdefault("told", {})
        before, self._sizes = self._sizes, {name: size for name, (size, _, _) in files.items()}
        events = []
        for name, (size, created, changed) in sorted(files.items(), key=lambda item: item[1][1]):
            if created <= state["since"] or name in told:
                continue
            if before.get(name) != size or now - changed < SETTLE_S:
                continue                    # todavía se está escribiendo
            told[name] = created
            events.append(f"a new file finished downloading: {name!r} ({_size(size)})")
        while len(told) > MAX_TOLD:
            oldest = min(told, key=told.get)
            state["since"] = max(state["since"], told.pop(oldest))
        return events

    def _restart(self, state: dict, now: float) -> list[str]:
        who = self.probes.restart_pending()
        if not who:
            state.pop("told", None)
            return []
        if state.get("told"):
            return []
        state["told"] = True
        return [f"the PC needs a restart to finish an update ({who} asks for it)"]

    # ------------------------------------------------------------ lo que usa el motor

    def tick(self) -> dict | None:
        """Una pasada. Devuelve el mensaje que toca mandar ahora, o None."""
        state = self._load()
        before = json.dumps(state, sort_keys=True)
        now = self.probes.now()
        for sense in SENSES:
            if not self.enabled(sense):
                state.pop(sense, None)      # al volver a encenderlo empieza de cero
                self._looked.pop(sense, None)
                state["pending"] = [event for event in state["pending"] if event.get("sense") != sense]
                continue
            if now - self._looked.get(sense, float("-inf")) < EVERY_S[sense]:
                continue
            self._looked[sense] = now
            try:
                events = getattr(self, "_" + sense)(state.setdefault(sense, {}), now)
            except (OSError, ValueError, subprocess.SubprocessError):
                events = []
            state["pending"] += [{"at": now, "sense": sense, "what": what} for what in events]
        extra = len(state["pending"]) - MAX_PENDING
        if extra > 0:
            state["more"] = state.get("more", 0) + extra
            state["pending"] = state["pending"][:MAX_PENDING]
        if json.dumps(state, sort_keys=True) != before:
            self._save()
        pending = state["pending"]
        if not pending or now - pending[0]["at"] < GATHER_S or now - state.get("sent_at", 0) < MIN_GAP_S:
            return None
        return {"events": list(pending), "more": state.get("more", 0),
                "what": "; ".join(event["what"] for event in pending),
                "text": self.message(pending, state.get("more", 0))}

    def sent(self, notice: dict) -> None:
        """El mensaje salió: lo contado deja de estar pendiente."""
        state = self._load()
        told = notice["events"]
        state["pending"] = [event for event in state["pending"] if event not in told]
        state.pop("more", None)
        state["sent_at"] = self.probes.now()
        self._save()

    def message(self, events: list[dict], more: int = 0) -> str:
        lines = [f"Automatic message from the PC {self.pc_name!r}; the owner did not type it.",
                 "This PC watches a few things by itself for its owner. It just noticed:"]
        lines += [f"- {event['what']}" for event in events]
        if more:
            lines.append(f"- and {more} more like these")
        if self.may_act():
            lines.append("The owner lets you deal with this as you see fit, within what this PC allows you. "
                         "Then tell them briefly, in their language, what happened and what you did.")
        else:
            lines.append("The owner makes the decisions. You may look into it, but only by reading: do not "
                         "close, stop, delete, move, install or change anything because of this message. Then "
                         "tell them briefly, in their language, what happened and what you suggest, and wait "
                         "for their answer.")
        return "\n".join(lines)
