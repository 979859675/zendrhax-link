"""Aprobación del dueño antes de cada comando de Muse.

``Approver.check`` decide si un comando se ejecuta. Primero mira lo que el
dueño eligió para ese tipo de comando (``permissions``): desactivado, sin
preguntar o, lo normal, preguntar en pantalla con el comando o la ruta exactos.
Sin respuesta, no se ejecuta.

Un archivo grande llega en varios trozos: aprobar el primero cubre los
siguientes del mismo archivo durante unos minutos.

"Permitir siempre" guarda una regla (``Rules``) para ese comando exacto en esa
carpeta, o para leer ese archivo. Escribir archivos se pregunta siempre.

Quién pregunta lo decide ``ask``: la app (``app_link.AppLink.ask``) o, sin
app, un cuadro de diálogo de Windows (``ask_with_dialog``).
"""

from __future__ import annotations

import ctypes
import enum
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from musewin import permissions as modes
from musewin.permissions import Permissions

log = logging.getLogger(__name__)

ASK_TIMEOUT_S = 120
CONTINUATION_S = 600
# Lo que cabe en un cuadro de diálogo sin salirse de la pantalla.
MAX_SHOWN_CHARS = 1500
MAX_SHOWN_LINES = 24


class Decision(enum.Enum):
    ALLOW = "allow"
    ALLOW_ALWAYS = "always"     # permitido, y a partir de ahora sin preguntar
    RULE = "rule"               # permitido por una regla guardada antes
    AUTO = "auto"               # permitido sin preguntar, por la configuración
    DENY = "deny"
    TIMEOUT = "timeout"
    OFF = "off"                 # ese tipo de comando está desactivado en la configuración

    @property
    def allowed(self) -> bool:
        return self in (Decision.ALLOW, Decision.ALLOW_ALWAYS, Decision.RULE, Decision.AUTO)


@dataclass(frozen=True)
class Request:
    command: str
    title: str
    detail: str
    # Lo que se guardaría con "permitir siempre"; None si este comando se pregunta siempre.
    rule: dict | None = None


Ask = Callable[[Request], Decision]


def describe(name: str, params: dict) -> tuple[str, str]:
    """Título y detalle, completos, que ve el usuario para decidir."""
    if name == "system.run":
        detail = str(params.get("command", ""))
        if params.get("cwd"):
            detail += f"\n\nCarpeta: {params['cwd']}"
        return "Muse quiere ejecutar este comando en tu PC:", detail
    if name == "file.read":
        return "Muse quiere leer este archivo de tu PC:", str(params.get("path", ""))
    if name == "file.write":
        action = "sobrescribir" if os.path.exists(str(params.get("path", ""))) else "crear"
        return f"Muse quiere {action} este archivo en tu PC:", str(params.get("path", ""))
    return (f"Muse quiere usar el comando «{name}» en tu PC:",
            json.dumps(params, ensure_ascii=False, indent=1))


def rule_for(name: str, params: dict) -> dict | None:
    """La regla que cubre exactamente esta petición, si se puede recordar."""
    if name == "system.run" and isinstance(params.get("command"), str):
        return {"command": name, "text": params["command"], "cwd": str(params.get("cwd") or "")}
    if name == "file.read" and isinstance(params.get("path"), str):
        return {"command": name, "text": os.path.normcase(os.path.normpath(params["path"])), "cwd": ""}
    return None


def summary(name: str, params: dict) -> str:
    """Una línea para el registro de actividad, sin contenido de archivos."""
    if name == "system.run":
        return str(params.get("command", ""))[:500]
    if name in ("file.read", "file.write"):
        return f"{params.get('path', '')} @{int(params.get('offset') or 0)}"
    return ""


def trimmed(text: str) -> str:
    """El texto recortado a lo que cabe en un cuadro de diálogo, avisando si se recorta."""
    lines = text.splitlines() or [""]
    shown = "\n".join(lines[:MAX_SHOWN_LINES])[:MAX_SHOWN_CHARS]
    if shown != text:
        shown += (f"\n\n[RECORTADO: se muestran {len(shown)} de {len(text)} caracteres. "
                  "Si no ves el comando entero, pulsa No.]")
    return shown


def _continuation_key(name: str, params: dict) -> tuple[str, str] | None:
    if name not in ("file.read", "file.write"):
        return None
    path = params.get("path")
    if not isinstance(path, str) or not path:
        return None
    return name, os.path.normcase(os.path.normpath(path))


