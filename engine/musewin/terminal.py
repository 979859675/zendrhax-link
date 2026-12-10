"""Una consola de verdad para las sesiones de Muse: ConPTY y una pantalla virtual.

Las sesiones normales de ``muse-session`` hablan con PowerShell por tuberías:
sirven para comandos, pero un programa que dibuja la pantalla (un editor, un
menú, un instalador con flechas) o que pide una clave necesita una consola.
Aquí están las dos piezas que la dan:

- ``Pty``: arranca un programa dentro de una pseudoconsola de Windows
  (ConPTY, Windows 10 1809 o posterior). Lo que el programa pinta llega como
  texto con secuencias de terminal; lo que se le escribe, como teclas.
- ``Screen``: interpreta esas secuencias y mantiene qué hay en cada celda,
  como haría la ventana de una terminal. De ahí sale la pantalla que lee Muse.
  Las líneas que salen por arriba se entregan a ``on_scroll``: son el
  historial. No guarda colores, pero sí qué texto está resaltado (vídeo
  inverso o color de fondo): es como un menú marca la opción elegida.

Solo usa la biblioteca estándar: lo carga ``sessions.py``, que se ejecuta
suelto con ``python -I``.
"""

from __future__ import annotations

import ctypes
import unicodedata
from ctypes import wintypes

MARK = "\0"                           # al final de una celda: está resaltada
MAX_HIGHLIGHTS = 40
DEFAULT_COLS, DEFAULT_ROWS = 120, 30
MIN_COLS, MAX_COLS = 20, 300
MIN_ROWS, MAX_ROWS = 5, 100

# Teclas por su nombre, como las manda una terminal.
KEYS = {
    "enter": "\r", "return": "\r", "tab": "\t", "esc": "\x1b", "escape": "\x1b", "space": " ",
    "backspace": "\x7f", "up": "\x1b[A", "down": "\x1b[B", "right": "\x1b[C", "left": "\x1b[D",
    "home": "\x1b[H", "end": "\x1b[F", "insert": "\x1b[2~", "delete": "\x1b[3~", "del": "\x1b[3~",
    "pageup": "\x1b[5~", "pgup": "\x1b[5~", "pagedown": "\x1b[6~", "pgdn": "\x1b[6~",
    "shift+tab": "\x1b[Z",
    "f1": "\x1bOP", "f2": "\x1bOQ", "f3": "\x1bOR", "f4": "\x1bOS", "f5": "\x1b[15~", "f6": "\x1b[17~",
    "f7": "\x1b[18~", "f8": "\x1b[19~", "f9": "\x1b[20~", "f10": "\x1b[21~", "f11": "\x1b[23~",
    "f12": "\x1b[24~",
}


def key(word: str) -> str | None:
    """La secuencia de una tecla con nombre (``up``, ``ctrl+c``, ``alt+x``), o None si no lo es."""
    name = word.lower()
    if name in KEYS:
        return KEYS[name]
    if name.startswith("ctrl+") and len(name) == 6 and ("a" <= name[5] <= "z" or name[5] in "[\\]^_@"):
        return chr(ord(name[5].upper()) & 0x1F)
    if name.startswith("alt+") and len(word) == 5:
        return "\x1b" + word[4]
    return None


