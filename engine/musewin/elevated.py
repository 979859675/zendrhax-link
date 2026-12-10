"""Un comando de PowerShell como administrador, con el aviso de Windows (UAC) por medio.

El motor corre como el usuario, sin privilegios. Para un comando que los
necesita lanza un ayudante con el verbo ``runas``: Windows enseña su aviso de
"¿Quieres permitir que esta aplicación haga cambios?" y solo si el dueño
acepta arranca el ayudante, ya elevado. Nada de esto se puede saltar desde
aquí, ni se intenta.

- El comando viaja en la línea de órdenes del ayudante, que queda fijada en el
  momento del aviso: no hay archivo intermedio que otro programa pueda cambiar
  entre la aceptación y la ejecución.
- El resultado vuelve por una conexión local (127.0.0.1) que abre el motor,
  con un número de un solo uso que solo conoce el ayudante.
- El ayudante pone el límite de tiempo: el motor, sin privilegios, no podría
  matar un proceso elevado.
- No hay sesiones elevadas: una terminal de administrador que siguiera abierta
  y aceptara texto de procesos sin privilegios sería una puerta trasera.

Solo usa la biblioteca estándar: el ayudante es este mismo archivo, lanzado
suelto con ``python -I``.
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from ctypes import wintypes

MAX_COMMAND_CHARS = 6000        # va entero en una línea de órdenes, con su envoltorio
MAX_OUTPUT_BYTES = 96 * 1024
ANSWER_GRACE_S = 30
_ERROR_CANCELLED = 1223
_SHELL_FLAGS = ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


class Declined(Exception):
    """El dueño dijo que no en el aviso de Windows."""


class Failed(Exception):
    """No se pudo ejecutar; el mensaje se le cuenta a Muse."""


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


def _launch(program: str, arguments: str, verb: str):
    """Lanza ``program`` oculto y devuelve su identificador de proceso de Windows."""
    with contextlib.suppress(OSError):
        ctypes.WinDLL("ole32").CoInitializeEx(None, 0x2 | 0x4)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x100 | 0x400       # NOCLOSEPROCESS | NOASYNC | FLAG_NO_UI
    info.lpVerb, info.lpFile, info.lpParameters = verb, program, arguments
    info.nShow = 0                          # SW_HIDE
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        if code == _ERROR_CANCELLED:
            raise Declined()
        raise Failed(f"Windows could not start the administrator helper (error {code})")
    if not info.hProcess:
        raise Failed("Windows did not start the administrator helper")
    return info.hProcess


def _exited(process) -> bool:
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    return kernel32.WaitForSingleObject(process, 0) == 0


def _close(process) -> None:
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle(process)


def run(command: str, cwd: str, timeout_s: float, shell: str, *, verb: str = "runas") -> dict:
    """Ejecuta ``command`` elevado y devuelve stdout, stderr y código de salida.

    ``Declined`` si el dueño rechaza el aviso de Windows; ``Failed`` si algo no
    funciona. ``verb="open"`` lo lanza sin elevar: solo para las pruebas.
    """
    if len(command) > MAX_COMMAND_CHARS:
        raise Failed(f"an administrator command can be {MAX_COMMAND_CHARS} characters at most; "
                     "write a script file and run that")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        nonce = secrets.token_hex(16)
        request = json.dumps({
            "command": command, "cwd": cwd, "timeout_s": timeout_s, "shell": shell,
            "port": server.getsockname()[1], "nonce": nonce,
        })
        packed = base64.urlsafe_b64encode(request.encode("utf-8")).decode("ascii")
        process = _launch(sys.executable, f'-I "{os.path.abspath(__file__)}" {packed}', verb)
        try:
            return _receive(server, process, nonce, timeout_s + ANSWER_GRACE_S)
        finally:
            _close(process)


def _receive(server: socket.socket, process, nonce: str, wait_s: float) -> dict:
    deadline = time.monotonic() + wait_s
    gone_at = None
    server.settimeout(0.5)
    while time.monotonic() < deadline:
        try:
            connection, _ = server.accept()
        except socket.timeout:
            if _exited(process):
                # El ayudante acabó; se le da un momento por si su respuesta viene de camino.
                gone_at = gone_at or time.monotonic()
                if time.monotonic() - gone_at > 3:
                    raise Failed("the administrator helper ended without an answer") from None
            continue
        with connection:
            connection.settimeout(10)
            data = bytearray()
            try:
                while chunk := connection.recv(65536):
                    data.extend(chunk)
                    if len(data) > 4 * MAX_OUTPUT_BYTES + 65536:
                        break
                answer = json.loads(data.decode("utf-8"))
            except (OSError, ValueError):
                continue
        # Solo vale la respuesta del ayudante que lanzó este motor.
        if isinstance(answer, dict) and secrets.compare_digest(str(answer.get("nonce", "")), nonce):
            if answer.get("error"):
                raise Failed(str(answer["error"]))
            return answer
    raise Failed("the administrator command did not answer in time")


# --- El ayudante: lo que corre elevado --------------------------------------------

def _clip(data: bytes) -> tuple[str, bool]:
    cut = len(data) > MAX_OUTPUT_BYTES
    return data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace"), cut


def _execute(request: dict) -> dict:
    # Sin las credenciales del motor ni la configuración de las sesiones.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("MUSEGADGET_", "MUSEWIN_"))}
    env["NO_COLOR"] = "1"
    cwd = request.get("cwd") or None
    if cwd and not os.path.isdir(cwd):
        cwd = None                          # otra cuenta de administrador puede no verla
    try:
        child = subprocess.Popen(
            [request["shell"], *_SHELL_FLAGS, request["command"]], cwd=cwd, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=_NO_WINDOW | _NEW_GROUP)
    except OSError as exc:
        return {"error": f"could not start command: {exc}"}
    timed_out = False
    try:
        out, err = child.communicate(timeout=float(request.get("timeout_s") or 120))
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True,
                           timeout=10, creationflags=_NO_WINDOW)
        try:
            out, err = child.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = b"", b""
    stdout, out_cut = _clip(out)
    stderr, err_cut = _clip(err)
    return {
        "stdout": stdout, "stderr": stderr, "timed_out": timed_out, "truncated": out_cut or err_cut,
        "exit_code": child.returncode if child.returncode is not None else -1,
        "elevated": bool(ctypes.windll.shell32.IsUserAnAdmin()),
    }


def main(argv: list[str]) -> int:
    try:
        request = json.loads(base64.urlsafe_b64decode(argv[0]).decode("utf-8"))
        port, nonce = int(request["port"]), str(request["nonce"])
    except (IndexError, KeyError, ValueError, TypeError):
        return 2
    try:
        answer = _execute(request)
    except Exception as exc:    # que el motor reciba siempre una respuesta
        answer = {"error": f"{type(exc).__name__}: {exc}"}
    answer["nonce"] = nonce
    with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
        connection.sendall(json.dumps(answer).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
