"""Que el PC no se suspenda a mitad de un trabajo de Muse.

Windows se suspende por inactividad aunque haya una compilación en marcha: si
el dueño no está, Muse pierde el PC a medias. Mientras Muse trabaja, el motor
le pide a Windows que no se suspenda, y lo suelta cuando deja de hacerlo.

Cuándo se mantiene despierto:

- mientras un comando de Muse se está ejecutando,
- durante 10 minutos después de su último comando (entre uno y otro, piensa), y
- mientras una de sus sesiones tiene algo corriendo, hasta 3 horas después de
  su último comando: un servidor que se queda abierto no desvela el PC para
  siempre.

Y cuándo no: si el dueño lo apagó en la app, o con poca batería.

Solo se evita la suspensión por inactividad. La pantalla se apaga como
siempre, y cerrar la tapa o pulsar el botón de encendido suspende igual.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from typing import Callable

log = logging.getLogger(__name__)

GRACE_S = 600                   # tras el último comando de Muse
SESSION_LIMIT_S = 3 * 3600      # con una sesión ocupada, como mucho este tiempo tras su último comando
LOW_BATTERY = 25                # por debajo de este %, sin enchufar, no se mantiene despierto
REASON = "Zendrhax Link: Muse is working on this PC"

_SYSTEM_REQUIRED = 1            # PowerRequestSystemRequired


class _ReasonContext(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("Flags", wintypes.DWORD),
                ("SimpleReasonString", wintypes.LPWSTR), ("_rest", ctypes.c_void_p * 2)]


class PowerRequest:
    """La petición a Windows de no suspenderse. Vale desde cualquier hilo."""

    def __init__(self, reason: str = REASON) -> None:
        self._reason = reason
        self._handle = None

    def _open(self) -> bool:
        if self._handle is not None:
            return True
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.PowerCreateRequest.restype = wintypes.HANDLE
            kernel32.PowerCreateRequest.argtypes = [ctypes.POINTER(_ReasonContext)]
            context = _ReasonContext(Version=0, Flags=1, SimpleReasonString=self._reason)   # texto simple
            handle = kernel32.PowerCreateRequest(ctypes.byref(context))
        except (OSError, AttributeError):
            return False
        if not handle or handle == wintypes.HANDLE(-1).value:
            return False
        self._handle = handle
        return True

    def hold(self) -> bool:
        if not self._open():
            return False
        kernel32 = ctypes.windll.kernel32
        kernel32.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
        return bool(kernel32.PowerSetRequest(self._handle, _SYSTEM_REQUIRED))

    def release(self) -> None:
        if self._handle is None:
            return
        kernel32 = ctypes.windll.kernel32
        kernel32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel32.PowerClearRequest(self._handle, _SYSTEM_REQUIRED)

    def close(self) -> None:
        if self._handle is None:
            return
        self.release()
        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle(self._handle)
        self._handle = None


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


def battery_low() -> bool:
    """Sin enchufar y con menos de ``LOW_BATTERY`` %. Si no se sabe, no."""
    try:
        status = _PowerStatus()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return False
        return status.ACLineStatus == 0 and status.BatteryLifePercent < LOW_BATTERY
    except (OSError, AttributeError):
        return False


class Awake:
    """Decide cuándo pedirlo y cuándo soltarlo."""

    def __init__(self, allowed: Callable[[], bool], sessions_busy: Callable[[], bool],
                 power=None, low_battery: Callable[[], bool] = battery_low,
                 clock: Callable[[], float] = time.monotonic,
                 on_change: Callable[[bool, str], None] | None = None) -> None:
        self._allowed, self._sessions_busy = allowed, sessions_busy
        self._power = power if power is not None else PowerRequest()
        self._low_battery, self._clock, self._on_change = low_battery, clock, on_change
        self._lock = threading.Lock()
        self._running = 0
        self._last: float | None = None     # el último comando de Muse
        self.holding = False
        self.reason = ""                    # "command", "recent" o "session"

    def begin(self) -> None:
        """Empieza un comando de Muse."""
        with self._lock:
            self._running += 1
            self._last = self._clock()
        self.refresh()

    def end(self) -> None:
        with self._lock:
            self._running = max(0, self._running - 1)
            self._last = self._clock()

    def _wanted(self) -> str:
        with self._lock:
            running, last = self._running, self._last
        if last is None or not self._allowed() or self._low_battery():
            return ""
        if running > 0:
            return "command"
        since = self._clock() - last
        if since < GRACE_S:
            return "recent"
        if since < SESSION_LIMIT_S and self._sessions_busy():
            return "session"
        return ""

    def refresh(self) -> bool:
        """Pide o suelta según toque ahora. Nunca lanza. Devuelve si el PC queda mantenido despierto."""
        try:
            reason = self._wanted()
        except Exception:
            log.exception("could not decide whether to keep the PC awake")
            reason = ""
        with self._lock:
            before = (self.holding, self.reason)
            try:
                if reason and not self.holding:
                    self.holding = bool(self._power.hold())
                    if not self.holding:
                        log.warning("Windows did not accept the request to stay awake")
                elif not reason and self.holding:
                    self._power.release()
                    self.holding = False
            except Exception:
                log.exception("could not change whether the PC stays awake")
            self.reason = reason if self.holding else ""
            after = (self.holding, self.reason)
        if after[0] != before[0]:
            log.info("keeping the PC awake while Muse works" if after[0] else "the PC may sleep again")
            if self._on_change is not None:
                try:
                    self._on_change(*after)
                except Exception:
                    log.exception("could not tell the app about staying awake")
        return after[0]

    def close(self) -> None:
        """El motor se cierra: el PC vuelve a suspenderse como siempre."""
        with self._lock:
            try:
                self._power.close()
            except Exception:
                log.exception("could not release the request to stay awake")
            self.holding, self.reason = False, ""
