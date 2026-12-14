"""Las credenciales se guardan cifradas con Windows (DPAPI).

El SDK guarda en texto claro el token SDK (``sdk_token``) y las claves del
emparejado (``pairing.json``): en Linux los protege ser de root. Aquí se guardan
cifrados para la cuenta de Windows del dueño, sustituyendo las tres funciones de
``musegadget.config`` por las que pasan, sin tocar ``vendor/``.

Para qué sirve y para qué no: quien copie esos archivos, abra el disco desde
otro sistema o use otra cuenta de este PC no puede leerlos. Un programa que
corra con la cuenta del dueño sí puede pedirle a Windows que los descifre.

Lo que hubiera en claro (de versiones anteriores, o recién traído del Linux de
vinculación) se sigue leyendo, y ``seal`` lo cifra. Si no puede descifrar (otra
cuenta, otro PC), cuenta como que no están.

Si Windows no puede cifrar, **nada nuevo se escribe en claro**: el token no se
guarda y se dice; no se empieza a vincular; y unas claves renovadas se quedan en
la memoria, que es donde el servicio las usa, y se reintenta cada vez que las
lee. Si el motor se cierra antes de poder guardarlas, puede hacer falta vincular
otra vez. Lo único que puede seguir en claro es lo que ya lo estaba de antes:
borrarlo desvincularía el PC, así que se avisa en Diagnóstico (``state``).
"""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import threading
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger(__name__)

PREFIX = "dpapi:"
FIELD = "dpapi"
_ENTROPY = b"Zendrhax Link"     # no es un secreto: solo separa lo de esta app de lo de otras
_NO_UI = 0x1

# Cómo están guardadas (``state``).
NONE, ENCRYPTED, PLAIN, WAITING = "none", "encrypted", "plain", "waiting"

# Claves renovadas que Windows no dejó cifrar, por archivo: (lo que son, cómo estaba el archivo entonces).
_waiting: dict[str, tuple[dict, tuple]] = {}
_lock = threading.RLock()


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    return _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))


def _crypt(function: str, data: bytes) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    call = getattr(crypt32, function)
    call.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    call.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes, kernel32.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    source, entropy, out = _blob(data), _blob(_ENTROPY), _Blob()
    if not call(ctypes.byref(source), None, ctypes.byref(entropy), None, None, _NO_UI, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), f"{function} failed")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel32.LocalFree(out.data)


def protect(text: str) -> str:
    """El texto cifrado para esta cuenta de Windows. ``OSError`` si Windows no puede."""
    return base64.b64encode(_crypt("CryptProtectData", text.encode("utf-8"))).decode("ascii")


def unprotect(sealed: str) -> str:
    """Lo contrario. ``OSError`` si no es de esta cuenta o está dañado."""
    try:
        return _crypt("CryptUnprotectData", base64.b64decode(sealed, validate=True)).decode("utf-8")
    except ValueError as exc:       # base64 o UTF-8 que no lo son
        raise OSError("not something this app sealed") from exc


def works() -> bool:
    """Si Windows puede cifrar y descifrar ahora mismo para esta cuenta."""
    try:
        return unprotect(protect("prueba")) == "prueba"
    except OSError:
        return False


def token_text(token: str) -> str:
    """Lo que se escribe en ``sdk_token``. ``OSError`` si no se puede cifrar: en claro no se escribe."""
    return PREFIX + protect(token) + "\n"


def _stamp(path: Path) -> tuple:
    try:
        found = path.stat()
    except OSError:
        return ()
    return (found.st_mtime_ns, found.st_size)


def state(config, directory: Path | None = None) -> str:
    """``PLAIN`` si algo está guardado sin cifrar, ``WAITING`` si hay claves que solo están en la memoria."""
    directory = directory or config.state_dir()
    with _lock:
        if str(directory / config.PAIRING_FILE) in _waiting:
            return WAITING
    found = []
    for name in (config.SDK_TOKEN_FILE, config.PAIRING_FILE):
        try:
            text = (directory / name).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if name == config.SDK_TOKEN_FILE:
            found.append(text.startswith(PREFIX) or not text)
            continue
        try:
            saved = json.loads(text)
        except ValueError:
            continue        # dañado: no hay claves que leer
        found.append(not isinstance(saved, dict) or isinstance(saved.get(FIELD), str))
    return NONE if not found else ENCRYPTED if all(found) else PLAIN


