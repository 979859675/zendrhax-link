"""Los comandos que Muse puede invocar, ejecutados en Windows.

Hereda del ``Executor`` del SDK y cambia solo lo que depende de Linux:

- ``system.run`` usa PowerShell en lugar de bash.
- Los procesos se leen con hilos y se matan con ``taskkill`` (el SDK usa
  ``select`` sobre tuberías y grupos de procesos de Unix).
- Los archivos se leen y escriben en este mismo proceso con ``fileops`` del
  SDK: aquí el motor ya corre como el usuario, no hay otra cuenta a la que bajar.
- ``device.health`` consulta Windows en lugar de ``/proc``.
"""

from __future__ import annotations

import ctypes
import getpass
import logging
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from musegadget import __version__, fileops
from musegadget import executor as base
from musegadget.executor import Account, error, ok
from musegadget.link_client import (
    DEFAULT_MODEL_ID, DEFAULT_MODEL_NAME, DeviceDescription, MAX_CONTROL_MESSAGE_BYTES,
    REGISTER_ID_BYTES, encode_message,
)

log = logging.getLogger(__name__)

# El límite de la línea de comandos de Windows es 32767 caracteres.
MAX_COMMAND_CHARS = 30000
# Salida en UTF-8 y sin barras de progreso, que en la salida redirigida son ruido.
_PRELUDE = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "$OutputEncoding = [Console]::OutputEncoding; "
    "$ProgressPreference = 'SilentlyContinue'\n"
)
_SHELL_FLAGS = ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
_PATH_HINT = r"Absolute Windows path, such as C:\Users\name\file.txt."

COMMAND_SPECS = {
    **base.COMMAND_SPECS,
    "system.run": {
        **base.COMMAND_SPECS["system.run"],
        "description": (
            "Run a PowerShell command on this Windows PC and return its stdout, "
            "stderr and exit code. The owner approves it on the PC first. Output "
            "over 96 KiB per stream is truncated."
        ),
        "required": {
            "command": {"type": "string", "description": "PowerShell command line to run."},
        },
    },
    "file.read": {
        **base.COMMAND_SPECS["file.read"],
        "required": {"path": {"type": "string", "description": _PATH_HINT}},
    },
    "file.write": {
        **base.COMMAND_SPECS["file.write"],
        "required": {
            **base.COMMAND_SPECS["file.write"]["required"],
            "path": {"type": "string", "description": _PATH_HINT},
        },
    },
    "device.health": {
        **base.COMMAND_SPECS["device.health"],
        "description": "PC status: Windows version, uptime, memory, disk, software version.",
    },
}


def current_account() -> Account:
    return Account(getpass.getuser(), 0, 0, str(Path.home()))


def find_shell() -> str:
    """PowerShell 7 si está instalado; si no, el Windows PowerShell 5.1 del sistema."""
    return shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"


