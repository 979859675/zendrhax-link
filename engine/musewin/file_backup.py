"""La red de seguridad de los archivos: una copia antes de cada cambio.

Antes de que ``file.write`` o ``file.edit`` cambien un archivo, se guarda aquí
cómo estaba. ``file.backups`` enseña a Muse las copias y ``file.restore``
devuelve un archivo a una de ellas. Restaurar también guarda antes lo que
había, así que deshacer se puede deshacer.

Las copias están en una carpeta que el dueño puede abrir y entender sin la
app: una carpeta por día y, dentro, cada archivo con la hora delante de su
nombre. ``index.jsonl`` dice de dónde salió cada una.

Lo que NO cubre: lo que Muse cambie o borre con un comando (``system.run``),
porque ahí la app no sabe qué archivos se tocan.

Límites: no se copian archivos de más de 100 MB, las copias se borran a los
14 días y, si entre todas pasan de 1 GB, se borran las más antiguas.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

LIST = "file.backups"
RESTORE = "file.restore"

KEEP_DAYS = 14
MAX_TOTAL_BYTES = 1024 ** 3
MAX_FILE_BYTES = 100 * 1024 ** 2
DEFAULT_LISTED = 20
MAX_LISTED = 100
PRUNE_EVERY_S = 3600.0
INDEX = "index.jsonl"

LIST_SPEC = {
    "description": (
        "List the copies this PC kept of files before file.write or file.edit changed them "
        "(newest first), with the id that file.restore takes. Copies are kept "
        f"{KEEP_DAYS} days; files over {MAX_FILE_BYTES // 1024 ** 2} MB and anything changed "
        "with system.run are not kept. The owner is not asked."
    ),
    "required": {},
    "optional": {
        "path": {"type": "string", "description": "Only this file, or the files under this folder."},
        "limit": {"type": "integer", "description": f"How many, up to {MAX_LISTED}. Default {DEFAULT_LISTED}."},
    },
}

RESTORE_SPEC = {
    "description": (
        "Undo a change: put a file back as it was in one of its kept copies (the 'backup' id "
        "that file.write and file.edit return, or one from file.backups). For a file that "
        "did not exist before, it removes the file. What is there now is kept first, so a "
        "restore can itself be undone."
    ),
    "required": {"id": {"type": "string", "description": "The backup id."}},
    "optional": {"reason": {"type": "string", "description": "Why, in a few words; the owner sees it."}},
}


class Problem(Exception):
    """Algo que se le dice a Muse tal cual."""


class Backups:
    def __init__(self, folder: Path, clock=time.time) -> None:
        self.folder = Path(folder)
        self._clock = clock
        self._lock = threading.RLock()
        self._pruned_at = 0.0

    # ------------------------------------------------------------ el índice

    def _read(self) -> list[dict]:
        try:
            lines = (self.folder / INDEX).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        found = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("path"), str):
                found.append(entry)
        return found

    def _write(self, entries: list[dict]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / (INDEX + ".tmp")
        temporary.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries),
                             encoding="utf-8")
        os.replace(temporary, self.folder / INDEX)

    def _inside(self, path: str) -> bool:
        try:
            return os.path.commonpath([os.path.normcase(os.path.abspath(path)),
                                       os.path.normcase(str(self.folder.resolve()))]) == \
                os.path.normcase(str(self.folder.resolve()))
        except ValueError:      # otra unidad
            return False

    # ------------------------------------------------------------- guardar

    def keep(self, path: str, command: str) -> dict | None:
        """Guarda cómo está ``path`` antes de cambiarlo. None si no hay nada que guardar o no se pudo.

        Un archivo que aún no existe también se anota: deshacer ese cambio es quitarlo.
        """
        with self._lock:
            try:
                return self._keep(path, command)
            except OSError as exc:
                log.warning("no backup was kept before %s: %s", command, exc.strerror or type(exc).__name__)
                return None

    def _keep(self, path: str, command: str) -> dict | None:
        if not isinstance(path, str) or not os.path.isabs(path) or self._inside(path):
            return None
        path = os.path.abspath(path)
        if os.path.isdir(path):
            return None
        now = self._clock()
        self._prune(now)
        entries = self._read()
        taken = {entry["id"] for entry in entries}
        while (name := os.urandom(3).hex()) in taken:
            pass
        moment = datetime.fromtimestamp(now).astimezone()
        entry = {"id": name, "time": moment.strftime("%Y-%m-%dT%H:%M:%S%z"), "path": path,
                 "command": command, "new": not os.path.exists(path), "copy": None, "size": 0}
        if not entry["new"]:
            size = os.path.getsize(path)
            if size > MAX_FILE_BYTES:
                log.info("no backup before %s: the file is over %d MB", command, MAX_FILE_BYTES // 1024 ** 2)
                return None
            day = self.folder / moment.strftime("%Y-%m-%d")
            day.mkdir(parents=True, exist_ok=True)
            base = f"{moment.strftime('%H-%M-%S')} {os.path.basename(path)}"
            copy, number = day / base, 1
            while copy.exists():
                number += 1
                copy = day / f"{moment.strftime('%H-%M-%S')} ({number}) {os.path.basename(path)}"
            shutil.copy2(path, copy)
            entry["copy"], entry["size"] = f"{day.name}/{copy.name}", size
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / INDEX, "a", encoding="utf-8") as index:
            index.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def forget(self, entry: dict | None) -> None:
        """El cambio no llegó a hacerse: la copia sobra."""
        if not entry:
            return
        with self._lock:
            try:
                self._write([other for other in self._read() if other["id"] != entry["id"]])
                self._drop(entry)
            except OSError:
                pass

    def _drop(self, entry: dict) -> None:
        if not entry.get("copy"):
            return
        copy = self.folder / entry["copy"]
        try:
            copy.unlink()
            copy.parent.rmdir()     # solo se borra si quedó vacía
        except OSError:
            pass

    def _prune(self, now: float) -> None:
        if now - self._pruned_at < PRUNE_EVERY_S:
            return
        self._pruned_at = now
        entries = self._read()
        oldest = datetime.fromtimestamp(now - KEEP_DAYS * 86400).astimezone()
        kept, total = [], 0
        for entry in reversed(entries):     # de la más nueva a la más antigua
            try:
                when = datetime.strptime(entry.get("time", ""), "%Y-%m-%dT%H:%M:%S%z")
            except ValueError:
                when = None
            size = int(entry.get("size") or 0)
            if when is None or when < oldest or total + size > MAX_TOTAL_BYTES:
                self._drop(entry)
                continue
            total += size
            kept.append(entry)
        if len(kept) != len(entries):
            self._write(list(reversed(kept)))

    # --------------------------------------------------- lo que pide Muse

    def find(self, name: object) -> dict | None:
        if not isinstance(name, str) or not name.strip():
            return None
        with self._lock:
            return next((entry for entry in self._read() if entry["id"] == name.strip().lower()), None)

    def objection(self, params: dict) -> str | None:
        """Lo que está mal en una petición de ``file.restore``, antes de preguntar al dueño."""
        if not isinstance(params.get("id"), str) or not params["id"].strip():
            return "id is required: the 'backup' id from file.create, file.edit or file.write, or one from file.backups"
        entry = self.find(params["id"])
        if entry is None:
            return "there is no backup with that id; file.backups lists the ones that are kept"
        if not entry["new"] and not (self.folder / str(entry.get("copy"))).is_file():
            return "that copy is gone; file.backups lists the ones that are kept"
        return None

    def resolved(self, params: dict) -> dict:
        """Los parámetros de ``file.restore`` con el archivo y el momento de la copia, para enseñarlos."""
        entry = self.find(params.get("id"))
        if entry is None:
            return params
        return {**params, "path": entry["path"], "saved": entry.get("time", ""), "new": bool(entry["new"])}

    def listed(self, params: dict) -> dict:
        """``file.backups``."""
        wanted = params.get("path")
        if wanted is not None and (not isinstance(wanted, str) or not os.path.isabs(wanted)):
            raise Problem("path must be an absolute Windows path")
        try:
            limit = int(params.get("limit") or DEFAULT_LISTED)
        except (TypeError, ValueError):
            raise Problem("limit must be a whole number") from None
        limit = max(1, min(limit, MAX_LISTED))
        with self._lock:
            self._prune(self._clock())
            entries = list(reversed(self._read()))
        if wanted:
            base = os.path.normcase(os.path.abspath(wanted))
            entries = [entry for entry in entries
                       if os.path.normcase(entry["path"]) == base
                       or os.path.normcase(entry["path"]).startswith(base.rstrip("\\/") + os.sep)]
        return {
            "backups": [{"id": entry["id"], "time": entry.get("time", ""), "path": entry["path"],
                         "before": entry.get("command", ""),
                         **({"new": True} if entry["new"] else {"size": int(entry.get("size") or 0)})}
                        for entry in entries[:limit]],
            "total": len(entries),
            "kept_days": KEEP_DAYS,
            "note": "'new' means the file did not exist before that change: restoring removes it. "
                    "Changes made with system.run are not here.",
        }

    def restore(self, params: dict) -> dict:
        """``file.restore``: deja el archivo como en la copia, guardando antes lo que hay."""
        problem = self.objection(params)
        if problem:
            raise Problem(problem)
        with self._lock:
            entry = self.find(params["id"])
            if entry is None:
                raise Problem("there is no backup with that id")
            path = entry["path"]
            if os.path.isdir(path):
                raise Problem("there is a folder with that name now; nothing was changed")
            if entry["new"] and not os.path.exists(path):
                raise Problem("that file is already gone; there is nothing to undo")
            current = self._keep(path, RESTORE)
            if current is None and os.path.exists(path):
                raise Problem("what is there now could not be kept first, so nothing was changed")
            if entry["new"]:
                if os.path.exists(path):
                    os.unlink(path)
                return {"path": path, "removed": True, "as_of": entry.get("time", ""),
                        **({"backup": current["id"]} if current and current.get("copy") else {})}
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temporary = f"{path}.musewin-{os.getpid()}.tmp"
            try:
                shutil.copy2(self.folder / entry["copy"], temporary)
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return {"path": path, "size": os.path.getsize(path), "as_of": entry.get("time", ""),
                    **({"backup": current["id"]} if current else {})}
