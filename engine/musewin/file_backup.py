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

Límites: un archivo de más de 100 MiB no se copia y por eso tampoco se cambia
(``why_not`` da la causa); las copias se borran a los 14 días y, si entre todas
pasan de 1 GiB, se borran las más antiguas.
"""

from __future__ import annotations

import codecs
import difflib
import json
import logging
import os
import shutil
import tempfile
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
INDEX = "index.jsonl"

# Lo que el dueño ve al comparar una copia con el archivo de ahora (``Backups.compare``).
COMPARE_MAX_BYTES = 1024 ** 2       # más grande que esto no se compara línea a línea
COMPARE_MAX_LINES = 400             # líneas de diferencia que se enseñan
COMPARE_LINE_CHARS = 240
# Con estos estados hay algo que deshacer.
UNDOABLE = ("created", "deleted", "changed")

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
        self._protected: str | None = None

    # ------------------------------------------------------------ el índice

    def _read(self) -> list[dict]:
        try:
            lines = (self.folder / INDEX).read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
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
        try:
            with temporary.open("w", encoding="utf-8") as index:
                for entry in entries:
                    index.write(json.dumps(entry, ensure_ascii=False) + "\n")
            os.replace(temporary, self.folder / INDEX)
        finally:
            temporary.unlink(missing_ok=True)

    def _inside(self, path: str) -> bool:
        """¿Esa ruta cae dentro de la carpeta de copias? Se mira adónde lleva de verdad.

        ``realpath`` deshace los nombres cortos de Windows (``USUARI~1``), los enlaces y las uniones de
        carpetas: escrita de otra manera, la ruta sigue siendo la misma carpeta.
        """
        try:
            folder = os.path.normcase(os.path.realpath(self.folder))
            return os.path.commonpath([os.path.normcase(os.path.realpath(path)), folder]) == folder
        except (ValueError, OSError):       # otra unidad, o una ruta que Windows no sabe resolver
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
        entries = self._read()
        taken = {entry["id"] for entry in entries}
        while (name := os.urandom(3).hex()) in taken:
            pass
        moment = datetime.fromtimestamp(now).astimezone()
        entry = {"id": name, "time": moment.strftime("%Y-%m-%dT%H:%M:%S%z"), "path": path,
                 "command": command, "new": not os.path.exists(path), "copy": None, "size": 0}
        if not entry["new"]:
            size = os.path.getsize(path)
            if size > min(MAX_FILE_BYTES, MAX_TOTAL_BYTES):
                log.info("no backup before %s: the file is over %d MB", command, MAX_FILE_BYTES // 1024 ** 2)
                return None
            day = self.folder / moment.strftime("%Y-%m-%d")
            day.mkdir(parents=True, exist_ok=True)
            base = f"{moment.strftime('%H-%M-%S')} {os.path.basename(path)}"
            copy, number = day / base, 1
            while copy.exists():
                number += 1
                copy = day / f"{moment.strftime('%H-%M-%S')} ({number}) {os.path.basename(path)}"
            entry["copy"], entry["size"] = f"{day.name}/{copy.name}", size
        try:
            if not entry["new"]:
                before = os.stat(path)
                shutil.copy2(path, copy)
                after = os.stat(path)
                if (before.st_ino != after.st_ino or before.st_mtime_ns != after.st_mtime_ns
                        or copy.stat().st_size != size or after.st_size != size):
                    raise OSError("the file changed while it was being copied")
            self._prune(now, entries + [entry])
        except OSError:
            self._drop(entry)
            raise
        return entry

    def why_not(self, path: object) -> str:
        """Por qué ``keep`` no guardó nada, dicho para Muse: la causa de verdad, no siempre la copia."""
        if not isinstance(path, str) or not os.path.isabs(path):
            return "path must be an absolute Windows path"
        if self._inside(path):
            return "the folder of backups cannot be changed with the file tools; nothing was changed"
        if os.path.isdir(path):
            return "that path is a folder, not a file; nothing was changed"
        try:
            big = os.path.getsize(path) > min(MAX_FILE_BYTES, MAX_TOTAL_BYTES)
        except OSError:
            big = False
        if big:
            return (f"the file is over {MAX_FILE_BYTES // 1024 ** 2} MiB, so no backup of it can be kept and it "
                    "was not changed. If the owner really wants it replaced, do it with system.run.")
        return ("Could not save a backup first, so nothing was changed. Check the free space and the "
                "permissions of the owner's data folder.")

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

    def _prune(self, now: float, entries: list[dict] | None = None) -> None:
        saving = entries is not None
        if entries is None:
            entries = self._read()
        oldest = datetime.fromtimestamp(now - KEEP_DAYS * 86400).astimezone()
        kept, dropped = [], []
        total = sum(entry["size"] for entry in entries if entry["id"] == self._protected)
        for entry in reversed(entries):
            if entry["id"] == self._protected:
                kept.append(entry)
                continue
            try:
                when = datetime.strptime(entry.get("time", ""), "%Y-%m-%dT%H:%M:%S%z")
            except ValueError:
                when = None
            size = int(entry.get("size") or 0)
            if when is None or when < oldest or total + size > MAX_TOTAL_BYTES:
                if saving and entry is entries[-1]:
                    raise OSError("insufficient backup quota")
                dropped.append(entry)
                continue
            total += size
            kept.append(entry)
        if saving or dropped:
            self._write(list(reversed(kept)))
            for entry in dropped:
                self._drop(entry)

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

    def compare(self, name: object) -> dict:
        """Para el dueño, desde Actividad: qué pasaría al volver a esta copia. No cambia nada.

        ``state`` dice el caso: ``missing`` (no hay tal copia), ``gone`` (su archivo ya no está),
        ``folder`` (ahora hay una carpeta con ese nombre), ``already`` (era un archivo nuevo y ya
        no existe), ``same`` (el archivo está igual que en la copia), ``created`` (Muse lo creó:
        deshacer lo quita), ``deleted`` (ya no existe: deshacer lo devuelve) o ``changed``. En
        ``changed``, ``kind`` es ``text`` con las líneas de ``diff`` (``-`` como estaba en la
        copia, ``+`` como está ahora), o ``binary`` / ``big`` si no se puede enseñar.
        """
        with self._lock:
            entry = self.find(name)
            if entry is None:
                return {"state": "missing"}
            path = entry["path"]
            seen = {"id": entry["id"], "path": path, "time": entry.get("time", ""),
                    "before": entry.get("command", ""), "new": bool(entry["new"])}
            try:
                if os.path.isdir(path):
                    return {**seen, "state": "folder"}
                exists = os.path.isfile(path)
                if exists:
                    seen["size_now"] = os.path.getsize(path)
                if entry["new"]:
                    return {**seen, "state": "created" if exists else "already"}
                copy = self.folder / str(entry.get("copy"))
                if not copy.is_file():
                    return {**seen, "state": "gone"}
                seen["size_before"] = copy.stat().st_size
                if not exists:
                    return {**seen, "state": "deleted"}
                if seen["size_before"] > COMPARE_MAX_BYTES or seen["size_now"] > COMPARE_MAX_BYTES:
                    same = seen["size_before"] == seen["size_now"] and _same_bytes(copy, Path(path))
                    return {**seen, "state": "same"} if same else {**seen, "state": "changed", "kind": "big"}
                before, now = copy.read_bytes(), Path(path).read_bytes()
            except OSError as exc:
                log.warning("backup compare failed: %s", type(exc).__name__)
                return {**seen, "state": "unreadable"}
        if before == now:
            return {**seen, "state": "same"}
        old, new = _as_text(before), _as_text(now)
        if old is None or new is None:
            return {**seen, "state": "changed", "kind": "binary"}
        lines = [line.rstrip("\r\n") for line in difflib.unified_diff(
            old.splitlines(), new.splitlines(), lineterm="", n=2)][2:]      # sin la cabecera de archivos
        if not lines:       # solo cambian los finales de línea o la codificación
            return {**seen, "state": "changed", "kind": "binary"}
        shown = [line if len(line) <= COMPARE_LINE_CHARS else line[:COMPARE_LINE_CHARS] + "…"
                 for line in lines[:COMPARE_MAX_LINES]]
        return {**seen, "state": "changed", "kind": "text", "diff": shown,
                "more": max(0, len(lines) - COMPARE_MAX_LINES),
                "added": sum(1 for line in lines if line.startswith("+")),
                "removed": sum(1 for line in lines if line.startswith("-"))}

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
            self._protected = entry["id"]
            try:
                current = self._keep(path, RESTORE)
            finally:
                self._protected = None
            if current is None and os.path.exists(path):
                raise Problem("what is there now could not be kept first, so nothing was changed")
            if entry["new"]:
                if os.path.exists(path):
                    os.unlink(path)
                return {"path": path, "removed": True, "as_of": entry.get("time", ""),
                        **({"backup": current["id"]} if current and current.get("copy") else {})}
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".restore-", suffix=".tmp")
            os.close(fd)
            try:
                shutil.copy2(self.folder / entry["copy"], temporary)
                if current and current["new"]:
                    os.rename(temporary, path)
                else:
                    os.replace(temporary, path)
            except OSError:
                self.forget(current)
                raise
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return {"path": path, "size": os.path.getsize(path), "as_of": entry.get("time", ""),
                    **({"backup": current["id"]} if current else {})}


def _same_bytes(one: Path, other: Path) -> bool:
    with one.open("rb") as a, other.open("rb") as b:
        while True:
            left, right = a.read(1024 * 1024), b.read(1024 * 1024)
            if left != right:
                return False
            if not left:
                return True


def _as_text(data: bytes) -> str | None:
    """El texto de un archivo, o None si no parece texto."""
    for mark, encoding in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
                           (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(mark):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                return None
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None
