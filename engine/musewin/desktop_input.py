"""El ratón y el teclado del dueño, movidos por Muse: lo que hay detrás de ``screen.input``.

Muse manda una lista corta de pasos (clic, escribir, pulsar teclas...) y aquí
se hacen con ``SendInput``, como si los hiciera el dueño. Usa la API de
Windows con ``ctypes``: no añade dependencias.

- Muse señala con el número de un elemento de su última lectura
  (``screen.read``, ver ``screen_text``) o con píxeles de **lo último que
  vio**: una foto de ``screen.capture`` o esa lectura. Sin nada reciente no
  hay clics. Si lo que vio era una ventana, se trae al frente y se comprueba
  que nada la tapa en ese punto.
- Hay ventanas que Muse no puede tocar: las de esta app (ahí es donde el dueño
  le da o le quita permiso), los avisos de seguridad de Windows y los programas
  que corren como administrador (Windows tampoco lo permitiría).
- El dueño manda: si mueve el ratón o mantiene pulsada Esc, se deja de hacer
  lo que quedaba.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

from musewin import screen

MAX_STEPS = 20
MAX_TEXT_CHARS = 2000
MAX_WAIT_S = 5.0
MAX_SCROLL = 30
MAX_VIEW_AGE_S = 300        # una foto más vieja ya no dice dónde están las cosas
TAKEOVER_PX = 12            # lo que tiene que moverse el ratón para entender que lo cogió el dueño
# La propia app, por su nombre de hoy y por el anterior al cambio de nombre. La app
# dice además su número de proceso al arrancar el motor: vale aunque el ejecutable
# se llame de otra forma.
OWN_APPS = ("zendrhaxlink.exe", "musewindows.exe")
APP_PID_VAR = "MUSEWIN_APP_PID"
SECURITY_PROMPTS = ("consent.exe", "credentialuibroker.exe", "logonui.exe")

POINTER_STEPS = ("click", "double_click", "right_click", "move", "drag", "scroll")
ALL_STEPS = (*POINTER_STEPS, "type", "key", "wait")

_KEYS = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B,
    "menu": 0x5D, "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
    **{chr(code): code for code in range(ord("0"), ord("9") + 1)},
    **{chr(code).lower(): code for code in range(ord("A"), ord("Z") + 1)},
}
_MODIFIERS = (0x11, 0x12, 0x10, 0x5B)
_EXTENDED = (0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D)
_SHOWN = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win",
          "windows": "Win", "esc": "Esc", "escape": "Esc", "del": "Delete", "return": "Enter"}


class InputError(Exception):
    """No se hizo; el mensaje se le cuenta a Muse."""


class Stale(InputError):
    """Lo último que Muse vio es demasiado viejo para pulsar sobre ello. No se hizo nada."""


class Stopped(InputError):
    """El dueño cogió el ratón o el teclado: no se sigue."""


@dataclass(frozen=True)
class View:
    """Lo último que Muse vio: de dónde salen sus coordenadas."""
    area: dict
    scale: float
    width: int
    height: int
    handle: int             # la ventana fotografiada o leída, o 0 si fue la pantalla
    what: str
    taken: float
    # De una lectura: número -> (dónde está su centro desde la esquina de la ventana, cómo se llama).
    elements: dict | None = None


@dataclass(frozen=True)
class Step:
    do: str
    x: int | None = None            # en píxeles de lo último que vio Muse
    y: int | None = None
    to_x: int | None = None
    to_y: int | None = None
    element: int | None = None      # o el número de un elemento de su última lectura
    to_element: int | None = None
    text: str = ""
    keys: tuple[str, ...] = ()      # nombres de teclas, los modificadores primero
    amount: int = 0                 # muescas de la rueda; positivo, hacia abajo
    seconds: float = 0.0


@dataclass(frozen=True)
class WindowInfo:
    handle: int = 0
    pid: int = 0
    title: str = ""
    process: str = ""               # el nombre del programa, en minúsculas
    elevated: bool = False          # corre como administrador (o no se deja mirar)


def own(info: WindowInfo) -> bool:
    """La ventana es de la propia app: ahí decide el dueño, y Muse ni la toca ni la lee."""
    if info.process in OWN_APPS:
        return True
    try:
        app = int(os.environ.get(APP_PID_VAR, "") or 0)
    except ValueError:
        app = 0
    return bool(app) and info.pid == app


_view: View | None = None
_busy = threading.Lock()


def remember(shot: screen.Capture) -> None:
    """Muse acaba de recibir esta foto: sus próximas coordenadas se refieren a ella."""
    global _view
    _view = View(dict(shot.area), shot.scale, shot.width, shot.height, shot.handle, shot.what, time.monotonic())


def remember_reading(reading) -> None:
    """Muse acaba de recibir esta lectura (``screen_text.Reading``): sus números y píxeles se refieren a ella."""
    global _view
    area = reading.area
    elements = {
        element.number: (element.left + element.width // 2 - area["x"],
                         element.top + element.height // 2 - area["y"], element.label)
        for element in reading.elements
    }
    _view = View(dict(area), 1.0, area["width"], area["height"], reading.handle,
                 f"the window {reading.title!r}", time.monotonic(), elements)


def forget() -> None:
    global _view
    _view = None


def _whole(value: object, name: str, index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InputError(f"step {index}: give `element` (a number from your last screen.read) or {name} as a "
                         "whole number of pixels")
    return value


def _spot(item: dict, index: int, prefix: str = "") -> tuple[int | None, int | None, int | None]:
    """Dónde apunta un paso: el número de un elemento, o x e y."""
    number = item.get(prefix + "element")
    if number is not None:
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise InputError(f"step {index}: {prefix}element must be a number from your last screen.read")
        return None, None, number
    return _whole(item.get(prefix + "x"), prefix + "x", index), _whole(item.get(prefix + "y"), prefix + "y", index), None


def keys_of(combo: object, index: int = 1) -> tuple[str, ...]:
    """``"ctrl+shift+s"`` en nombres de teclas conocidos, los modificadores delante."""
    if not isinstance(combo, str) or not combo.strip():
        raise InputError(f"step {index}: keys must be text such as 'enter' or 'ctrl+s'")
    names = tuple(part.strip().lower() for part in combo.split("+"))
    unknown = [name for name in names if name not in _KEYS]
    if unknown or len(names) > 4:
        raise InputError(f"step {index}: unknown key {unknown[0] if unknown else combo!r}; use names such as "
                         "enter, tab, esc, backspace, delete, up, f5, a, 7, plus, and ctrl, alt, shift, win")
    if any(_KEYS[name] in _MODIFIERS for name in names[1:]) and _KEYS[names[0]] not in _MODIFIERS:
        raise InputError(f"step {index}: put ctrl, alt, shift and win first, as in 'ctrl+s'")
    return names


def shown_keys(names: tuple[str, ...]) -> str:
    """Como se le enseña al dueño: ``Ctrl+S``."""
    return "+".join(_SHOWN.get(name, name.upper() if len(name) <= 3 else name.capitalize()) for name in names)


def parse(raw: object) -> list[Step]:
    """Los pasos que pide Muse, comprobados. ``InputError`` dice qué está mal."""
    if not isinstance(raw, list) or not raw:
        raise InputError("steps is required: a list such as "
                         '[{"do": "click", "x": 420, "y": 300}, {"do": "type", "text": "hello"}]')
    if len(raw) > MAX_STEPS:
        raise InputError(f"at most {MAX_STEPS} steps per call; take a screen.capture and continue from there")
    steps = []
    for index, item in enumerate(raw, 1):
        do = item.get("do") if isinstance(item, dict) else None
        if do not in ALL_STEPS:
            raise InputError(f"step {index}: do must be one of {', '.join(ALL_STEPS)}")
        if do in POINTER_STEPS:
            x, y, element = _spot(item, index)
            if do == "drag":
                to_x, to_y, to_element = _spot(item, index, "to_")
                steps.append(Step(do, x, y, to_x, to_y, element=element, to_element=to_element))
            elif do == "scroll":
                amount = item.get("amount")
                if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < abs(amount) <= MAX_SCROLL:
                    raise InputError(f"step {index}: amount is the number of wheel notches, 1 to {MAX_SCROLL}; "
                                     "negative scrolls up")
                steps.append(Step(do, x, y, amount=amount, element=element))
            else:
                steps.append(Step(do, x, y, element=element))
        elif do == "type":
            text = item.get("text")
            if not isinstance(text, str) or not text:
                raise InputError(f"step {index}: text is required")
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            if len(text) > MAX_TEXT_CHARS:
                raise InputError(f"step {index}: text is over {MAX_TEXT_CHARS} characters; "
                                 "for long text write a file with file.write instead")
            if any(ord(char) < 32 and char not in "\n\t" for char in text):
                raise InputError(f"step {index}: text has control characters; use a key step for keys")
            steps.append(Step(do, text=text))
        elif do == "key":
            steps.append(Step(do, keys=keys_of(item.get("keys"), index)))
        else:
            seconds = item.get("seconds")
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= MAX_WAIT_S:
                raise InputError(f"step {index}: seconds must be a number up to {MAX_WAIT_S:g}")
            steps.append(Step(do, seconds=float(seconds)))
    return steps


def window_of(params: dict) -> str | None:
    window = params.get("window")
    if window is None:
        return None
    if not isinstance(window, str) or not window.strip():
        raise InputError("window must be part of a window's title")
    return window.strip()


def _to_screen(view: View, origin: tuple[int, int], x: int | None, y: int | None, index: int,
               element: int | None = None) -> tuple[int, int]:
    if element is not None:
        found = (view.elements or {}).get(element)
        if found is None:
            raise InputError(f"step {index}: there is no element {element} in your last screen.read; "
                             "read the window again and use its numbers")
        return origin[0] + found[0], origin[1] + found[1]
    if x >= view.width or y >= view.height:
        raise InputError(f"step {index}: ({x}, {y}) is outside what you last saw, which is "
                         f"{view.width}x{view.height}")
    return origin[0] + round(x / view.scale), origin[1] + round(y / view.scale)


def plan(params: dict, desktop: "Desktop | None" = None) -> list[dict]:
    """Los pasos, contados para el dueño: qué se hace y en qué ventana. Vacío si la petición no vale."""
    try:
        steps, window = parse(params.get("steps")), window_of(params)
    except InputError:
        return []
    view = _view
    lines: list[dict] = [{"do": "focus", "where": window}] if window else []
    try:
        desktop = desktop or Desktop()
    except OSError:
        desktop = None
    for step in steps:
        line: dict = {"do": step.do}
        if step.do in POINTER_STEPS:
            named = (view.elements or {}).get(step.element) if view is not None and step.element else None
            line["where"] = named[2] if named else window or _where(view, step, desktop)
            if step.do == "scroll":
                line["amount"] = step.amount
        elif step.do == "type":
            line["text"] = step.text
        elif step.do == "key":
            line["keys"] = shown_keys(step.keys)
        else:
            line["seconds"] = step.seconds
        lines.append(line)
    return lines


def _where(view: View | None, step: Step, desktop: "Desktop | None") -> str:
    """El título de la ventana en la que caerá el clic, si se puede saber."""
    if view is None or desktop is None:
        return ""
    try:
        with screen._RealPixels():
            if view.handle:
                return desktop.info(view.handle).title
            if step.element is not None:
                return ""
            point = _to_screen(view, (view.area["x"], view.area["y"]), step.x, step.y, 0)
            return desktop.at(*point).title
    except (InputError, OSError):
        return ""


def _guard(info: WindowInfo, index: int) -> None:
    """Las ventanas que Muse no puede tocar."""
    step = f"step {index}: " if index else ""
    if own(info):
        raise InputError(f"{step}that is the Muse app's own window, where the owner decides what you "
                         "may do; you cannot click or type in it")
    if info.process in SECURITY_PROMPTS:
        raise InputError(f"{step}that is a Windows security prompt; only the owner can answer it")
    if info.elevated:
        raise InputError(f"{step}{info.title or 'that window'!r} runs as administrator and Windows "
                         "does not let it be controlled; ask the owner to do this part")


def perform(steps: list[Step], window: str | None = None, desktop: "Desktop | None" = None) -> dict:
    """Hace los pasos, de uno en uno. ``InputError`` si alguno no se pudo; ``Stopped`` si el dueño lo paró."""
    if not _busy.acquire(timeout=30):
        raise InputError("another screen.input is still running; wait for it")
    try:
        with screen._RealPixels():
            return _perform(steps, window, desktop or Desktop())
    finally:
        _busy.release()


def _perform(steps: list[Step], window: str | None, desktop: "Desktop") -> dict:
    view = _view
    pointing = any(step.do in POINTER_STEPS for step in steps)
    if pointing:
        if view is None:
            raise InputError("look first with screen.read (or screen.capture): elements and pixels refer "
                             "to what you last saw")
        if time.monotonic() - view.taken > MAX_VIEW_AGE_S:
            raise Stale("what you last saw is over 5 minutes old and the screen may have changed; "
                        "use screen.read again")
    target = 0
    if window:
        target = desktop.find(window)
        if not target:
            raise InputError(f"no open window has {window!r} in its title")
    elif pointing and view.handle:
        target = view.handle
        if not desktop.exists(target):
            raise InputError("the window you last saw is closed; use screen.read again")
    if target:
        _guard(desktop.info(target), 0)
        desktop.activate(target)
    origin = (0, 0)
    if pointing:
        origin = desktop.origin(view.handle) if view.handle else (view.area["x"], view.area["y"])
    expected = desktop.info(view.handle).pid if pointing and view.handle else 0

    total = len(steps)
    last = desktop.cursor()
    for index, step in enumerate(steps, 1):
        try:
            _owner_check(desktop, last, index, total)
            if step.do in POINTER_STEPS:
                point = _to_screen(view, origin, step.x, step.y, index, step.element)
                end = (_to_screen(view, origin, step.to_x, step.to_y, index, step.to_element)
                       if step.do == "drag" else None)
                for spot in (point, end):
                    if spot is not None:
                        under = desktop.at(*spot)
                        _guard(under, index)
                        if expected and under.pid != expected:
                            raise InputError(f"step {index}: another window ({under.title or under.process}) "
                                             "covers that spot; use screen.read again")
                _point(desktop, step, point, end)
                last = end or point     # donde lo dejó Muse: si luego está en otro sitio, lo movió el dueño
            elif step.do == "wait":
                _wait(desktop, step.seconds, last, index, total)
            else:
                _guard(desktop.foreground(), index)
                if step.do == "type":
                    _type(desktop, step.text, index)
                else:
                    codes = [_KEYS[name] for name in step.keys]
                    for code in codes:
                        desktop.key(code, True)
                    for code in reversed(codes):
                        desktop.key(code, False)
                time.sleep(desktop.pause)
        except Stopped:
            raise
        except InputError as problem:
            done = f"; the {index - 1} step(s) before it were done" if index > 1 else ""
            raise InputError(f"{problem}{done}") from None
    front = desktop.foreground()
    return {"done": total, "foreground": front.title}


def _owner_check(desktop: "Desktop", last: tuple[int, int], index: int, total: int) -> None:
    held = desktop.escape_held()
    now = desktop.cursor()
    if held or abs(now[0] - last[0]) > TAKEOVER_PX or abs(now[1] - last[1]) > TAKEOVER_PX:
        why = "is holding Esc" if held else "moved the mouse"
        raise Stopped(f"the owner {why}, so this stopped before step {index} of {total}")


def _wait(desktop: "Desktop", seconds: float, last: tuple[int, int], index: int, total: int) -> None:
    until = time.monotonic() + seconds * desktop.pace
    while time.monotonic() < until:
        time.sleep(min(0.1, max(0.0, until - time.monotonic())))
        _owner_check(desktop, last, index, total)


def _point(desktop: "Desktop", step: Step, point: tuple[int, int], end: tuple[int, int] | None) -> None:
    pause = desktop.pause
    desktop.move(*point)
    time.sleep(pause / 3)
    if step.do in ("click", "double_click", "right_click"):
        button = "right" if step.do == "right_click" else "left"
        for _ in range(2 if step.do == "double_click" else 1):
            desktop.button(button, True)
            time.sleep(pause / 5)
            desktop.button(button, False)
            time.sleep(pause / 2)
    elif step.do == "scroll":
        desktop.wheel(step.amount)
    elif step.do == "drag":
        desktop.button("left", True)
        try:
            for part in range(1, 11):
                time.sleep(pause / 10)
                desktop.move(point[0] + (end[0] - point[0]) * part // 10,
                             point[1] + (end[1] - point[1]) * part // 10)
            time.sleep(pause / 3)
        finally:
            desktop.button("left", False)
    time.sleep(pause)


def _type(desktop: "Desktop", text: str, index: int) -> None:
    for start in range(0, len(text), 40):
        if start:
            _guard(desktop.foreground(), index)     # la ventana de delante puede haber cambiado
            if desktop.escape_held():
                raise Stopped(f"the owner is holding Esc, so typing stopped after {start} characters")
        for char in text[start:start + 40]:
            if char == "\n":
                desktop.key(0x0D, True)
                desktop.key(0x0D, False)
            elif char == "\t":
                desktop.key(0x09, True)
                desktop.key(0x09, False)
            else:
                desktop.char(char)
        time.sleep(desktop.pause / 10)


# ---------------------------------------------------------------------------
# Windows

_INPUT_MOUSE, _INPUT_KEYBOARD = 0, 1
_KEYUP, _UNICODE, _EXTENDEDKEY = 0x0002, 0x0004, 0x0001
_MOVE, _ABSOLUTE, _VIRTUALDESK, _WHEEL = 0x0001, 0x8000, 0x4000, 0x0800
_BUTTONS = {("left", True): 0x0002, ("left", False): 0x0004, ("right", True): 0x0008, ("right", False): 0x0010}


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KeyInput(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", _MouseInput), ("ki", _KeyInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _InputUnion)]


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class Desktop:
    """El escritorio de verdad. Las pruebas ponen otro en su lugar."""

    pause = 0.15        # lo que se espera a que un programa reaccione
    pace = 1.0          # las pruebas aceleran las esperas

    def __init__(self) -> None:
        handle = ctypes.c_void_p
        self._user32 = user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._advapi32 = advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        user32.GetCursorPos.argtypes = [ctypes.POINTER(_Point)]
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.WindowFromPoint.argtypes = [_Point]
        user32.WindowFromPoint.restype = handle
        user32.GetAncestor.argtypes = [handle, wintypes.UINT]
        user32.GetAncestor.restype = handle
        user32.GetForegroundWindow.restype = handle
        user32.GetWindowThreadProcessId.argtypes = [handle, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowTextLengthW.argtypes = [handle]
        user32.GetWindowTextW.argtypes = [handle, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowRect.argtypes = [handle, ctypes.POINTER(screen._Rect)]
        user32.IsWindow.argtypes = [handle]
        user32.IsWindowVisible.argtypes = [handle]
        user32.EnumWindows.argtypes = [screen._WindowProc, handle]
        user32.IsIconic.argtypes = [handle]
        user32.ShowWindow.argtypes = [handle, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [handle]
        user32.BringWindowToTop.argtypes = [handle]
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = handle
        kernel32.CloseHandle.argtypes = [handle]
        kernel32.QueryFullProcessImageNameW.argtypes = [handle, wintypes.DWORD, wintypes.LPWSTR,
                                                        ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetCurrentProcess.restype = handle
        advapi32.OpenProcessToken.argtypes = [handle, wintypes.DWORD, ctypes.POINTER(handle)]
        advapi32.GetTokenInformation.argtypes = [handle, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD)]
        self._me_elevated = self._elevated(kernel32.GetCurrentProcess()) is True

    # -- mirar ---------------------------------------------------------------

    def cursor(self) -> tuple[int, int]:
        point = _Point()
        self._user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def escape_held(self) -> bool:
        return bool(self._user32.GetAsyncKeyState(0x1B) & 0x8000)

    def exists(self, handle: int) -> bool:
        return bool(self._user32.IsWindow(handle))

    def find(self, title: str) -> int:
        for handle, found in screen._windows(self._user32):
            if title.lower() in found.lower():
                return handle
        return 0

    def open_windows(self) -> list[int]:
        """Las ventanas que el dueño tiene a la vista, de delante hacia atrás."""
        return [handle for handle, _ in screen._windows(self._user32)]

    def rect(self, handle: int) -> tuple[int, int, int, int]:
        rect = screen._Rect()
        self._user32.GetWindowRect(handle, ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom

    def origin(self, handle: int) -> tuple[int, int]:
        return self.rect(handle)[:2]

    def minimized(self, handle: int) -> bool:
        return bool(self._user32.IsIconic(handle))

    def family(self, handle: int, limit: int = 5) -> list[int]:
        """Las otras ventanas visibles del mismo programa: sus menús y desplegables."""
        user32 = self._user32
        owner = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        found: list[int] = []

        def visit(window, _data) -> int:
            if window != handle and user32.IsWindowVisible(window):
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
                if pid.value == owner.value:
                    found.append(int(window))
            return len(found) < limit

        user32.EnumWindows(screen._WindowProc(visit), None)
        return found

    def at(self, x: int, y: int) -> WindowInfo:
        window = self._user32.WindowFromPoint(_Point(x, y))
        return self.info(self._user32.GetAncestor(window, 2) or window) if window else WindowInfo()

    def foreground(self) -> WindowInfo:
        window = self._user32.GetForegroundWindow()
        return self.info(window) if window else WindowInfo()

    def info(self, handle: int) -> WindowInfo:
        user32, kernel32 = self._user32, self._kernel32
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        length = user32.GetWindowTextLengthW(handle)
        text = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, text, length + 1)
        name, elevated = "", True       # lo que no se deja mirar se trata como protegido
        process = kernel32.OpenProcess(0x1000, False, pid.value) if pid.value else None
        if process:
            try:
                path = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(len(path))
                if kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
                    name = os.path.basename(path.value).lower()
                elevated = self._elevated(process) is not False and not self._me_elevated
            finally:
                kernel32.CloseHandle(process)
        return WindowInfo(int(handle or 0), pid.value, text.value, name, elevated)

    def _elevated(self, process) -> bool | None:
        """True o False; None si Windows no deja saberlo."""
        token = ctypes.c_void_p()
        if not self._advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
            return None
        try:
            value, size = wintypes.DWORD(0), wintypes.DWORD(0)
            if not self._advapi32.GetTokenInformation(token, 20, ctypes.byref(value), ctypes.sizeof(value),
                                                      ctypes.byref(size)):
                return None
            return bool(value.value)
        finally:
            self._kernel32.CloseHandle(token)

    # -- hacer ---------------------------------------------------------------

    def activate(self, handle: int) -> None:
        user32 = self._user32
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)
        front = user32.GetForegroundWindow()
        if front != handle:
            # Windows solo deja traer una ventana al frente a quien comparte la entrada con la de delante.
            mine = self._kernel32.GetCurrentThreadId()
            theirs = user32.GetWindowThreadProcessId(front, None) if front else 0
            attached = bool(theirs and theirs != mine and user32.AttachThreadInput(mine, theirs, True))
            try:
                user32.BringWindowToTop(handle)
                user32.SetForegroundWindow(handle)
            finally:
                if attached:
                    user32.AttachThreadInput(mine, theirs, False)
        wanted = self.info(handle).pid
        until = time.monotonic() + 1.5
        while time.monotonic() < until:
            if self.foreground().pid == wanted:
                time.sleep(self.pause)
                return
            time.sleep(0.05)
        raise InputError(f"Windows did not bring {self.info(handle).title!r} to the front; "
                         "ask the owner to click that window and try again")

    def _send(self, *inputs: _Input) -> None:
        batch = (_Input * len(inputs))(*inputs)
        if self._user32.SendInput(len(inputs), batch, ctypes.sizeof(_Input)) != len(inputs):
            raise InputError("Windows refused the mouse or keyboard input; the PC may be locked or showing "
                             "a security prompt")

    def move(self, x: int, y: int) -> None:
        metrics = self._user32.GetSystemMetrics
        left, top, width, height = metrics(76), metrics(77), metrics(78), metrics(79)
        event = _Input(_INPUT_MOUSE)
        event.u.mi = _MouseInput((x - left) * 65535 // max(1, width - 1), (y - top) * 65535 // max(1, height - 1),
                                 0, _MOVE | _ABSOLUTE | _VIRTUALDESK, 0, 0)
        self._send(event)
        if self.cursor() != (x, y):
            self._user32.SetCursorPos(x, y)

    def button(self, which: str, down: bool) -> None:
        event = _Input(_INPUT_MOUSE)
        event.u.mi = _MouseInput(0, 0, 0, _BUTTONS[(which, down)], 0, 0)
        self._send(event)

    def wheel(self, notches: int) -> None:
        event = _Input(_INPUT_MOUSE)
        event.u.mi = _MouseInput(0, 0, (-notches * 120) & 0xFFFFFFFF, _WHEEL, 0, 0)
        self._send(event)

    def key(self, code: int, down: bool) -> None:
        flags = (0 if down else _KEYUP) | (_EXTENDEDKEY if code in _EXTENDED else 0)
        event = _Input(_INPUT_KEYBOARD)
        event.u.ki = _KeyInput(code, 0, flags, 0, 0)
        self._send(event)

    def char(self, char: str) -> None:
        units = char.encode("utf-16-le")
        events = []
        for start in range(0, len(units), 2):
            unit = int.from_bytes(units[start:start + 2], "little")
            for flags in (_UNICODE, _UNICODE | _KEYUP):
                event = _Input(_INPUT_KEYBOARD)
                event.u.ki = _KeyInput(0, unit, flags, 0, 0)
                events.append(event)
        self._send(*events)