class Rules:
    """Las reglas de "permitir siempre", en un archivo JSON que el usuario puede leer."""

    def __init__(self, path: Path, on_change: Callable[[list], None] | None = None) -> None:
        self.path = path
        self._on_change = on_change
        self._lock = threading.Lock()
        self._rules = self._load()

    def _load(self) -> list[dict]:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(saved, list):
            return []
        return [r for r in (_clean_rule(item) for item in saved) if r is not None]

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(rule) for rule in self._rules]

    def allows(self, rule: dict) -> bool:
        with self._lock:
            return rule in self._rules

    def add(self, rule: dict) -> None:
        self._change(lambda rules: rules if rule in rules else rules + [rule])

    def remove(self, rule: object) -> None:
        self._change(lambda rules: [r for r in rules if r != rule])

    def _change(self, edit: Callable[[list], list]) -> None:
        with self._lock:
            self._rules = edit(self._rules)
            current = [dict(rule) for rule in self._rules]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            partial = self.path.with_suffix(".tmp")
            partial.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(partial, self.path)
        if self._on_change is not None:
            self._on_change(current)


def _clean_rule(item: object) -> dict | None:
    if not isinstance(item, dict):
        return None
    rule = {key: item.get(key) for key in ("command", "text", "cwd")}
    if rule["command"] not in ("system.run", "file.read"):
        return None
    return rule if all(isinstance(value, str) for value in rule.values()) else None


class Approver:
    def __init__(self, ask: Ask, rules: Rules | None = None,
                 permissions: Permissions | None = None) -> None:
        self._ask = ask
        self._rules = rules
        self._permissions = permissions
        self._asking = threading.Lock()     # una pregunta en pantalla cada vez
        self._lock = threading.Lock()
        self._continuations: dict[tuple[str, str], float] = {}

    def check(self, name: str, params: dict) -> Decision:
        """Nunca lanza: ante cualquier fallo, no se ejecuta."""
        try:
            return self._check(name, params)
        except Exception:
            log.exception("approval failed; command not allowed")
            return Decision.DENY

    def _check(self, name: str, params: dict) -> Decision:
        if name == "device.guide":      # la guía del dispositivo: texto fijo, sin datos del usuario
            return Decision.AUTO
        mode = self._permissions.mode(name) if self._permissions is not None else modes.default_mode(name)
        if mode == modes.DENY:
            return Decision.OFF
        if mode == modes.ALLOW:
            return Decision.AUTO
        key = _continuation_key(name, params)
        try:
            offset = int(params.get("offset") or 0)
        except (TypeError, ValueError):
            offset = 0
        if key is not None and offset > 0 and self._continues(key):
            return Decision.ALLOW
        rule = rule_for(name, params) if self._rules is not None else None
        if rule is not None and self._rules.allows(rule):
            return Decision.RULE
        title, detail = describe(name, params)
        with self._asking:
            decision = self._ask(Request(name, title, detail, rule))
        if decision is Decision.ALLOW_ALWAYS:
            if rule is None:
                decision = Decision.ALLOW
            else:
                self._rules.add(rule)
        elif decision in (Decision.RULE, Decision.AUTO, Decision.OFF):   # solo las decide este módulo
            decision = Decision.DENY
        if key is not None:
            with self._lock:
                if decision.allowed:
                    self._continuations[key] = time.monotonic()
                else:
                    self._continuations.pop(key, None)
        return decision

    def _continues(self, key: tuple[str, str]) -> bool:
        with self._lock:
            approved = self._continuations.get(key)
            if approved is None or time.monotonic() - approved > CONTINUATION_S:
                self._continuations.pop(key, None)
                return False
            self._continuations[key] = time.monotonic()
            return True


def ask_with_dialog(request: Request) -> Decision:
    """Cuadro Sí/No de Windows, siempre encima; «No» por defecto y al agotar el tiempo."""
    MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2 = 0x4, 0x30, 0x100
    MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000
    IDYES = 6
    text = (f"{request.title}\n\n{trimmed(request.detail)}\n\n¿Permitir?\n\n"
            f"Sin respuesta en {ASK_TIMEOUT_S // 60} minutos, no se ejecuta.")
    user32 = ctypes.windll.user32
    user32.MessageBoxTimeoutW.argtypes = [
        ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
        ctypes.c_uint, ctypes.c_ushort, ctypes.c_ulong,
    ]
    answer = user32.MessageBoxTimeoutW(
        None, text, "Muse para Windows",
        MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST,
        0, ASK_TIMEOUT_S * 1000,
    )
    if answer == IDYES:
        return Decision.ALLOW
    return Decision.TIMEOUT if answer == 32000 else Decision.DENY


class ActivityLog:
    """Una línea JSON por comando: qué pidió Muse, qué se decidió y cómo acabó."""

    def __init__(self, path: Path, on_record: Callable[[dict], None] | None = None) -> None:
        self.path = path
        self._on_record = on_record
        self._lock = threading.Lock()

    def record(self, name: str, params: dict, decision: Decision,
               result: dict, duration_ms: int) -> None:
        entry = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "command": name,
            "summary": summary(name, params),
            "decision": decision.value,
            "ok": bool(result.get("ok")),
            "duration_ms": duration_ms,
        }
        if not entry["ok"]:
            entry["error"] = str(result.get("error", ""))[:300]
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("could not write the activity log: %s", type(exc).__name__)
        if self._on_record is not None:
            self._on_record(entry)