class Screen:
    """La pantalla de una terminal: celdas, cursor, zona de desplazamiento y pantalla alternativa."""

    def __init__(self, cols: int = DEFAULT_COLS, rows: int = DEFAULT_ROWS, on_scroll=None) -> None:
        self.cols, self.rows = cols, rows
        self.on_scroll = on_scroll
        self.title = ""
        self.cursor_shown = True
        self.alt = False                # un programa de pantalla completa tiene la suya
        self._main = self._blank()
        self._other = self._blank()
        self.cells = self._main
        self.row = self.col = 0
        self._wrap_next = False         # el cursor llegó al borde: el siguiente carácter baja de línea
        self._autowrap = True
        self._origin = False
        self._top, self._bottom = 0, rows - 1
        self._saved = (0, 0)
        self._saved_main = (0, 0)
        self._last = " "
        self._reverse = self._background = False
        self._state = "text"
        self._args = ""
        self._string = ""

    def _blank(self) -> list[list[str]]:
        return [[" "] * self.cols for _ in range(self.rows)]

    def lines(self) -> list[str]:
        return ["".join(row).replace(MARK, "").rstrip() for row in self.cells]

    def highlights(self) -> list[tuple[int, int, str]]:
        """Los textos resaltados: (línea, columna, texto), contando desde 1.

        Si casi toda la pantalla tiene color de fondo, no es un resalte y no se da nada.
        """
        found, marked = [], 0
        for at, row in enumerate(self.cells):
            start = None
            for column in range(self.cols + 1):
                on = column < self.cols and MARK in row[column]
                marked += on
                if on and start is None:
                    start = column
                elif not on and start is not None:
                    text = "".join(row[start:column]).replace(MARK, "")
                    if text.strip():
                        found.append((at + 1, start + 1 + len(text) - len(text.lstrip()), text.strip()))
                    start = None
        if marked > self.cols * self.rows * 0.4:
            return []
        return found[:MAX_HIGHLIGHTS]

    def resize(self, cols: int, rows: int) -> None:
        """Cambia el tamaño. Lo que no cabe por arriba pasa al historial; el programa vuelve a pintar."""
        for name in ("_main", "_other"):
            grid = getattr(self, name)
            for row in grid:
                del row[cols:]
                row.extend([" "] * (cols - len(row)))
            while len(grid) > rows:
                blank = not "".join(grid[-1]).strip()
                if blank and (grid is not self.cells or self.row < len(grid) - 1):
                    grid.pop()
                    continue
                gone = grid.pop(0)
                if grid is self.cells:
                    self.row = max(0, self.row - 1)
                    if not self.alt and self.on_scroll is not None:
                        self.on_scroll("".join(gone).replace(MARK, "").rstrip())
            while len(grid) < rows:
                grid.append([" "] * cols)
        self.cols, self.rows = cols, rows
        self._top, self._bottom = 0, rows - 1
        self._move(self.row, self.col)

    # --- Entrada -------------------------------------------------------------

    def feed(self, text: str) -> str:
        """Pinta ``text``. Devuelve lo que la terminal contesta al programa (posición del cursor…)."""
        reply = []
        for char in text:
            state = self._state
            if state == "text":
                if char == "\x1b":
                    self._state = "esc"
                elif char >= " " and char != "\x7f":
                    self._put(char)
                else:
                    self._control(char)
            elif state == "esc":
                self._escape(char)
            elif state == "csi":
                if "\x40" <= char <= "\x7e":
                    self._state = "text"
                    answer = self._csi(self._args, char)
                    if answer:
                        reply.append(answer)
                elif char == "\x1b":
                    self._state = "esc"
                elif char < " ":
                    self._control(char)
                else:
                    self._args += char
            elif state == "skip":           # el carácter que sigue a ESC ( y similares
                self._state = "text"
            elif state == "string":         # título de la ventana y otros textos: hasta BEL o ESC \
                if char == "\x07":
                    self._end_string()
                elif char == "\x1b":
                    self._state = "string-esc"
                elif len(self._string) < 4096:
                    self._string += char
            elif state == "string-esc":
                self._end_string()
                if char != "\\":
                    self._state = "esc"
                    self._escape(char)
        return "".join(reply)

    def _end_string(self) -> None:
        kind, _, value = self._string.partition(";")
        if kind in ("]0", "]2"):
            self.title = value[:200]
        self._string = ""
        self._state = "text"

    def _control(self, char: str) -> None:
        if char == "\r":
            self.col, self._wrap_next = 0, False
        elif char in "\n\x0b\x0c":
            self._index()
        elif char == "\b":
            self.col, self._wrap_next = max(0, self.col - 1), False
        elif char == "\t":
            self.col = min(self.cols - 1, (self.col // 8 + 1) * 8)

    def _put(self, char: str) -> None:
        if unicodedata.combining(char):
            target = self.col if self._wrap_next else self.col - 1
            if target >= 0 and len(self.cells[self.row][target]) < 8:
                self.cells[self.row][target] += char
            return
        wide = unicodedata.east_asian_width(char) in ("W", "F")
        if self._wrap_next or (wide and self.col == self.cols - 1):
            if self._autowrap:
                self.col = 0
                self._index()
            self._wrap_next = False
        row = self.cells[self.row]
        row[self.col] = char + MARK if self._reverse or self._background else char
        if wide and self.col + 1 < self.cols:
            row[self.col + 1] = ""
        self._last = char
        self.col += 2 if wide else 1
        if self.col >= self.cols:
            self.col = self.cols - 1
            self._wrap_next = True

    # --- Desplazamiento ---------------------------------------------------------

    def _scroll_up(self, count: int, top: int | None = None) -> None:
        top = self._top if top is None else top
        for _ in range(min(count, self._bottom - top + 1)):
            gone = self.cells.pop(top)
            if top == 0 and not self.alt and self.on_scroll is not None:
                self.on_scroll("".join(gone).replace(MARK, "").rstrip())
            self.cells.insert(self._bottom, [" "] * self.cols)

    def _scroll_down(self, count: int, top: int | None = None) -> None:
        top = self._top if top is None else top
        for _ in range(min(count, self._bottom - top + 1)):
            self.cells.pop(self._bottom)
            self.cells.insert(top, [" "] * self.cols)

    def _index(self) -> None:
        self._wrap_next = False
        if self.row == self._bottom:
            self._scroll_up(1)
        elif self.row < self.rows - 1:
            self.row += 1

    def _reverse_index(self) -> None:
        self._wrap_next = False
        if self.row == self._top:
            self._scroll_down(1)
        elif self.row > 0:
            self.row -= 1

    # --- Secuencias -------------------------------------------------------------

    def _escape(self, char: str) -> None:
        self._state = "text"
        if char == "[":
            self._state, self._args = "csi", ""
        elif char in "]PX^_":
            self._state, self._string = "string", char
        elif char in "()*+#% ":
            self._state = "skip"
        elif char == "7":
            self._saved = (self.row, self.col)
        elif char == "8":
            self._move(*self._saved)
        elif char == "D":
            self._index()
        elif char == "E":
            self.col = 0
            self._index()
        elif char == "M":
            self._reverse_index()
        elif char == "c":
            self.__init__(self.cols, self.rows, self.on_scroll)

    def _move(self, row: int, col: int) -> None:
        self.row = max(0, min(self.rows - 1, row))
        self.col = max(0, min(self.cols - 1, col))
        self._wrap_next = False

    def _erase(self, row: int, start: int, end: int) -> None:
        # Borrar pinta con el color de fondo que haya: así dibujan los programas sus barras.
        self.cells[row][start:end] = [" " + MARK if self._background else " "] * (min(end, self.cols) - start)

    def _style(self, numbers: list[int]) -> None:
        """Del color solo interesa si el texto queda resaltado."""
        at = 0
        while at < len(numbers):
            code = numbers[at]
            if code == 0:
                self._reverse = self._background = False
            elif code == 7:
                self._reverse = True
            elif code == 27:
                self._reverse = False
            elif 40 <= code <= 47 or 100 <= code <= 107:
                self._background = True
            elif code == 49:
                self._background = False
            elif code in (38, 48):          # color extendido: 5;n o 2;r;g;b
                if code == 48:
                    self._background = True
                kind = numbers[at + 1] if at + 1 < len(numbers) else 0
                at += 4 if kind == 2 else 2 if kind == 5 else 0
            at += 1

    def _csi(self, args: str, final: str) -> str:
        private = args[:1] if args[:1] in "?><=" else ""
        body = args[len(private):].rstrip(" !\"#$%&'()*+,-./")
        extra = args[len(private) + len(body):]
        numbers = []
        for part in body.replace(":", ";").split(";"):
            numbers.append(int(part) if part.isdigit() else 0)
        first = numbers[0] if numbers else 0
        count = max(1, first)
        if private == "?":
            if final in "hl" and not extra:
                for mode in numbers:
                    self._mode(mode, final == "h")
            return ""
        if private:
            return "\x1b[>0;10;1c" if private == ">" and final == "c" else ""
        if extra:
            return ""
        if final == "A":
            self._move(max(self.row - count, self._top if self.row >= self._top else 0), self.col)
        elif final in "Be":
            self._move(min(self.row + count, self._bottom if self.row <= self._bottom else self.rows - 1), self.col)
        elif final in "Ca":
            self._move(self.row, self.col + count)
        elif final == "D":
            self._move(self.row, self.col - count)
        elif final == "E":
            self._move(self.row + count, 0)
        elif final == "F":
            self._move(self.row - count, 0)
        elif final in "G`":
            self._move(self.row, count - 1)
        elif final == "d":
            self._move(count - 1 + (self._top if self._origin else 0), self.col)
        elif final in "Hf":
            column = max(1, numbers[1]) if len(numbers) > 1 else 1
            self._move(count - 1 + (self._top if self._origin else 0), column - 1)
        elif final == "J":
            if first == 0:
                self._erase(self.row, self.col, self.cols)
                for row in range(self.row + 1, self.rows):
                    self._erase(row, 0, self.cols)
            elif first == 1:
                for row in range(self.row):
                    self._erase(row, 0, self.cols)
                self._erase(self.row, 0, self.col + 1)
            elif first in (2, 3):
                for row in range(self.rows):
                    self._erase(row, 0, self.cols)
        elif final == "K":
            if first == 0:
                self._erase(self.row, self.col, self.cols)
            elif first == 1:
                self._erase(self.row, 0, self.col + 1)
            elif first == 2:
                self._erase(self.row, 0, self.cols)
        elif final == "L" and self._top <= self.row <= self._bottom:
            self._scroll_down(count, self.row)
            self.col, self._wrap_next = 0, False
        elif final == "M" and self._top <= self.row <= self._bottom:
            for _ in range(min(count, self._bottom - self.row + 1)):
                self.cells.pop(self.row)
                self.cells.insert(self._bottom, [" "] * self.cols)
            self.col, self._wrap_next = 0, False
        elif final == "P":
            row = self.cells[self.row]
            count = min(count, self.cols - self.col)
            del row[self.col:self.col + count]
            row.extend([" "] * count)
        elif final == "@":
            row = self.cells[self.row]
            count = min(count, self.cols - self.col)
            row[self.col:self.col] = [" "] * count
            del row[self.cols:]
        elif final == "X":
            self._erase(self.row, self.col, min(self.cols, self.col + count))
        elif final == "S":
            self._scroll_up(count)
        elif final == "T":
            self._scroll_down(count)
        elif final == "b":
            for _ in range(min(count, self.cols * self.rows)):
                self._put(self._last)
        elif final == "r":
            top = count - 1
            bottom = (numbers[1] if len(numbers) > 1 and numbers[1] else self.rows) - 1
            if 0 <= top < bottom < self.rows:
                self._top, self._bottom = top, bottom
            else:
                self._top, self._bottom = 0, self.rows - 1
            self._move(self._top if self._origin else 0, 0)
        elif final == "s":
            self._saved = (self.row, self.col)
        elif final == "u":
            self._move(*self._saved)
        elif final == "m":
            self._style(numbers)
        elif final == "n":
            if first == 6:
                return f"\x1b[{self.row + 1};{self.col + 1}R"
            if first == 5:
                return "\x1b[0n"
        elif final == "c" and first == 0:
            return "\x1b[?1;2c"             # "soy una terminal sencilla": un VT100 con opciones
        return ""

    def _mode(self, mode: int, on: bool) -> None:
        if mode in (1049, 1047, 47):
            if on == self.alt:
                return
            if on:
                self._saved_main = (self.row, self.col)
                self._other = self._blank()
                self._main, self.cells = self.cells, self._other
            else:
                self.cells = self._main
                self._move(*self._saved_main)
            self.alt = on
            self._top, self._bottom = 0, self.rows - 1
        elif mode == 25:
            self.cursor_shown = on
        elif mode == 7:
            self._autowrap = on
        elif mode == 6:
            self._origin = on
            self._move(self._top if on else 0, 0)


# --- ConPTY ------------------------------------------------------------------------------

_PSEUDOCONSOLE = 0x00020016             # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
_EXTENDED_STARTUPINFO = 0x00080000
_UNICODE_ENVIRONMENT = 0x00000400
_USE_STD_HANDLES = 0x00000100
_STILL_ACTIVE = 259


class _Coord(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
        ("title", wintypes.LPWSTR), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
        ("x_size", wintypes.DWORD), ("y_size", wintypes.DWORD), ("x_chars", wintypes.DWORD),
        ("y_chars", wintypes.DWORD), ("fill", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("show", wintypes.WORD), ("reserved2_size", wintypes.WORD), ("reserved2", ctypes.c_void_p),
        ("stdin", wintypes.HANDLE), ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE),
    ]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("info", _StartupInfo), ("attributes", ctypes.c_void_p)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE),
                ("pid", wintypes.DWORD), ("thread_id", wintypes.DWORD)]


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, dword, pointer = wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER
    kernel32.CreatePipe.argtypes = [pointer(handle), pointer(handle), ctypes.c_void_p, dword]
    kernel32.CreatePseudoConsole.argtypes = [_Coord, handle, handle, dword, pointer(handle)]
    kernel32.CreatePseudoConsole.restype = ctypes.c_long
    kernel32.ClosePseudoConsole.argtypes = [handle]
    kernel32.ResizePseudoConsole.argtypes = [handle, _Coord]
    kernel32.ResizePseudoConsole.restype = ctypes.c_long
    kernel32.ClosePseudoConsole.restype = None
    kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, dword, dword, pointer(ctypes.c_size_t)]
    kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, dword, ctypes.c_size_t, ctypes.c_void_p,
                                                   ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.BOOL, dword, ctypes.c_void_p, wintypes.LPCWSTR,
                                        ctypes.c_void_p, pointer(_ProcessInfo)]
    kernel32.ReadFile.argtypes = [handle, ctypes.c_void_p, dword, pointer(dword), ctypes.c_void_p]
    kernel32.WriteFile.argtypes = [handle, ctypes.c_void_p, dword, pointer(dword), ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [handle]
    kernel32.GetExitCodeProcess.argtypes = [handle, pointer(dword)]
    kernel32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]
    return kernel32