def install(config) -> None:
    """Sustituye en ``musegadget.config`` las lecturas y escrituras de credenciales."""
    plain_token, plain_load, plain_save = config.sdk_token, config.load_json, config.save_json

    def sdk_token(directory: Path | None = None) -> str | None:
        if os.environ.get(config.SDK_TOKEN_ENV):
            return plain_token(directory)
        try:
            text = ((directory or config.state_dir()) / config.SDK_TOKEN_FILE).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return plain_token(directory)
        if not text.startswith(PREFIX):
            return plain_token(directory)
        try:
            token = unprotect(text[len(PREFIX):]).strip()
        except OSError:
            raise ValueError("the saved SDK token cannot be opened by this Windows account; enter it again") from None
        if not config._SDK_TOKEN.fullmatch(token):
            raise ValueError("the SDK token is not valid; copy it again from gadgets.muse.ai")
        return token

    def waiting(directory: Path | None) -> dict | None:
        """Las claves renovadas que siguen sin poder guardarse. Si el archivo cambió desde entonces, ya no valen."""
        path = (directory or config.state_dir()) / config.PAIRING_FILE
        with _lock:
            held = _waiting.get(str(path))
            if held is None:
                return None
            data, stamp = held
            if _stamp(path) != stamp:       # se vinculó otra vez o se desvinculó
                del _waiting[str(path)]
                return None
            try:
                plain_save(config.PAIRING_FILE, {FIELD: protect(json.dumps(data))}, directory)
            except OSError:
                return dict(data)
            del _waiting[str(path)]
            log.info("credentials: the renewed pairing is now saved, encrypted")
            return dict(data)

    def load_json(name: str, directory: Path | None = None) -> dict | None:
        if name == config.PAIRING_FILE:
            held = waiting(directory)
            if held is not None:
                return held
        saved = plain_load(name, directory)
        if name != config.PAIRING_FILE or not isinstance(saved, dict) or not isinstance(saved.get(FIELD), str):
            return saved
        try:
            opened = json.loads(unprotect(saved[FIELD]))
        except (OSError, ValueError):
            log.warning("credentials: the saved pairing cannot be opened by this Windows account")
            return None
        return opened if isinstance(opened, dict) else None

    def save_json(name: str, data: dict, directory: Path | None = None) -> None:
        if name != config.PAIRING_FILE:
            plain_save(name, data, directory)
            return
        path = (directory or config.state_dir()) / name
        with _lock:
            try:
                sealed = {FIELD: protect(json.dumps(data))}
            except OSError as exc:
                log.warning("credentials: Windows could not encrypt the pairing (%s); kept in memory, not saved",
                            exc.errno)
                _waiting[str(path)] = (dict(data), _stamp(path))
                return
            plain_save(name, sealed, directory)
            _waiting.pop(str(path), None)

    config.sdk_token, config.load_json, config.save_json = sdk_token, load_json, save_json


def take_in(config, directory: Path, before: bytes | None) -> bool:
    """Las claves que acaba de traer la vinculación: cifradas, o borradas si no se pudo. Nunca lanza.

    ``before`` es lo que había en el archivo antes de vincular (``read_pairing``): si sigue igual no hay
    nada nuevo, y lo que ya tuviera el dueño no se borra. Devuelve ``False`` si hubo que borrar las nuevas.
    """
    path = directory / config.PAIRING_FILE
    try:
        seal(config, directory)
        now = read_pairing(config, directory)
        if now is None or now == before:
            return True
        try:
            saved = json.loads(now)
            if isinstance(saved, dict) and isinstance(saved.get(FIELD), str):
                return True
        except ValueError:
            pass            # a medio copiar: tampoco sirve
        log.warning("credentials: the new pairing could not be encrypted; it is deleted")
    except Exception as exc:        # noqa: BLE001 - pase lo que pase, en claro no se quedan
        log.warning("credentials: could not check the new pairing (%s)", type(exc).__name__)
        if read_pairing(config, directory) in (None, before):
            return True
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.error("credentials: the new pairing is not encrypted and could not be deleted: %s", type(exc).__name__)
    return False


def read_pairing(config, directory: Path) -> bytes | None:
    try:
        return (directory / config.PAIRING_FILE).read_bytes()
    except OSError:
        return None


def seal(config, directory: Path | None = None) -> list[str]:
    """Cifra lo que siga en claro. Devuelve qué archivos cambió. Nunca lanza."""
    directory = directory or config.state_dir()
    done: list[str] = []
    if not directory.is_dir():
        return done
    try:
        with config.owner_lock(directory):      # el servicio guarda aquí las claves cuando rotan
            path = directory / config.SDK_TOKEN_FILE
            text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
            if config._SDK_TOKEN.fullmatch(text):
                sealed = token_text(text)
                if sealed.startswith(PREFIX) and unprotect(sealed[len(PREFIX):].strip()) == text:
                    partial = path.with_name(path.name + ".new")
                    partial.write_text(sealed, encoding="utf-8")
                    os.replace(partial, path)
                    done.append(path.name)
            path = directory / config.PAIRING_FILE
            saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
            if isinstance(saved, dict) and FIELD not in saved and unprotect(protect(json.dumps(saved))):
                config.save_json(config.PAIRING_FILE, saved, directory)
                done.append(path.name)
    except (OSError, ValueError) as exc:
        log.warning("credentials: could not encrypt what was saved: %s", type(exc).__name__)
    if done:
        log.info("credentials: now encrypted with Windows: %s", ", ".join(done))
    return done
