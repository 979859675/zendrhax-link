"""Sesiones de PowerShell que siguen abiertas entre un comando de Muse y el siguiente.

``system.run`` es de un solo tiro: arranca PowerShell, ejecuta y termina. Esto
da a Muse una terminal que conserva su estado (carpeta, variables, programas
en marcha) y trabajos que siguen cuando el comando que los lanzó ya acabó.

No añade nada al protocolo: Muse lo usa con ``muse-session ...`` dentro de un
``system.run`` normal, así que cada uso pasa por los permisos, la ventana de
aprobación y el registro de actividad de siempre.

Piezas:

- La orden (``main``): lo que ejecuta ``muse-session``. Dura un instante.
- El anfitrión (``host``): un proceso suelto por sesión. Mantiene vivo un
  PowerShell con la entrada y la salida en tuberías, guarda la salida en
  ``output.log`` y lee de ``input.jsonl`` lo que la orden le pide.
- El motor cierra todas las sesiones al arrancar y al salir (``stop_all``), y
  cada anfitrión se cierra solo si el motor desaparece: con la app cerrada no
  queda nada de Muse en marcha.

Un comando no se escribe en la entrada del PowerShell: va a un archivo y por
la entrada solo viaja la orden de ejecutarlo. Así la entrada queda libre para
contestar a lo que el comando pregunte, y el aviso de "terminado" lo imprime
PowerShell al acabar, no una línea en cola que el comando podría tragarse.

Este archivo solo usa la biblioteca estándar: se ejecuta suelto, con
``python -I``, sin importar el resto del motor.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

MAX_SESSIONS = 8
MAX_CLOSED_KEPT = 20
PRINT_LIMIT = 64 * 1024             # system.run corta la salida a los 96 KiB
LOG_LIMIT = 64 * 1024 * 1024
DEFAULT_WAIT_S = 15
MAX_WAIT_S = 580                    # system.run dura 600 s como mucho
QUIET_S = 1.5
START_TIMEOUT_S = 15
POLL_S = 0.1

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}\Z")
_MARKER = re.compile(rb"##muse-done:(\d+):(True|False):(-?\d*)##\r?\n?")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)

# Lo primero que recibe el PowerShell de una sesión, en una sola línea: salida en
# UTF-8 y la función que ejecuta un comando guardado y avisa al terminar.
_BOOT = (
    "try { [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}; "
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "$OutputEncoding = [Console]::OutputEncoding; $ProgressPreference = 'SilentlyContinue'; "
    "function __muse { $__muse_n = $args[0]; $__muse_e = $Error[0]; $global:LASTEXITCODE = 0; "
    "try { . ([scriptblock]::Create([IO.File]::ReadAllText("
    "(Join-Path $env:MUSEWIN_SESSION_DIR \"cmd-$__muse_n.ps1\")))) | Out-Default } "
    "catch { [Console]::Error.WriteLine(($_ | Out-String).TrimEnd()) }; "
    # Fue bien si no dejó ningún error nuevo, ni de los que no detienen el comando.
    "$__muse_ok = [object]::ReferenceEquals($Error[0], $__muse_e); "
    "[Console]::Out.WriteLine(\"##muse-done:${__muse_n}:${__muse_ok}:${LASTEXITCODE}##\") }\n"
)
_SHELL_ARGS = "-NoLogo -NoProfile -Command -"
_EXIT_AFTER = "; exit $(if ($LASTEXITCODE) { $LASTEXITCODE } elseif ($__muse_ok) { 0 } else { 1 })"

USAGE = """\
muse-session: PowerShell sessions that stay open between commands.

  muse-session start [name] [-Cwd <folder>]
      Open a session. It keeps its folder, variables and running programs.
  muse-session send <name> '<text>' [-Wait <seconds>]
      If the session is ready, run <text> in it. If something is still running
      there, <text> is typed as its input (an answer to a question it asked).
      Prints the new output. -Raw always types it as input.
  muse-session run '<command>' [-Name <name>] [-Cwd <folder>] [-Wait <seconds>]
      Run one command in the background; its session closes when it ends.
  muse-session read <name> [-Wait <seconds>] [-All] [-Tail <lines>]
      Print the output since the last read. -Wait waits for the running
      command to finish, up to that many seconds.
  muse-session list
  muse-session stop <name> | -All
      Stop a session and everything it started, and forget it.

