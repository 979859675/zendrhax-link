"""Diagnóstico: qué falla para que este PC hable con Muse, y por dónde se arregla.

Lo pide el dueño desde la página «Diagnóstico» de la app. El motor mira cada
pieza y devuelve una lista de comprobaciones; la app las cuenta en el idioma del
dueño y ofrece el arreglo.

Dos reglas:

- **Solo mira.** No cambia nada, no reintenta la conexión, no toca el Bluetooth.
  Lo único que sale a la red es lo que el motor ya hace para conectarse: abrir
  una conexión con el servidor de Muse (sin credenciales) y leer su hora.
- **Nada personal sale de aquí.** Cada comprobación es un identificador, un
  estado y un código, con números a lo sumo. Ni el nombre del PC, ni el de
  Muse, ni rutas, ni el token, ni líneas del registro: el informe que el dueño
  copia para pedir ayuda se hace solo con esto.
"""

from __future__ import annotations

import ctypes
import email.utils
import http.client
import logging
import os
import platform
import socket
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from musegadget import config, network, tls

from musewin import secret_store

log = logging.getLogger(__name__)

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"

# Lo que Muse puede llegar a hacer; si todo está en «no permitir», conecta pero no sirve de nada.
ACTING = ("system.run", "file.read", "file.write", "screen.capture", "screen.input")
MAX_CLOCK_SKEW_S = 300
# Por qué Windows no puede arrancar la máquina virtual de WSL, y cómo de grave es: lo que activa el
# asistente es un aviso; lo que tiene que hacer el dueño (la BIOS), un fallo.
VIRTUAL = {"": OK, "feature_off": INFO, "not_running": WARN, "firmware_off": FAIL, "unavailable": FAIL}
PROBE_TIMEOUT_S = 6.0
# Plantillas del SDK oficial que dicen cómo acabó un intento de conexión. Se compara la plantilla, no el
# texto ya formado: así nunca se guarda un dato del dueño. Si el SDK las cambia, solo se pierde el detalle.
_SESSION_ENDED = "session ended: %s after %.0fs"
_TOKEN_REJECTED = "device token rejected by the API; refreshing"
_PAIRING_REMOVED = "pairing removed; run `musegadget pair` to set up again"