class Pty:
    """Un programa dentro de una pseudoconsola de Windows."""

    def __init__(self, command_line: str, cwd: str | None, env: dict[str, str],
                 cols: int = DEFAULT_COLS, rows: int = DEFAULT_ROWS) -> None:
        self._k = kernel32 = _kernel32()
        if not hasattr(kernel32, "CreatePseudoConsole"):
            raise OSError("this Windows has no terminal support (it needs Windows 10 1809 or later)")
        handle = wintypes.HANDLE
        in_read, in_write, out_read, out_write = handle(), handle(), handle(), handle()
        if not kernel32.CreatePipe(ctypes.byref(in_read), ctypes.byref(in_write), None, 0) or \
                not kernel32.CreatePipe(ctypes.byref(out_read), ctypes.byref(out_write), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        self._console = handle()
        result = kernel32.CreatePseudoConsole(_Coord(cols, rows), in_read, out_write, 0,
                                              ctypes.byref(self._console))
        # La consola se queda con sus copias de estos dos extremos.
        kernel32.CloseHandle(in_read)
        kernel32.CloseHandle(out_write)
        self._input, self._output = in_write, out_read
        self._process = None
        self.pid = 0
        if result != 0:
            self._close_pipes()
            raise OSError(f"Windows could not open a terminal (error 0x{result & 0xFFFFFFFF:08X})")

        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        startup = _StartupInfoEx()
        startup.info.cb = ctypes.sizeof(_StartupInfoEx)
        # Sin esto, el programa heredaría la entrada y la salida de este proceso en vez de la consola.
        startup.info.flags = _USE_STD_HANDLES
        startup.attributes = ctypes.cast(attributes, ctypes.c_void_p)
        info = _ProcessInfo()
        # Un proceso creado en su propio grupo ignora Ctrl+C, y sus hijos lo heredan: aquí se
        # vuelve a atender, o Ctrl+C no pararía nada dentro de la terminal.
        kernel32.SetConsoleCtrlHandler(None, False)
        block = ctypes.create_unicode_buffer(
            "".join(f"{name}={value}\0" for name, value in sorted(env.items()) if name and "=" not in name[1:]) + "\0")
        try:
            if not kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)) or \
                    not kernel32.UpdateProcThreadAttribute(attributes, 0, _PSEUDOCONSOLE, self._console,
                                                           ctypes.sizeof(handle), None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            started = kernel32.CreateProcessW(
                None, ctypes.create_unicode_buffer(command_line), None, None, False,
                _EXTENDED_STARTUPINFO | _UNICODE_ENVIRONMENT, block, cwd or None,
                ctypes.byref(startup), ctypes.byref(info))
            if not started:
                raise ctypes.WinError(ctypes.get_last_error())
        except OSError:
            self.close()
            self._close_pipes()
            raise
        finally:
            kernel32.DeleteProcThreadAttributeList(attributes)
        kernel32.CloseHandle(info.thread)
        self._process = info.process
        self.pid = info.pid

    def read(self) -> bytes:
        """Lo siguiente que pinta el programa. Vacío cuando la consola se cierra."""
        buffer = ctypes.create_string_buffer(65536)
        count = wintypes.DWORD()
        output = self._output
        if not output:
            return b""
        if not self._k.ReadFile(output, buffer, len(buffer), ctypes.byref(count), None):
            # Quien lee es quien cierra este extremo: cerrarlo desde otro hilo a media lectura se bloquea.
            self._output = None
            self._k.CloseHandle(output)
            return b""
        return buffer.raw[:count.value]

    def write(self, data: bytes) -> None:
        """Teclas para el programa."""
        view = memoryview(data)
        while view and self._input:
            count = wintypes.DWORD()
            if not self._k.WriteFile(self._input, bytes(view[:65536]), min(len(view), 65536),
                                     ctypes.byref(count), None) or not count.value:
                return
            view = view[count.value:]

    def resize(self, cols: int, rows: int) -> None:
        if self._console:
            self._k.ResizePseudoConsole(self._console, _Coord(cols, rows))

    def exit_code(self) -> int | None:
        """El código de salida, o None si el programa sigue en marcha."""
        if not self._process:
            return -1
        code = wintypes.DWORD()
        if not self._k.GetExitCodeProcess(self._process, ctypes.byref(code)):
            return -1
        return None if code.value == _STILL_ACTIVE else ctypes.c_long(code.value).value

    def _close_pipes(self) -> None:
        for name in ("_input", "_output"):
            pipe = getattr(self, name, None)
            if pipe:
                setattr(self, name, None)
                self._k.CloseHandle(pipe)

    def close(self) -> None:
        """Cierra la consola: lo que quede dentro termina. Hay que seguir leyendo hasta que ``read`` dé vacío."""
        console, self._console = self._console, None
        if console:
            self._k.ClosePseudoConsole(console)
        entry, self._input = self._input, None
        if entry:
            self._k.CloseHandle(entry)
        process, self._process = self._process, None
        if process:
            self._k.CloseHandle(process)