-Wait is 15 seconds by default and 580 at most; the system.run that carries it
needs a timeout at least that long. The last line always says whether the
session is ready, still running or closed.
"""


class Problem(Exception):
    """Un error que se le cuenta a Muse tal cual."""


# --- Archivos de una sesión ---------------------------------------------------

def _read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write_json(path: Path, value: dict) -> None:
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(value), encoding="utf-8")
    for _ in range(50):
        try:
            os.replace(temp, path)
            return
        except PermissionError:      # otro proceso lo está leyendo
            time.sleep(0.02)
    os.replace(temp, path)


def _update_meta(directory: Path, **changes) -> dict:
    meta = _read_json(directory / "meta.json") or {}
    meta.update(changes)
    _write_json(directory / "meta.json", meta)
    return meta


def _log_size(directory: Path) -> int:
    try:
        return (directory / "output.log").stat().st_size
    except OSError:
        return 0


@contextlib.contextmanager
def _locked(directory: Path):
    """Un envío cada vez por sesión: Muse puede lanzar varios comandos a la par."""
    lock = directory / "lock"
    deadline = time.monotonic() + 10
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.monotonic() > deadline:     # quien lo tenía murió a medias
                break
            time.sleep(0.05)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            lock.unlink()


# --- Procesos -------------------------------------------------------------------

def _open_process(pid: int):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    return kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)   # SYNCHRONIZE | QUERY_LIMITED


def _handle_alive(handle) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    return kernel32.WaitForSingleObject(handle, 0) == 0x102          # WAIT_TIMEOUT


def _pid_alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    handle = _open_process(pid)
    if not handle:
        return False
    try:
        return _handle_alive(handle)
    finally:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(handle)


def _kill_tree(pid: object) -> None:
    if not isinstance(pid, int) or pid <= 0:
        return
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       timeout=10, creationflags=_NO_WINDOW)


# --- El anfitrión: un proceso por sesión ---------------------------------------------

def host(directory: Path) -> int:
    meta = _read_json(directory / "meta.json") or {}
    env = dict(os.environ)
    env["MUSEWIN_SESSION_DIR"] = str(directory)
    shell = meta.get("shell") or env.get("MUSEWIN_SHELL") or "powershell.exe"
    # La consola oculta de la sesión nace con la página de códigos antigua, y
    # PowerShell fija con ella cómo lee su entrada: se cambia a UTF-8 antes de
    # que arranque, o una respuesta con acentos llegaría rota.
    launch = f'"{env.get("COMSPEC") or "cmd.exe"}" /d /s /c "chcp 65001 >nul & "{shell}" {_SHELL_ARGS}"'
    try:
        child = subprocess.Popen(
            launch, cwd=meta.get("cwd") or None, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
            creationflags=_NO_WINDOW | _NEW_GROUP)
    except OSError as exc:
        _update_meta(directory, state="closed", exit_code=-1, problem=str(exc), ended=time.time())
        return 1

    # Lo que va a la entrada del PowerShell sale de un hilo aparte: si nadie la
    # lee, la tubería se llena y escribir se queda esperando.
    outbox: queue.Queue = queue.Queue()

    def feed() -> None:
        while (data := outbox.get()) is not None:
            try:
                child.stdin.write(data)
            except (OSError, ValueError):
                return

    def pump() -> None:
        written = 0
        with open(directory / "output.log", "ab", buffering=0) as log:
            try:
                while chunk := child.stdout.read(65536):
                    if written > LOG_LIMIT:
                        continue        # se sigue leyendo para no frenar al programa
                    log.write(chunk)
                    written += len(chunk)
                    if written > LOG_LIMIT:
                        log.write(b"\n[muse-session: output limit reached; the rest is not kept]\n")
            except (OSError, ValueError):
                pass

    threads = [threading.Thread(target=feed, daemon=True), threading.Thread(target=pump, daemon=True)]
    for thread in threads:
        thread.start()
    outbox.put(_BOOT.encode("utf-8"))
    _update_meta(directory, state="running", pid=os.getpid(), child_pid=child.pid)

    engine_pid = env.get("MUSEWIN_ENGINE_PID", "")
    engine = _open_process(int(engine_pid)) if engine_pid.isdigit() else None
    position, stopped = 0, False
    while child.poll() is None:
        position, messages = _new_inputs(directory, position)
        for message in messages:
            if message.get("stop"):
                stopped = True
            elif isinstance(message.get("run"), int):
                line = f". __muse {message['run']}" + (_EXIT_AFTER if message.get("exit") else "")
                outbox.put((line + "\n").encode("utf-8"))
            elif isinstance(message.get("raw"), str):
                outbox.put((message["raw"] + "\n").encode("utf-8"))
        if engine and not _handle_alive(engine):
            stopped = True              # la app se cerró: no queda nada de Muse en marcha
        if stopped:
            _kill_tree(child.pid)
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(timeout=5)
            break
        time.sleep(POLL_S)
    outbox.put(None)
    threads[1].join(3)                  # un nieto con la tubería heredada no retiene el cierre
    code = child.returncode if child.returncode is not None else -1
    _update_meta(directory, state="closed", exit_code=code, stopped=stopped, ended=time.time())
    return 0


def _new_inputs(directory: Path, position: int) -> tuple[int, list[dict]]:
    """Las líneas completas de ``input.jsonl`` desde ``position``."""
    try:
        with open(directory / "input.jsonl", "rb") as file:
            file.seek(position)
            data = file.read()
    except OSError:
        return position, []
    end = data.rfind(b"\n") + 1
    messages = []
    for line in data[:end].splitlines():
        with contextlib.suppress(ValueError):
            message = json.loads(line)
            if isinstance(message, dict):
                messages.append(message)
    return position + end, messages


def _ask_host(directory: Path, message: dict) -> None:
    with open(directory / "input.jsonl", "ab") as file:
        file.write(json.dumps(message).encode("utf-8") + b"\n")


# --- Estado de una sesión -------------------------------------------------------

class State:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.meta = _read_json(directory / "meta.json") or {}
        self.name = directory.name
        self.pending = _read_json(directory / "pending.json")
        self.result: tuple[bool, str] | None = None     # del último comando: fue bien, código
        state = self.meta.get("state")
        if state == "running" and not _pid_alive(self.meta.get("pid")):
            # El anfitrión murió sin despedirse.
            self.meta = _update_meta(directory, state="closed", exit_code=None, ended=time.time())
            state = "closed"
        if state != "running":
            self.kind = "closed" if state == "closed" else "starting"
            return
        if self.pending is not None:
            self.result = _find_marker(directory, self.pending)
        # Un trabajo (run) no vuelve a estar listo: tras su comando, se cierra.
        waiting = self.pending is not None and (self.result is None or self.pending.get("exit"))
        self.kind = "busy" if waiting else "ready"

    @property
    def open(self) -> bool:
        return self.kind != "closed"

    def line(self) -> str:
        if self.kind == "closed":
            code = self.meta.get("exit_code")
            how = "stopped" if self.meta.get("stopped") else (
                "closed" if code is None else f"closed, exit code {code}")
            problem = self.meta.get("problem")
            return f"[muse-session {self.name}: {how}{f' ({problem})' if problem else ''}]"
        if self.kind == "busy":
            return (f"[muse-session {self.name}: still running. "
                    f"More output: muse-session read {self.name} -Wait 60]")
        if self.result is None:
            return f"[muse-session {self.name}: ready]"
        fine, code = self.result
        outcome = "ok" if fine and code in ("", "0") else "failed"
        return f"[muse-session {self.name}: ready. Last command {outcome}, exit code {code or 0}]"


def _find_marker(directory: Path, pending: dict) -> tuple[bool, str] | None:
    try:
        with open(directory / "output.log", "rb") as log:
            log.seek(int(pending.get("offset", 0)))
            data = log.read()
    except (OSError, ValueError):
        return None
    for match in _MARKER.finditer(data):
        if int(match.group(1)) == pending.get("n"):
            return match.group(2) == b"True", match.group(3).decode()
    return None


def _take(directory: Path, *, everything: bool = False, tail: int | None = None) -> tuple[str, int]:
    """La salida nueva (o toda, o el final) y cuántos bytes quedan por leer."""
    size = _log_size(directory)
    cursor_file = directory / "cursor"
    try:
        cursor = min(int(cursor_file.read_text()), size)
    except (OSError, ValueError):
        cursor = 0
    start = max(0, size - PRINT_LIMIT) if tail is not None else (0 if everything else cursor)
    try:
        with open(directory / "output.log", "rb") as log:
            log.seek(start)
            data = log.read(PRINT_LIMIT + 1)
    except OSError:
        data = b""
    if len(data) > PRINT_LIMIT:
        cut = data.rfind(b"\n", 0, PRINT_LIMIT) + 1 or PRINT_LIMIT
        while 0 < cut < len(data) and data[cut] & 0xC0 == 0x80:     # no partir un carácter
            cut -= 1
        data = data[:cut]
    end = start + len(data)
    if tail is None and not everything:
        cursor_file.write_text(str(end))
    text = _MARKER.sub(b"", data).decode("utf-8", errors="replace")
    if tail is not None:
        text = "".join(text.splitlines(keepends=True)[-tail:]) if tail > 0 else ""
        return text, 0
    return text, size - end


def _wait(directory: Path, seconds: float, *, quiet: bool = False) -> State:
    """Espera a que la sesión deje de estar ocupada. ``quiet``: o a que calle un momento."""
    deadline = time.monotonic() + seconds
    size, changed = _log_size(directory), time.monotonic()
    while True:
        state = State(directory)
        if state.kind in ("closed", "ready") and not (quiet and state.kind == "ready"):
            return state
        now = time.monotonic()
        current = _log_size(directory)
        if current != size:
            size, changed = current, now
        if quiet and now - changed >= QUIET_S:
            return state
        if now >= deadline:
            return state
        time.sleep(POLL_S)


# --- La orden ------------------------------------------------------------------------

def _root() -> Path:
    value = os.environ.get("MUSEWIN_SESSIONS_DIR")
    if not value:
        raise Problem("muse-session only works inside a command that Muse runs on this PC")
    root = Path(value)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sessions(root: Path) -> list[State]:
    found = [State(entry) for entry in root.iterdir() if (entry / "meta.json").is_file()]
    return sorted(found, key=lambda state: state.meta.get("created", 0))


def _existing(root: Path, name: str) -> State:
    if not _NAME.match(name) or not (root / name / "meta.json").is_file():
        names = ", ".join(state.name for state in _sessions(root)) or "none"
        raise Problem(f"there is no session called {name!r} (sessions: {names})")
    return State(root / name)


def _forget(directory: Path) -> None:
    for _ in range(20):
        shutil.rmtree(directory, ignore_errors=True)
        if not directory.exists():
            return
        time.sleep(0.1)


def _stop(state: State) -> None:
    if state.open:
        _ask_host(state.directory, {"stop": True})
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and State(state.directory).open:
            time.sleep(POLL_S)
        if State(state.directory).open:
            _kill_tree(state.meta.get("child_pid"))
            _kill_tree(state.meta.get("pid"))
    _forget(state.directory)


def _open(root: Path, name: str | None, cwd: str | None, prefix: str) -> Path:
    sessions = _sessions(root)
    if name is None:
        taken = {state.name for state in sessions}
        name = next(f"{prefix}-{n}" for n in range(1, 10_000) if f"{prefix}-{n}" not in taken)
    if not _NAME.match(name):
        raise Problem("a session name is letters, digits, - and _, 32 characters at most")
    for state in sessions:
        if state.name.lower() == name.lower():
            if state.open:
                raise Problem(f"session {state.name} is already open")
            _forget(state.directory)
    running = [state for state in sessions if state.open]
    if len(running) >= MAX_SESSIONS:
        raise Problem(f"{MAX_SESSIONS} sessions are open already; stop one first (muse-session list)")
    closed = [state for state in sessions if not state.open and state.directory.exists()]
    for state in closed[:max(0, len(closed) - MAX_CLOSED_KEPT)]:
        _forget(state.directory)
    folder = os.path.abspath(cwd) if cwd else os.getcwd()
    if not os.path.isdir(folder):
        raise Problem(f"the folder {folder} does not exist")
    directory = root / name
    directory.mkdir()
    _write_json(directory / "meta.json", {
        "state": "starting", "cwd": folder, "created": time.time(),
        "shell": os.environ.get("MUSEWIN_SHELL") or "",
    })
    subprocess.Popen(
        [sys.executable, "-I", os.path.abspath(__file__), "host", str(directory)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(directory), creationflags=_DETACHED | _NEW_GROUP)
    deadline = time.monotonic() + START_TIMEOUT_S
    while time.monotonic() < deadline:
        meta = _read_json(directory / "meta.json") or {}
        if meta.get("state") == "running":
            return directory
        if meta.get("state") == "closed":
            problem = meta.get("problem") or "PowerShell did not start"
            _forget(directory)
            raise Problem(f"could not open the session: {problem}")
        time.sleep(POLL_S)
    _forget(directory)
    raise Problem("could not open the session: it did not start in time")


def _submit(directory: Path, text: str, *, raw: bool = False, then_exit: bool = False) -> bool:
    """Manda ``text`` a la sesión. Devuelve True si fue como comando, False si como entrada."""
    with _locked(directory):
        state = State(directory)
        if not state.open:
            raise Problem(f"session {state.name} is closed")
        if raw or state.kind == "busy":
            _ask_host(directory, {"raw": text})
            return False
        number = (state.pending or {}).get("n", -1) + 1
        (directory / f"cmd-{number}.ps1").write_text(text, encoding="utf-8")
        with contextlib.suppress(OSError):
            (directory / f"cmd-{number - 2}.ps1").unlink()
        _write_json(directory / "pending.json", {
            "n": number, "offset": _log_size(directory), "text": text[:200], "at": time.time(),
            "exit": then_exit})
        _ask_host(directory, {"run": number, "exit": then_exit})
        return True


def _report(directory: Path, state: State, out, **take) -> None:
    text, left = _take(directory, **take)
    if text:
        out.write(text if text.endswith("\n") else text + "\n")
    if left:
        out.write(f"[{left} more bytes of output waiting: muse-session read {state.name}]\n")
    out.write(state.line() + "\n")


def _parse(args: list[str]) -> tuple[list[str], dict]:
    """Separa las opciones (-Wait 30, -Cwd x, -Name x, -Tail n, -Raw, -All) del resto."""
    valued = {"wait", "cwd", "name", "tail"}
    flags = {"raw", "all"}
    words, options = [], {}
    index = 0
    while index < len(args):
        key = args[index].lstrip("-").lower() if args[index].startswith("-") else ""
        if key in flags:
            options[key] = True
        elif key in valued:
            if index + 1 >= len(args):
                raise Problem(f"{args[index]} needs a value")
            index += 1
            options[key] = args[index]
        else:
            words.append(args[index])
        index += 1
    return words, options


def _seconds(options: dict, default: float) -> float:
    if "wait" not in options:
        return default
    try:
        return max(0.0, min(float(options["wait"]), MAX_WAIT_S))
    except ValueError:
        raise Problem("-Wait takes a number of seconds") from None


def _age(since: object) -> str:
    seconds = int(time.time() - since) if isinstance(since, (int, float)) else 0
    if seconds < 90:
        return f"{seconds}s"
    return f"{seconds // 60}m" if seconds < 5400 else f"{seconds // 3600}h"


def command(args: list[str], out) -> int:
    words, options = _parse(args)
    verb = words[0].lower() if words else "help"
    rest = words[1:]
    if verb in ("help", "-h", "--help", "/?"):
        out.write(USAGE)
        return 0
    root = _root()

    if verb == "start":
        directory = _open(root, rest[0] if rest else options.get("name"), options.get("cwd"), "session")
        meta = _read_json(directory / "meta.json") or {}
        out.write(f"Session {directory.name} is open in {meta.get('cwd')}.\n")
        out.write(f"Run commands in it with: muse-session send {directory.name} '<command>'\n")
        return 0

    if verb == "run":
        if not rest:
            raise Problem("run needs a command: muse-session run '<command>'")
        directory = _open(root, options.get("name"), options.get("cwd"), "job")
        _submit(directory, " ".join(rest), then_exit=True)
        out.write(f"Started {directory.name}.\n")
        _report(directory, _wait(directory, _seconds(options, 0)), out)
        return 0

    if verb == "send":
        if len(rest) < 2:
            raise Problem("send needs a session and a text: muse-session send <name> '<text>'")
        state = _existing(root, rest[0])
        as_command = _submit(state.directory, " ".join(rest[1:]), raw=bool(options.get("raw")))
        after = _wait(state.directory, _seconds(options, DEFAULT_WAIT_S), quiet=not as_command)
        if not as_command:
            out.write("[typed as input to what is running in the session]\n")
        _report(state.directory, after, out)
        return 0

    if verb == "read":
        if not rest:
            raise Problem("read needs a session: muse-session read <name>")
        state = _existing(root, rest[0])
        if state.kind == "busy" and "wait" in options:
            state = _wait(state.directory, _seconds(options, 0))
        tail = None
        if "tail" in options:
            try:
                tail = max(0, int(options["tail"]))
            except ValueError:
                raise Problem("-Tail takes a number of lines") from None
        _report(state.directory, state, out, everything=bool(options.get("all")), tail=tail)
        return 0

    if verb == "list":
        sessions = _sessions(root)
        if not sessions:
            out.write("No sessions. Open one with: muse-session start\n")
        for state in sessions:
            last = ((state.pending or {}).get("text") or "").replace("\r", " ").replace("\n", " ")[:70]
            out.write(f"{state.name}  {state.kind}  {_age(state.meta.get('created'))}  "
                      f"{state.meta.get('cwd', '')}{'  | ' + last if last else ''}\n")
        return 0

    if verb == "stop":
        targets = _sessions(root) if options.get("all") else [_existing(root, name) for name in rest]
        if not targets and not options.get("all"):
            raise Problem("stop needs a session name, or -All")
        for state in targets:
            _stop(state)
            out.write(f"Stopped {state.name}.\n")
        return 0

    raise Problem(f"unknown action {verb!r}; see muse-session help")


def stop_all(root: Path) -> None:
    """Cierra y olvida todas las sesiones. Lo llama el motor al arrancar y al salir."""
    try:
        entries = [entry for entry in root.iterdir() if entry.is_dir()]
    except OSError:
        return
    for entry in entries:
        meta = _read_json(entry / "meta.json") or {}
        if meta.get("state") != "closed" and _pid_alive(meta.get("pid")):
            _kill_tree(meta.get("child_pid"))
            _kill_tree(meta.get("pid"))
        _forget(entry)


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    if len(argv) == 2 and argv[0] == "host":
        return host(Path(argv[1]))
    # La función de PowerShell pasa los argumentos en JSON: así las comillas llegan enteras.
    packed = os.environ.get("MUSEWIN_SESSION_ARGS")
    if packed is not None and not argv:
        try:
            argv = [str(item) for item in json.loads(packed)]
        except (ValueError, TypeError):
            argv = []
    try:
        return command(argv, sys.stdout)
    except Problem as problem:
        print(f"muse-session: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