class Journal(logging.Handler):
    """Lo que el motor ha ido registrando desde que arrancó, reducido a contadores."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self._guard = threading.Lock()
        self.link = ""              # connecting, connected, disconnected: lo último que supo la app
        self.last_outcome = ""      # closed, auth_rejected, forbidden, unpaired: cómo acabó la última sesión
        self.token_rejected = 0
        self.pairing_removed = False
        self.sessions = 0
        self.warnings = 0
        self.errors = 0
        self.kinds: dict[str, int] = {}

    def emit(self, record: logging.LogRecord) -> None:
        try:
            template = record.msg if isinstance(record.msg, str) else ""
            with self._guard:
                if template == _SESSION_ENDED and record.args:
                    self.sessions += 1
                    self.last_outcome = str(record.args[0])[:20]
                elif template == _TOKEN_REJECTED:
                    self.token_rejected += 1
                elif template == _PAIRING_REMOVED:
                    self.pairing_removed = True
                if record.levelno >= logging.ERROR:
                    self.errors += 1
                elif record.levelno >= logging.WARNING:
                    self.warnings += 1
                if record.exc_info and record.exc_info[0] is not None:
                    name = record.exc_info[0].__name__[:40]
                    if len(self.kinds) < 12 or name in self.kinds:
                        self.kinds[name] = self.kinds.get(name, 0) + 1
        except Exception:       # noqa: BLE001 - registrar nunca puede tumbar al motor
            pass

    def note_status(self, state: object) -> None:
        with self._guard:
            self.link = str(state)[:20]
            if self.link == "connected":
                self.token_rejected, self.pairing_removed, self.last_outcome = 0, False, ""

    def snapshot(self) -> dict:
        with self._guard:
            return {"link": self.link, "last_outcome": self.last_outcome, "token_rejected": self.token_rejected,
                    "pairing_removed": self.pairing_removed, "sessions": self.sessions,
                    "warnings": self.warnings, "errors": self.errors, "kinds": dict(self.kinds)}


# ---------------------------------------------------------------- mirar


def windows_online() -> bool | None:
    """Lo que Windows cree: si hay salida a Internet. ``None`` si no se pudo preguntar."""
    try:
        flags = ctypes.c_ulong(0)
        return bool(ctypes.windll.wininet.InternetGetConnectedState(ctypes.byref(flags), 0))
    except (OSError, AttributeError):
        return None


def _head(host: str) -> tuple[str, str]:
    """Abre HTTPS con el servidor y devuelve (``ok`` | ``cert`` | ``tls`` | ``closed``, su cabecera ``Date``)."""
    connection = http.client.HTTPSConnection(host, timeout=PROBE_TIMEOUT_S, context=tls.client_context())
    try:
        connection.request("HEAD", "/", headers={"User-Agent": "zendrhax-link-diagnosis"})
        return "ok", connection.getresponse().getheader("Date") or ""
    except ssl.SSLCertVerificationError:
        return "cert", ""
    except ssl.SSLError:
        return "tls", ""
    except (OSError, http.client.HTTPException):
        return "closed", ""
    finally:
        connection.close()


def look_at_network(host: str | None = None, *, is_online: Callable[[], bool] | None = None,
                    resolves: Callable[[str], bool] | None = None, head: Callable[[str], tuple[str, str]] = _head,
                    proxy: Callable[[], str | None] = network.api_proxy,
                    system_online: Callable[[], bool | None] = windows_online,
                    now: Callable[[], float] = time.time) -> dict:
    """Si se llega al servidor de Muse y, si no, por qué. Nunca lanza."""
    host = host or network._api_host()

    def default_resolves(name: str) -> bool:
        try:
            return bool(socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM))
        except OSError:
            return False

    try:
        through_proxy = proxy() is not None
    except Exception:       # noqa: BLE001
        through_proxy = False
    found: dict = {"proxy": through_proxy, "reach": "ok", "skew_s": None}
    try:
        reachable = (is_online or (lambda: network.is_online(PROBE_TIMEOUT_S)))()
    except Exception:       # noqa: BLE001
        reachable = False
    if not reachable:
        if system_online() is False:
            found["reach"] = "no_internet"
        elif not through_proxy and not (resolves or default_resolves)(host):
            found["reach"] = "dns"
        else:
            found["reach"] = "blocked"
        return found
    if through_proxy:       # la conexión cifrada la abre el SDK a través del proxy; aquí no se repite
        return found
    try:
        state, date = head(host)
    except Exception:       # noqa: BLE001
        state, date = "closed", ""
    if state in ("cert", "tls"):
        found["reach"] = state
    if date:
        try:
            found["skew_s"] = round(now() - email.utils.parsedate_to_datetime(date).timestamp())
        except (TypeError, ValueError, OverflowError):
            pass
    return found


def data_writable(folder: Path) -> bool:
    probe = folder / f".diagnosis-{os.getpid()}.tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        try:
            probe.unlink()
        except OSError:
            pass
        return False


# ---------------------------------------------------------------- decidir


def _check(name: str, state: str, code: str, **args) -> dict:
    return {"id": name, "state": state, "code": code, "args": args}


def checks(facts: dict) -> list[dict]:
    """Las comprobaciones, de la más básica a la más concreta. Función pura: se prueba sin PC."""
    found: list[dict] = []
    token = facts.get("token")
    found.append(_check("token", OK, "saved") if token is None
                 else _check("token", FAIL, "not_a_token" if token == "not_a_token" else "missing"))
    credentials = facts.get("credentials")
    if credentials in ("plain", "waiting", "unreadable", "encrypted"):
        found.append(_check("credentials", OK if credentials == "encrypted" else WARN, credentials))
    paired = bool(facts.get("paired"))
    if not paired:
        found.append(_check("paired", FAIL, "not_paired"))
    elif facts.get("pairing_problem"):
        found.append(_check("paired", FAIL, "pairing_broken"))
    else:
        found.append(_check("paired", OK, "paired"))
    ready = token is None and paired and not facts.get("pairing_problem")

    net = facts.get("network") or {}
    reach, skew = net.get("reach", "ok"), net.get("skew_s")
    if reach != "ok":
        found.append(_check("internet", FAIL, reach, proxy=bool(net.get("proxy"))))
    elif isinstance(skew, (int, float)) and abs(skew) > MAX_CLOCK_SKEW_S:
        found.append(_check("internet", WARN, "clock", minutes=round(abs(skew) / 60)))
    else:
        found.append(_check("internet", OK, "reachable", proxy=bool(net.get("proxy"))))

    journal = facts.get("journal") or {}
    link, outcome = journal.get("link", ""), journal.get("last_outcome", "")
    if not ready:
        found.append(_check("link", INFO, "not_ready"))
    elif link == "connected":
        found.append(_check("link", OK, "connected"))
    elif journal.get("pairing_removed") or outcome == "unpaired":
        found.append(_check("link", FAIL, "removed"))
    elif journal.get("token_rejected", 0) >= 2 or outcome == "auth_rejected":
        found.append(_check("link", FAIL, "rejected"))
    elif outcome == "forbidden":
        found.append(_check("link", FAIL, "forbidden"))
    elif reach != "ok":
        found.append(_check("link", FAIL, "no_network"))
    elif link == "connecting" or not link:
        found.append(_check("link", WARN, "connecting"))
    else:
        found.append(_check("link", WARN, "retrying", sessions=int(journal.get("sessions", 0))))

    found.append(_check("pause", WARN, "paused") if facts.get("paused") else _check("pause", OK, "running"))
    modes = facts.get("modes") or {}
    if modes and all(modes.get(name) == "deny" for name in ACTING):
        found.append(_check("permissions", WARN, "all_denied"))
    else:
        asking = sum(1 for name in ACTING if modes.get(name) == "ask")
        allowed = sum(1 for name in ACTING if modes.get(name) == "allow")
        found.append(_check("permissions", OK, "set", allowed=allowed, asking=asking,
                            denied=len(ACTING) - allowed - asking))
    found.append(_check("data", OK, "writable") if facts.get("data_writable", True)
                 else _check("data", FAIL, "not_writable"))

    pairing = facts.get("pairing")
    if not isinstance(pairing, dict) or not pairing.get("known"):
        found.append(_check("bluetooth", INFO, "unknown"))
        return found
    bluetooth = pairing.get("bluetooth", "ok")
    if pairing.get("busy"):
        found.append(_check("bluetooth", INFO, "busy"))
    elif bluetooth == "lent":
        found.append(_check("bluetooth", FAIL, "lent"))
    elif bluetooth == "broken":
        found.append(_check("bluetooth", FAIL, "broken"))
    elif bluetooth == "unknown":
        found.append(_check("bluetooth", WARN, "unsure"))
    elif not pairing.get("adapter"):
        # Sin Bluetooth no se puede vincular; ya vinculado, no hace falta para nada.
        found.append(_check("bluetooth", INFO if paired else FAIL, "none"))
    else:
        found.append(_check("bluetooth", OK, "working"))
    if not pairing.get("busy") and bluetooth == "ok" and pairing.get("adapter"):
        # Vincular lo comparte por USB/IP; después ya no hace falta y usbipd escucha en la red local.
        found.append(_check("sharing", WARN, "shared") if pairing.get("shared") else _check("sharing", OK, "private"))
    if pairing.get("copy_left"):
        found.append(_check("linux_copy", WARN, "left"))
    steps = {str(step.get("id")): step.get("state") for step in pairing.get("steps") or [] if isinstance(step, dict)}
    missing = [name for name in ("wsl", "linux", "usbipd") if steps.get(name) != "done"]
    vm = pairing.get("vm")
    if not paired and vm in VIRTUAL:
        # WSL 2 es una máquina virtual: si Windows no puede arrancarla, el Linux de vinculación no se crea.
        found.append(_check("virtual", VIRTUAL[vm], vm or "ready"))
        if vm and pairing.get("wsl_current") and "wsl" in missing:
            missing.remove("wsl")       # WSL está; lo que falta ya lo dice la línea de arriba
    if paired:
        found.append(_check("tools", INFO, "not_needed"))
    elif missing:
        found.append(_check("tools", INFO, "missing", **{name: name in missing for name in ("wsl", "linux", "usbipd")}))
    else:
        found.append(_check("tools", OK, "ready"))
    return found


# ---------------------------------------------------------------- el conjunto


class Diagnosis:
    """Reúne los datos y da las comprobaciones. Una pasada a la vez."""

    def __init__(self, journal: Journal, *, token_problem: Callable[[], str | None],
                 paused: Callable[[], bool], modes: Callable[[], dict], data_dir: Path,
                 pairing=None, version: str = "", look: Callable[[], dict] = look_at_network) -> None:
        self.journal = journal
        self.token_problem = token_problem
        self.paused = paused
        self.modes = modes
        self.data_dir = data_dir
        self.pairing = pairing
        self.version = version
        self.look = look
        self._busy = threading.Lock()

    def facts(self) -> dict:
        problem = None
        try:
            saved = config.load_json(config.PAIRING_FILE)
        except OSError:
            saved = {}          # está, pero ahora mismo no se deja leer: lo dice «credentials»
        if saved:
            try:
                problem = config.pairing_problem(saved)
            except Exception:       # noqa: BLE001
                problem = "unreadable"
        pairing = None
        if self.pairing is not None:
            try:
                self.pairing.refresh()      # vuelve a mirar WSL y el Bluetooth; no hace nada si hay una tarea
                self.pairing.wait(60)
                pairing = self.pairing.snapshot()
            except Exception:       # noqa: BLE001
                log.info("diagnosis: the pairing assistant could not be asked")
        modes = self.modes()
        return {
            "token": self.token_problem(), "credentials": secret_store.state(config),
            "paired": saved is not None, "pairing_problem": problem is not None,
            "network": self.look(), "journal": self.journal.snapshot(), "paused": bool(self.paused()),
            "modes": {name: modes.get(name, "ask") for name in ACTING},
            "data_writable": data_writable(self.data_dir), "pairing": pairing,
        }

    def run(self) -> dict:
        """Lo que se le cuenta a la app. Nunca lanza."""
        if not self._busy.acquire(blocking=False):
            return {"event": "diagnosis", "busy": True}
        try:
            started = time.monotonic()
            facts = self.facts()
            journal = facts["journal"]
            found = checks(facts)
            log.info("diagnosis: %d checks, %d failing, in %.1fs", len(found),
                     sum(1 for check in found if check["state"] == FAIL), time.monotonic() - started)
            return {
                "event": "diagnosis", "checks": found,
                # Para el informe: versiones y contadores. Nada que diga de quién es el PC.
                "about": {
                    "engine": self.version, "python": ".".join(str(part) for part in sys.version_info[:3]),
                    "windows": platform.version(), "arch": platform.machine(),
                    "warnings": journal["warnings"], "errors": journal["errors"],
                    "sessions": journal["sessions"], "kinds": journal["kinds"],
                },
            }
        except Exception:       # noqa: BLE001 - el diagnóstico no puede ser otra cosa que falla
            log.exception("diagnosis: could not finish")
            return {"event": "diagnosis", "failed": True}
        finally:
            self._busy.release()