class WindowsExecutor(base.Executor):
    def __init__(self, account: Account | None = None, drop_ins=(), shell: str | None = None) -> None:
        super().__init__(account or current_account(), drop_ins)
        self.shell = shell or find_shell()

    def specs(self, *, node_id: str = "", display_name: str = "", version: str = __version__,
              model_id: str = DEFAULT_MODEL_ID, model_name: str = DEFAULT_MODEL_NAME,
              guide: str | None = None) -> dict:
        """Como ``Executor.specs``, con las descripciones de Windows."""
        specs = dict(COMMAND_SPECS)
        device = DeviceDescription(node_id, display_name, version, specs, model_id, model_name, guide)

        def fits() -> bool:
            encoded = encode_message(device.register_message("0" * REGISTER_ID_BYTES))
            return len(encoded) <= MAX_CONTROL_MESSAGE_BYTES

        if not fits():
            raise ValueError("device metadata and built-in commands exceed the registration budget")
        admitted = {}
        for name, command in sorted(self._drop_ins.items()):
            specs[name] = command.spec
            if fits():
                admitted[name] = command
            else:
                del specs[name]
                log.warning("skipping command %s: link.register would exceed %d bytes",
                            name, MAX_CONTROL_MESSAGE_BYTES)
        self.drop_ins = admitted
        return specs

    def run(self, command: str, params: dict, timeout_ms: int | None = None) -> dict:
        if command == "device.health":
            try:
                return ok(device_health())
            except Exception as exc:
                log.exception("device.health failed")
                return error(f"{type(exc).__name__}: {exc}")
        return super().run(command, params, timeout_ms)

    def _child_options(self) -> dict:
        # El proceso hijo hereda el entorno del usuario, sin las credenciales del motor.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("MUSEGADGET_")}
        env["NO_COLOR"] = "1"
        return {
            "env": env,
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW,
        }

    def system_run(self, params: dict, timeout_ms: int | None) -> dict:
        command = params.get("command")
        if not isinstance(command, str) or not command.strip():
            return error("command is required")
        if len(command) > MAX_COMMAND_CHARS:
            return error(f"command is over {MAX_COMMAND_CHARS} characters; write a script file and run it")
        requested = params.get("timeout_ms") or timeout_ms
        timeout_s = min(int(requested) / 1000 if requested else base.DEFAULT_TIMEOUT_S, base.MAX_TIMEOUT_S)
        cwd = params.get("cwd") or self.account.home
        log.info("system.run as %s (timeout %ss)", self.account.name, timeout_s)
        started = time.monotonic()
        try:
            stdout, stderr, exit_code, timed_out = self._run_child(
                [self.shell, *_SHELL_FLAGS, _PRELUDE + command], cwd, timeout_s)
        except OSError as exc:
            return error(f"could not start command: {exc}")
        out, out_cut = base._clip(stdout)
        err, err_cut = base._clip(stderr)
        return ok({
            "stdout": out,
            "stderr": err,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "truncated": out_cut or err_cut,
            "duration_ms": int((time.monotonic() - started) * 1000),
        })

    def _run_child(self, argv: list, cwd: str, timeout_s: float,
                   stdin: bytes | None = None) -> tuple[bytes, bytes, int, bool]:
        """Ejecuta ``argv``. Devuelve stdout, stderr, código de salida y si agotó el tiempo.

        Al agotar el tiempo se mata el árbol de procesos entero. Un nieto que
        siga vivo con las tuberías heredadas no retiene el resultado: los
        hilos lectores se dejan atrás tras ``DRAIN_S``.
        """
        proc = subprocess.Popen(
            argv, cwd=cwd,
            stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
            **self._child_options(),
        )
        out, err = bytearray(), bytearray()
        threads = [
            threading.Thread(target=_pump, args=(proc.stdout, out), daemon=True),
            threading.Thread(target=_pump, args=(proc.stderr, err), daemon=True),
        ]
        if stdin is not None:
            threads.append(threading.Thread(target=_feed, args=(proc.stdin, stdin), daemon=True))
        for thread in threads:
            thread.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
        except BaseException:
            _kill_tree(proc)
            raise
        drain_until = time.monotonic() + base.DRAIN_S
        pipes = [proc.stdout, proc.stderr] + ([proc.stdin] if stdin is not None else [])
        for thread, pipe in zip(threads, pipes):
            thread.join(max(0.0, drain_until - time.monotonic()))
            if not thread.is_alive():   # cerrar una tubería con una lectura en curso se bloquea
                pipe.close()
        exit_code = proc.returncode if proc.returncode is not None else -1
        return bytes(out), bytes(err), exit_code, timed_out

    def file_op(self, op: str, params: dict) -> dict:
        try:
            return ok(fileops.OPERATIONS[op]({**params, "op": op}))
        except (fileops.FileOpError, OSError, ValueError, KeyError) as exc:
            return error(str(exc) or type(exc).__name__)


def _pump(pipe, buffer: bytearray) -> None:
    try:
        while chunk := pipe.read(65536):
            base._keep_output(buffer, chunk)
    except (OSError, ValueError):
        pass


def _feed(pipe, data: bytes) -> None:
    try:
        pipe.write(data)
        pipe.close()
    except (OSError, ValueError):
        pass


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=base.KILL_GRACE_S)
    except subprocess.TimeoutExpired:
        log.warning("process %d did not exit after being killed", proc.pid)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def device_health() -> dict:
    health: dict = {
        "version": __version__,
        "hostname": socket.gethostname(),
        "os": platform.platform(),
    }
    kernel32 = ctypes.windll.kernel32
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    health["uptime_s"] = int(kernel32.GetTickCount64() // 1000)
    memory = _MemoryStatus()
    memory.dwLength = ctypes.sizeof(_MemoryStatus)
    if kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        health["memory_mb"] = {
            "total": memory.ullTotalPhys // (1024 * 1024),
            "available": memory.ullAvailPhys // (1024 * 1024),
        }
    drive = os.environ.get("SystemDrive", "C:") + "\\"
    try:
        disk = shutil.disk_usage(drive)
        health["disk_gb"] = {"total": round(disk.total / 1e9, 1), "free": round(disk.free / 1e9, 1)}
    except OSError:
        pass
    return health
