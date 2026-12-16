"""Muse señala algo en la pantalla del dueño: lo que hay detrás de ``screen.point``.

«¿Dónde está el botón de guardar?» se contesta mejor enseñándolo. Muse dice qué
elemento de su última lectura es (o qué punto de su última foto) y la app dibuja
encima un recuadro con un texto corto. No pulsa nada ni mueve el ratón.

- Solo señala lo que sigue ahí: se comprueba igual que antes de un clic.
- Mientras dura, se vuelve a mirar cada poco. Si la ventana se mueve, se tapa o
  cambia, el recuadro se quita: señalar otra cosa es peor que no señalar.
- El texto sale siempre firmado por Muse (lo pone la app), para que nadie lo
  confunda con un aviso de Windows. Nunca se dibuja sobre la ventana de esta app
  ni sobre los avisos de seguridad.
- Se rige por «Ver la pantalla», pero no pregunta: no lee nada nuevo para Muse
  ni cambia nada, solo le enseña algo al dueño.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

from musewin import desktop_input, screen
from musewin.desktop_input import Desktop, InputError, Stale

log = logging.getLogger(__name__)

COMMAND = "screen.point"
MAX_TEXT_CHARS = 120
SECONDS, MIN_SECONDS, MAX_SECONDS = 10, 2, 30
SPOT_PX = 56                # el recuadro de un punto de una foto, si Muse no dice su tamaño
LOOK_EVERY_S = 0.7          # cada cuánto se mira que siga ahí

SPEC = {
    "description": (
        "Show the owner where something is: a frame is drawn around it on their "
        "screen, with a short text of yours. Use it when they ask where "
        "something is or how to do a step themselves. It clicks nothing. First "
        "look with screen.read and give `element`, a number from that reading; "
        "for a window that cannot be read, x and y from your last "
        "screen.capture picture. One frame at a time; it goes away by itself, "
        "or as soon as the window changes. Say it in words too."
    ),
    "required": {},
    "optional": {
        "element": {"type": "integer", "description": "A number from your last screen.read."},
        "x": {"type": "integer", "description": "Instead of element: pixels of what you last saw, the centre of the thing."},
        "y": {"type": "integer", "description": "The same, from the top."},
        "width": {"type": "integer", "description": "With x and y: how wide the thing is, in those pixels."},
        "height": {"type": "integer", "description": "With x and y: how tall it is."},
        "text": {"type": "string", "description": (
            f"What to write next to it, in the owner's language, {MAX_TEXT_CHARS} characters at most: 'Click here to save'.")},
        "seconds": {"type": "integer", "description": f"How long it stays, {MIN_SECONDS} to {MAX_SECONDS}. Default {SECONDS}."},
    },
}


@dataclass(frozen=True)
class Target:
    element: int | None = None
    x: int | None = None
    y: int | None = None
    width: int = 0
    height: int = 0
    text: str = ""
    seconds: int = SECONDS


def _number(params: dict, name: str, low: int, high: int) -> int:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise InputError(f"{name} must be a whole number from {low} to {high}")
    return value


def parse(params: dict) -> Target:
    """La petición, comprobada. ``InputError`` dice qué está mal."""
    text = params.get("text")
    if text is not None and not isinstance(text, str):
        raise InputError("text must be a short text")
    text = " ".join("".join(char if char.isprintable() else " " for char in text or "").split())
    if len(text) > MAX_TEXT_CHARS:
        raise InputError(f"text is over {MAX_TEXT_CHARS} characters; keep it short and say the rest in the chat")
    seconds = SECONDS if params.get("seconds") is None else _number(params, "seconds", MIN_SECONDS, MAX_SECONDS)
    if params.get("element") is not None:
        return Target(element=_number(params, "element", 1, 100_000), text=text, seconds=seconds)
    if params.get("x") is None or params.get("y") is None:
        raise InputError("give `element`, a number from your last screen.read, or x and y")
    width, height = (0 if params.get(name) is None else _number(params, name, 1, 10_000) for name in ("width", "height"))
    return Target(x=_number(params, "x", 0, 100_000), y=_number(params, "y", 0, 100_000),
                  width=width, height=height, text=text, seconds=seconds)


class Pointer:
    """Pone la marca en la app y la quita cuando deja de ser verdad. Una cada vez."""

    def __init__(self, tell: Callable[[dict], None]) -> None:
        self._tell = tell
        self._lock = threading.Lock()
        self._current = 0
        self._gone = threading.Event()      # la marca de ahora ya no hace falta

    def show(self, target: Target, desktop: Desktop, may_raise: bool) -> str:
        """Dibuja la marca. Devuelve qué se señala; ``InputError`` si no se puede."""
        if not desktop_input._busy.acquire(timeout=30):
            raise InputError("screen.input is still running; wait for it")
        eye = None
        try:
            view = desktop_input._view
            if view is None:
                raise InputError("look first with screen.read: elements and pixels refer to what you last saw")
            if time.monotonic() - view.taken > desktop_input.MAX_VIEW_AGE_S:
                raise Stale("what you last saw is over 5 minutes old and the screen may have changed")
            eye = desktop.eye() if target.element is not None else None
            with screen._RealPixels():
                point, box, what = self._aim(view, target, desktop, may_raise)
                sure = True
                if eye is not None:
                    sure = desktop_input._still_there(view, target.element, point, eye, 0)
                origin = desktop.origin(view.handle) if view.handle else None
                pid = desktop.at(*point).pid
            with self._lock:
                self._gone.set()            # la anterior, si la había
                self._gone = gone = threading.Event()
                self._current += 1
                number = self._current
                self._tell({"event": "point", "id": number, "left": box[0], "top": box[1], "width": box[2],
                            "height": box[3], "text": target.text, "seconds": target.seconds})
            # Si hubo que insistir (un nombre que cambia solo), comparar nombres la quitaría enseguida.
            mark = view.elements[target.element] if eye is not None and sure else None
            threading.Thread(target=self._watch, name="musewin-point", daemon=True,
                             args=(number, gone, target.seconds, desktop, view.handle, origin, pid, point, mark, eye)).start()
            eye = None                      # desde aquí lo cierra el hilo
            return what
        finally:
            if eye is not None:
                eye.close()
            desktop_input._busy.release()

    def _aim(self, view, target: Target, desktop: Desktop, may_raise: bool):
        """El punto, el recuadro (en píxeles de la pantalla) y cómo se llama lo señalado."""
        def aim():
            origin = desktop.origin(view.handle) if view.handle else (view.area["x"], view.area["y"])
            return desktop_input._to_screen(view, origin, target.x, target.y, 0, target.element)

        try:
            if view.handle and not desktop.exists(view.handle):
                raise InputError("the window you last saw is closed; use screen.read again")
            hidden = bool(view.handle) and desktop.minimized(view.handle)
            point = aim()
            if view.handle and desktop_input.blocked(desktop.info(view.handle)):
                raise InputError(desktop_input.BLOCKED)
            expected = desktop.info(view.handle).pid if view.handle else 0
            if hidden or (expected and desktop.at(*point).pid != expected):
                if not may_raise:
                    raise InputError("that window is minimized or behind another one, and you may not move windows here; "
                                     "ask the owner to bring it to the front, then point again")
                desktop.activate(view.handle)
                point = aim()
                if desktop.at(*point).pid != expected:
                    raise InputError("another window covers that spot; use screen.read again")
        except InputError as problem:
            raise type(problem)(str(problem).removeprefix("step 0: ")) from None
        under = desktop.at(*point)
        if desktop_input.blocked(under):
            raise InputError(desktop_input.BLOCKED)
        if desktop_input.own(under):
            raise InputError("that is the Muse app's own window: you cannot point at it. `device.help` says what it has")
        if under.process in desktop_input.SECURITY_PROMPTS:
            raise InputError("that is a Windows security prompt; only the owner decides there")
        if target.element is not None:
            mark = view.elements[target.element]
            width, height, what = mark.width, mark.height, mark.label
        else:
            width, height = (round(size / view.scale) if size else SPOT_PX for size in (target.width, target.height))
            what = "that spot"
        return point, (point[0] - width // 2, point[1] - height // 2, width, height), what

    def _watch(self, number: int, gone: threading.Event, seconds: float, desktop: Desktop, handle: int,
               origin, pid: int, point: tuple[int, int], mark, eye) -> None:
        """Mira que lo señalado siga donde estaba; si no, quita la marca."""
        why = "time"
        try:
            until = time.monotonic() + seconds
            while time.monotonic() < until and not gone.wait(min(LOOK_EVERY_S, max(0.0, until - time.monotonic()))):
                with screen._RealPixels():
                    if handle and (not desktop.exists(handle) or desktop.origin(handle) != origin):
                        why = "the window moved or closed"
                        break
                    if desktop.at(*point).pid != pid:
                        why = "another window covers it"
                        break
                if mark is not None and not any(desktop_input._is(mark, seen) for seen in eye.under(*point) or []):
                    why = "the window changed"
                    break
        except Exception:
            log.exception("screen.point: could not go on watching the mark")
            why = "an error"
        finally:
            if eye is not None:
                eye.close()
            with self._lock:
                if number == self._current:
                    self._tell({"event": "point", "id": number, "off": True})
            log.info("screen.point: mark removed: %s", "another one replaced it" if gone.is_set() else why)

    def clear(self) -> None:
        self._gone.set()
