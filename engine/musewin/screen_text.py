"""Lo que hay en una ventana, como texto: lo que hay detrás de ``screen.read``.

Windows deja preguntar a cada programa qué tiene en pantalla (UI Automation):
botones, casillas, enlaces y textos, con su nombre y su posición. Eso viaja
dentro del resultado del comando, así que Muse puede "ver" y comprobar lo que
hizo sin que cada vez aparezca una foto en el chat del dueño.

- La lectura la hace un script de PowerShell (``data/read_window.ps1``) con un poco
  de C# y las clases de .NET que ya trae Windows: no añade dependencias.
- Cada elemento lleva un número. ``screen.input`` puede pulsar "el elemento 12"
  en lugar de adivinar coordenadas sobre una foto reducida.
- De un campo de contraseña solo sale que está ahí: ni lo escrito ni su nombre, que
  en los programas clásicos es lo mismo que lo escrito.
- No todos los programas cuentan lo que tienen (juegos, vídeo, algunos
  antiguos): para esos sigue estando la foto.
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from musewin import screen
from musewin.desktop_input import Desktop, own

SCRIPT = Path(__file__).with_name("data") / "read_window.ps1"
READ_TIMEOUT_S = 15
EYE_START_S = 10            # lo que se espera a que el vigilante del clic arranque
EYE_ANSWER_S = 4            # y a que diga qué hay en un punto
MAX_READ = 1500             # elementos que se numeran en una lectura
MAX_SHOWN = 250             # los que se le escriben a Muse de una vez
FEW = 8                     # menos que esto: puede que el programa aún esté despertando
_MARKS = {"f": "focused", "d": "disabled", "c": "checked", "s": "selected", "x": "expanded", "p": "password"}


class ReadError(Exception):
    """No se pudo leer; el mensaje se le cuenta a Muse."""


class Minimized(ReadError):
    """La ventana está minimizada. Muse puede restaurarla él mismo: no hace falta pedírselo al dueño."""


@dataclass(frozen=True)
class Element:
    number: int
    kind: str
    name: str
    value: str
    marks: str
    left: int               # en píxeles reales de la pantalla
    top: int
    width: int
    height: int
    identity: str = ""      # el número que le da Windows: lo sigue aunque se mueva; vacío si no lo dio

    @property
    def label(self) -> str:
        """Cómo se le nombra al dueño: «Guardar», o el tipo si no tiene nombre."""
        return self.name or self.kind


@dataclass(frozen=True)
class Reading:
    handle: int
    title: str
    area: dict              # la ventana: x, y, width, height en píxeles reales
    elements: tuple[Element, ...]
    cut: bool               # había más de lo que se leyó


def parse(output: str) -> tuple[list[Element], bool]:
    """Las líneas del script, en elementos numerados desde 1."""
    elements: list[Element] = []
    cut = False
    for line in output.splitlines():
        fields = line.split("\t")
        if fields[0] == "#":
            cut = len(fields) > 1 and fields[1] == "cut"
            continue
        if len(fields) not in (8, 9):
            continue
        try:
            left, top, width, height = (int(part) for part in fields[1:5])
        except ValueError:
            continue
        name, value = (("", "") if "p" in fields[5] else (fields[6], fields[7]))      # dos veces, por si acaso
        elements.append(Element(len(elements) + 1, fields[0], name, value, fields[5],
                                left, top, width, height, fields[8] if len(fields) == 9 else ""))
    return elements, cut


def render(reading: Reading, find: str | None = None, limit: int = MAX_SHOWN) -> str:
    """La lectura como se le escribe a Muse: una línea por elemento, con su número."""
    wanted = find.lower() if find else ""
    chosen = [element for element in reading.elements
              if not wanted or wanted in element.name.lower() or wanted in element.value.lower()]
    lines = [f'Window "{reading.title}", {reading.area["width"]}x{reading.area["height"]}. '
             f'{len(reading.elements)} elements; a number is an `element` for screen.input, '
             "(x,y) is its centre from the window's top-left corner."]
    for element in chosen[:limit]:
        x = element.left + element.width // 2 - reading.area["x"]
        y = element.top + element.height // 2 - reading.area["y"]
        line = f"{element.number} {element.kind}"
        if element.name:
            line += f' "{element.name}"'
        if element.value and element.value != element.name:
            line += f' = "{element.value}"'
        marks = [_MARKS[mark] for mark in element.marks if mark in _MARKS]
        if marks:
            line += f" [{', '.join(marks)}]"
        lines.append(f"{line} ({x},{y})")
    if not reading.elements:
        lines.append("Nothing readable: this program does not describe its window. Use screen.capture.")
    elif wanted and not chosen:
        lines.append(f"No element has {find!r} in its name or text.")
    hidden = len(chosen) - limit
    if hidden > 0:
        lines.append(f"{hidden} more not listed: pass `find` with part of a name to search them.")
    if reading.cut:
        lines.append("The window has more than was read; `find` only searches what was read.")
    return "\n".join(lines)


def _command(*arguments: str) -> list[str]:
    system = os.environ.get("SystemRoot", r"C:\Windows")
    shell = Path(system) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(SCRIPT), *arguments]


def _environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.upper().startswith("MUSEGADGET_")}


class Eye:
    """Dice qué hay en un punto de la pantalla justo antes de pulsar ahí.

    Vive lo que dura un ``screen.input``: arranca mientras la ventana viene al frente
    y después contesta en milisegundos. Solo mira; a Muse no le llega lo que ve.
    """

    def __init__(self) -> None:
        self._ready = False
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._process: subprocess.Popen | None = None
        try:
            self._process = subprocess.Popen(
                _command("-Follow"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=_environment(), creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            return
        threading.Thread(target=self._listen, args=(self._process.stdout,), daemon=True).start()

    def _listen(self, output) -> None:
        try:
            for line in output:
                self._lines.put(line.decode("utf-8", "replace").rstrip("\r\n"))
        except (OSError, ValueError):
            pass            # se cerró mientras se leía
        self._lines.put(None)

    def _answer(self, limit: float) -> tuple[str, str] | None:
        """Lo que contesta hasta su línea de cierre, y cómo acabó. None si no llega a tiempo."""
        until, lines = time.monotonic() + limit, []
        while True:
            try:
                line = self._lines.get(timeout=max(0.0, until - time.monotonic()))
            except queue.Empty:
                line = None
            if line is None:
                self.close()        # una respuesta que llegara tarde se tomaría por la de otro punto
                return None
            if line.startswith("#\t"):
                return "\n".join(lines), line[2:]
            lines.append(line)

    def under(self, x: int, y: int) -> list[Element] | None:
        """Lo que hay en ese píxel, de dentro afuera. None si no se pudo mirar."""
        if self._process is None:
            return None
        if not self._ready:
            if self._answer(EYE_START_S) is None:
                return None
            self._ready = True
        try:
            self._process.stdin.write(f"{x},{y}\n".encode("ascii"))
            self._process.stdin.flush()
        except (OSError, ValueError):
            self.close()
            return None
        answer = self._answer(EYE_ANSWER_S)
        return parse(answer[0])[0] if answer is not None and answer[1] == "seen" else None

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait(5)
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:
                pass


def _run_script(handles: list[int]) -> str:
    try:
        done = subprocess.run(
            _command("-Handles", ",".join(str(handle) for handle in handles), "-MaxElements", str(MAX_READ)),
            capture_output=True, timeout=READ_TIMEOUT_S, env=_environment(), stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise ReadError("reading the window took too long; use screen.capture for this one") from None
    except OSError as exc:
        raise ReadError(f"could not start the window reader ({type(exc).__name__})") from None
    if done.returncode != 0:
        problem = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ReadError("the window reader failed" + (f": {problem[0][:200]}" if problem else ""))
    return done.stdout.decode("utf-8", "replace")


def _in_front(desktop: Desktop) -> int:
    """La ventana que el dueño tiene delante, sin contar las de Muse.

    Quien habla con Muse desde esta app tiene delante la app (o su ventana de
    permiso, que se está cerrando): "la de delante" es la que hay justo detrás.
    """
    front = desktop.foreground()
    if front.handle and not own(front):
        return front.handle
    for handle in desktop.open_windows():
        if not desktop.minimized(handle) and not own(desktop.info(handle)):
            return handle
    return 0


def read(window: str | None = None, desktop: Desktop | None = None, run=_run_script) -> Reading:
    """Lee la ventana cuyo título contiene ``window``, o la que el dueño tiene delante."""
    desktop = desktop or Desktop()
    with screen._RealPixels():
        if window:
            handle = desktop.find(window)
            if not handle:
                raise ReadError(f"no open window has {window!r} in its title")
            if own(desktop.info(handle)):
                raise ReadError("that is the Muse app's own window, where the owner decides what you may do; "
                                "you cannot read it or act on it. `device.help` says what the app has")
        else:
            handle = _in_front(desktop)
            if not handle:
                raise ReadError("no window is in front right now; name one with `window`")
        if desktop.minimized(handle):
            raise Minimized(f"that window is minimized. {screen.Minimized.HOW}")
        title = desktop.info(handle).title
        left, top, right, bottom = desktop.rect(handle)
        handles = [handle, *desktop.family(handle)]      # sus menús y desplegables son ventanas aparte
    elements, cut = parse(run(handles))
    if len(elements) < FEW:
        # Los programas hechos con un navegador no cuentan nada hasta que alguien pregunta: se pregunta otra vez.
        time.sleep(0.6)
        again, again_cut = parse(run(handles))
        if len(again) > len(elements):
            elements, cut = again, again_cut
    return Reading(handle, title, {"x": left, "y": top, "width": right - left, "height": bottom - top},
                   tuple(elements), cut)

