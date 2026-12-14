"""Lo que parece un secreto no se guarda en el historial de Actividad.

Muse puede ejecutar un comando que lleva una contraseña o una clave (``curl -H
"Authorization: Bearer ..."``, ``$env:API_KEY = "..."``). El historial guarda una
línea por comando para que el dueño vea qué pasó; con ``hide`` esa línea se
guarda sin el valor. Y el valor que se reconoce en el comando (``secrets_in``) se
tapa también donde vuelva a salir sin nombre delante: un mensaje de error suele
repetirlo suelto.

Es un filtro de texto: reconoce formas conocidas (claves con prefijo, ``nombre =
valor`` con un nombre que suena a secreto, cabeceras, contraseñas dentro de una
dirección) y nada más. Un secreto con otra forma, que nada en el comando señale, se
guarda tal cual, y lo que
queda escrito ya no dice qué comando se ejecutó exactamente: solo qué hacía. No
toca lo que se ejecuta, ni las reglas de «permitir siempre», que guardan el
comando entero porque tienen que reconocerlo.
"""

from __future__ import annotations

import re
from typing import Iterable
from urllib.parse import quote

MARK = "•••"

# Claves que se reconocen solas, por su forma.
_KNOWN = re.compile(
    r"\b(?:mgst_[A-Za-z0-9_\-]{8,}"                          # token SDK de Muse
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_\-]{16,}"
    r"|sk-[A-Za-z0-9_\-]{16,}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|xox[abeprs]-[A-Za-z0-9\-]{10,}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}"
    r"|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{20,}"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{6,})")

_NAME = (r"pass(?:word|wd|phrase)?|pwd|secret|token|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key|"
         r"client[_\-]?secret|credential|authorization|auth[_\-]?(?:token|key)|contrase(?:ñ|n)a|clave")
_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s;&|,)"']+)"""

# nombre = valor, nombre: valor (también dentro de un nombre más largo: MI_API_KEY, db.password).
_ASSIGNED = re.compile(rf"(?i)((?:[\w.\-]*(?:{_NAME})[\w\-]*)[\"']?\s*[=:]\s*)(?!(?:bearer|basic)\s)({_VALUE})")
# --password valor, -Token valor, /p:valor queda cubierto por el anterior.
_OPTION = re.compile(rf"(?i)((?<![\w\-])-{{1,2}}[\w\-]*(?:{_NAME})[\w\-]*\s+)({_VALUE})")
_SCHEME = re.compile(r"(?i)\b((?:bearer|basic|token)\s+)([A-Za-z0-9._~+/=\-]{8,})")
_IN_URL = re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:)([^\s/@]+)(@)")
_CURL_USER = re.compile(r"((?<![\w\-])(?:-u|--user)\s+[\"']?[^\s:\"']+:)([^\s\"']+)")
_SECURE = re.compile(r"(?i)(convertto-securestring\s+(?:-string\s+)?)(\"[^\"]*\"|'[^']*'|\S+)")


# Un valor más corto, o de estos, no se busca en otros textos: taparía palabras corrientes.
_MIN_VALUE = 4
_ORDINARY = frozenset("true false null none auto basic bearer token password secret string admin root user test".split())


def secrets_in(*texts: object) -> set[str]:
    """Los valores que ``hide`` taparía en esos textos, para taparlos también donde salgan sueltos."""
    found: set[str] = set()
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        found.update(match.group(0) for match in _KNOWN.finditer(text))
        for pattern in (_SCHEME, _IN_URL, _CURL_USER, _SECURE, _ASSIGNED, _OPTION):
            found.update(match.group(2) for match in pattern.finditer(text))
    values = {value.strip("\"'").rstrip(".,;:") for value in found}
    return {value for value in values if len(value) >= _MIN_VALUE and value.lower() not in _ORDINARY
            and not value.startswith(("$", "%", "-"))}      # una variable no es el valor


def hide(text: object, values: Iterable[str] = ()) -> str:
    """El texto, con lo que parece un secreto, y esos ``values`` estén donde estén, cambiado por ``•••``. Nunca lanza."""
    if not isinstance(text, str) or not text:
        return "" if not isinstance(text, str) else text
    try:
        for value in sorted(values, key=len, reverse=True):
            for form in {value, quote(value, safe="")}:
                text = text.replace(form, MARK)
        shown = _KNOWN.sub(MARK, text)
        shown = _SCHEME.sub(lambda found: found.group(1) + MARK, shown)
        shown = _IN_URL.sub(lambda found: found.group(1) + MARK + found.group(3), shown)
        shown = _CURL_USER.sub(lambda found: found.group(1) + MARK, shown)
        shown = _SECURE.sub(lambda found: found.group(1) + MARK, shown)
        shown = _ASSIGNED.sub(lambda found: found.group(1) + MARK, shown)
        return _OPTION.sub(lambda found: found.group(1) + MARK, shown)
    except Exception:           # antes sin texto que con un secreto
        return MARK
