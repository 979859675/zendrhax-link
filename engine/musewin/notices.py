"""Cómo se redacta lo que el PC le escribe a Muse por su cuenta.

Ese mensaje tiene dos lectores. Sale en el chat, así que el dueño lo ve: por
eso empieza con una frase corta, en el idioma de la app, con el dato exacto y
sin identificadores. Y lo lee Muse, que es quien responde: por eso sigue un
bloque entre corchetes que le dice que el mensaje es automático (no lo escribió
el dueño), qué puede hacer y qué no, y cómo contárselo al dueño.

Lo que no cambia con el idioma: los hechos. ``Fact`` es el texto en inglés de
siempre (el que va a los registros y a las pruebas) con su clave y sus datos,
para poder decirlo también en español.
"""

from __future__ import annotations

import ast
import ctypes
import json
import re
import time
from pathlib import Path

SPANISH, ENGLISH = "es", "en"
SETTINGS = "app-settings.json"      # lo escribe la app; aquí solo se lee el idioma
MAX_VALUE_CHARS = 120


class Fact(str):
    """Un hecho que el PC notó: su texto en inglés, y con qué clave y datos decirlo en otro idioma."""

    key: str
    args: dict

    def __new__(cls, text: str, key: str, **args) -> "Fact":
        fact = super().__new__(cls, text)
        fact.key, fact.args = key, args
        return fact


def language(data_dir: Path | None) -> str:
    """El idioma que el dueño eligió en la app o, si no eligió, el de Windows."""
    if data_dir is not None:
        try:
            chosen = json.loads((Path(data_dir) / SETTINGS).read_text(encoding="utf-8-sig")).get("language")
        except (OSError, ValueError, AttributeError):
            chosen = None
        if chosen in (SPANISH, ENGLISH):
            return chosen
    try:
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    except (AttributeError, OSError):
        return ENGLISH
    return SPANISH if primary == 0x0A else ENGLISH


def clean(value: object, limit: int = MAX_VALUE_CHARS) -> str:
    """Un nombre que viene de fuera (un archivo, un programa, una nota), en una línea y sin corchetes.

    Va dentro de un mensaje que Muse lee: no debe poder cerrar el bloque de instrucciones ni abrir otro.
    """
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).replace("[", "(").replace("]", ")").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def number(value: float, digits: int, lang: str) -> str:
    text = f"{value:.{digits}f}"
    return text.replace(".", ",") if lang == SPANISH else text


def size(count: int, lang: str) -> str:
    if count >= 1024 ** 3:
        return number(count / 1024 ** 3, 1, lang) + " GB"
    if count >= 1024 ** 2:
        return f"{count / 1024 ** 2:.0f} MB"
    return f"{max(1, round(count / 1024))} KB"


def span(seconds: float, lang: str) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes >= 120:
        return f"{round(minutes / 60)} horas" if lang == SPANISH else f"{round(minutes / 60)} hours"
    if lang == SPANISH:
        return f"{minutes} minuto{'s' if minutes != 1 else ''}"
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def clock(when: object, lang: str) -> str:
    """«19:05» con reloj de 12 horas, como lo enseña la app: «7:05 p. m.» o «7:05 PM»."""
    found = re.fullmatch(r"(\d{1,2}):(\d{2})", str(when))
    if not found or int(found.group(1)) > 23:
        return clean(when)
    hour, minute = int(found.group(1)), found.group(2)
    half = ("a. m.", "p. m.") if lang == SPANISH else ("AM", "PM")
    return f"{hour % 12 or 12}:{minute} {half[hour >= 12]}"


def _result(text: object, lang: str) -> str:
    """Cómo acabó lo que corría en una terminal, entre paréntesis, o nada."""
    found = clean(text or "")
    if not found:
        return ""
    if lang == SPANISH:
        found = re.sub(r"^exit code (-?\d+)$", r"código de salida \1", found)
    return f" ({found})"


def _times(count: object, lang: str) -> str:
    if not isinstance(count, int) or count < 2:
        return ""
    return f" ({count} veces)" if lang == SPANISH else f" ({count} times)"


def _late(seconds: object, lang: str) -> str:
    if not isinstance(seconds, (int, float)) or seconds <= 300:
        return ""
    if lang == SPANISH:
        return f"; llega {span(seconds, lang)} tarde porque el PC o la app estaban apagados"
    return f"; this comes {span(seconds, lang)} late because the PC or the app was off"


def _names(args: dict, lang: str) -> str:
    listed = ", ".join(f"«{clean(name)}»" if lang == SPANISH else f'"{clean(name)}"' for name in args.get("names", []))
    more = args.get("more") or 0
    if more:
        listed += f" y {more} más" if lang == SPANISH else f" and {more} more"
    return listed


# Cada hecho, dicho para una persona. Empieza en minúscula: va detrás de «Aviso de tu PC: ».
_SAY = {
    SPANISH: {
        "disk_low": lambda a, l: f"al disco {clean(a['letter'])}: le quedan {number(a['free'], 1, l)} GB libres de "
                                 f"{number(a['total'], 0, l)} GB",
        "crashed": lambda a, l: f"el programa «{clean(a['program'])}» se cerró por un error{_times(a.get('count'), l)}",
        "hung": lambda a, l: f"el programa «{clean(a['program'])}» dejó de responder{_times(a.get('count'), l)}",
        "downloaded": lambda a, l: f"terminó de descargarse «{clean(a['name'])}» ({size(a['size'], l)})",
        "restart": lambda a, l: f"el PC necesita reiniciarse para terminar una actualización (lo pide {clean(a['who'])})",
        "time": lambda a, l: f"es la hora del recordatorio de las {clock(a['when'], l)}{_late(a.get('late'), l)}",
        "session_done": lambda a, l: f"terminó el comando de la terminal «{clean(a['target'])}»{_result(a.get('result'), l)}",
        "session_ended": lambda a, l: f"lo que corría en la terminal «{clean(a['target'])}» terminó{_result(a.get('result'), l)}",
        "closed": lambda a, l: f"el programa «{clean(a['target'])}» ya no está abierto",
        "file_deleted": lambda a, l: f"se borró {clean(a['target'])}",
        "file_appeared": lambda a, l: f"apareció {clean(a['target'])}",
        "file_new": lambda a, l: f"hay archivos nuevos en {clean(a['target'])}: {_names(a, l)}",
        "file_changed": lambda a, l: f"cambió {clean(a['target'])}",
        "battery": lambda a, l: f"la batería está al {a['level']} % y el PC no está enchufado",
        "disk_free": lambda a, l: f"al disco {clean(a['target'])}: le quedan {number(a['free'], 1, l)} GB libres",
        "away": lambda a, l: f"nadie usa el PC desde hace {span(a['idle'], l)}",
        "back": lambda a, l: f"el PC vuelve a usarse después de unos {span(a['away'], l)} sin actividad",
        "update": lambda a, l: f"hay una versión nueva de Zendrhax Link, la {clean(a['available'])} "
                               f"(instalada: {clean(a['installed'])})",
    },
    ENGLISH: {
        "disk_low": lambda a, l: f"drive {clean(a['letter'])}: has {number(a['free'], 1, l)} GB free of "
                                 f"{number(a['total'], 0, l)} GB",
        "crashed": lambda a, l: f"the program \"{clean(a['program'])}\" crashed{_times(a.get('count'), l)}",
        "hung": lambda a, l: f"the program \"{clean(a['program'])}\" stopped responding{_times(a.get('count'), l)}",
        "downloaded": lambda a, l: f"\"{clean(a['name'])}\" finished downloading ({size(a['size'], l)})",
        "restart": lambda a, l: f"the PC needs a restart to finish an update ({clean(a['who'])} asks for it)",
        "time": lambda a, l: f"it is time for the {clock(a['when'], l)} reminder{_late(a.get('late'), l)}",
        "session_done": lambda a, l: f"the command in the terminal \"{clean(a['target'])}\" finished{_result(a.get('result'), l)}",
        "session_ended": lambda a, l: f"what ran in the terminal \"{clean(a['target'])}\" ended{_result(a.get('result'), l)}",
        "closed": lambda a, l: f"the program \"{clean(a['target'])}\" is no longer running",
        "file_deleted": lambda a, l: f"{clean(a['target'])} was deleted",
        "file_appeared": lambda a, l: f"{clean(a['target'])} appeared",
        "file_new": lambda a, l: f"there are new files in {clean(a['target'])}: {_names(a, l)}",
        "file_changed": lambda a, l: f"{clean(a['target'])} changed",
        "battery": lambda a, l: f"the battery is at {a['level']}% and the PC is not plugged in",
        "disk_free": lambda a, l: f"drive {clean(a['target'])}: has {number(a['free'], 1, l)} GB free",
        "away": lambda a, l: f"nobody has used the PC for {span(a['idle'], l)}",
        "back": lambda a, l: f"the PC is in use again after about {span(a['away'], l)} without activity",
        "update": lambda a, l: f"a new version of Zendrhax Link is available: {clean(a['available'])} "
                               f"(installed: {clean(a['installed'])})",
    },
}

_TEXT = {
    SPANISH: {
        "head": "Aviso de tu PC «{pc}»",
        "more": "y {more} más parecidos",
        "auto": "Mensaje automático del PC para Muse; el dueño no lo escribió.",
        "tell": "en una o dos frases, en su idioma y con los datos exactos, sin repetir este mensaje",
        "owner_decides": (
            "Las decisiones las toma el dueño: puedes investigar, pero solo leyendo; no cierres, pares, borres, "
            "muevas, instales ni cambies nada por este aviso. Cuéntaselo {tell}; di qué sugieres y, si tu chat "
            "puede mostrar opciones para tocar, ofrécele dos o tres salidas concretas. Después espera su respuesta."),
        "may_act": (
            "El dueño te deja ocuparte de esto como veas, dentro de lo que este PC te permite. Después cuéntale "
            "{tell}, qué pasó y qué hiciste."),
        "asked": "Tú pediste este aviso (muse-watch {id}).",
        "note": "Tu nota: {note}",
        "keeps": "Sigue vigilando; `muse-watch cancel {id}` lo para.",
        "with_note": (
            "Haz lo que dice tu nota y cuéntaselo al dueño {tell}; si hay algo que decidir, ofrécele opciones "
            "para tocar si tu chat las tiene."),
        "without_note": (
            "Cuéntaselo al dueño {tell}; si hay algo que decidir, ofrécele opciones para tocar si tu chat las tiene."),
        "update": (
            "Solo el dueño puede instalarla: en la app del PC, en Configuración › Actualizaciones; tarda cerca de "
            "un minuto y el PC se desconecta de ti mientras tanto. Tú no puedes instalarla ni debes intentarlo de "
            "ningún modo. Díselo una sola vez, en una o dos frases y en su idioma; si tu chat puede mostrar "
            "opciones para tocar, ofrécele que se lo recuerdes más tarde o dejarlo así. No vuelvas a sacarlo si "
            "no pregunta ni te pidió el recordatorio."),
    },
    ENGLISH: {
        "head": 'Notice from your PC "{pc}"',
        "more": "and {more} more like these",
        "auto": "Automatic message from the PC for Muse; the owner did not type it.",
        "tell": "in one or two sentences, in their language and with the exact figures, without repeating this message",
        "owner_decides": (
            "The owner makes the decisions: you may look into it, but only by reading; do not close, stop, delete, "
            "move, install or change anything because of this message. Tell them {tell}; say what you suggest and, "
            "if your chat can show options to tap, offer two or three concrete ways forward. Then wait for their "
            "answer."),
        "may_act": (
            "The owner lets you deal with this as you see fit, within what this PC allows you. Then tell them "
            "{tell}, what happened and what you did."),
        "asked": "You asked this PC for this notice (muse-watch {id}).",
        "note": "Your note: {note}",
        "keeps": "It keeps watching; `muse-watch cancel {id}` stops it.",
        "with_note": (
            "Do what your note says and tell the owner {tell}; if there is something to decide, offer options "
            "to tap if your chat has them."),
        "without_note": (
            "Tell the owner {tell}; if there is something to decide, offer options to tap if your chat has them."),
        "update": (
            "Only the owner can install it: in the app on the PC, under Settings › Updates; it takes about a minute "
            "and this PC disconnects from you meanwhile. You cannot install it and must not try, by any means. "
            "Tell them once, in one or two sentences and in their language; if your chat can show options to tap, "
            "offer to remind them later or to leave it. Don't bring it up again unless they ask or asked for the "
            "reminder."),
    },
}


def _lang(lang: object) -> str:
    return lang if lang in _SAY else ENGLISH


def sentence(fact: object, lang: str, key: str | None = None, args: dict | None = None) -> str:
    """El hecho dicho para una persona, en minúscula y sin punto. Sin clave conocida, su texto en inglés."""
    lang = _lang(lang)
    key = key if key is not None else getattr(fact, "key", None)
    args = args if args is not None else getattr(fact, "args", None)
    say = _SAY[lang].get(key) if isinstance(key, str) else None
    if say is not None and isinstance(args, dict):
        try:
            return say(args, lang)
        except (KeyError, TypeError, ValueError):
            pass
    return clean(fact)


def said(fact: object, lang: str, key: str | None = None, args: dict | None = None) -> str:
    """Lo mismo, como frase suelta: para Actividad."""
    text = sentence(fact, lang, key, args)
    return text[:1].upper() + text[1:]


def _end(text: str) -> str:
    return text if text.endswith((".", "!", "?", "…")) else text + "."


def compose(lang: str, pc_name: str, sentences: list[str], guidance: list[str], more: int = 0) -> str:
    """El mensaje entero: lo que lee el dueño y, entre corchetes, lo que es para Muse."""
    lang = _lang(lang)
    text = _TEXT[lang]
    head = text["head"].format(pc=clean(pc_name))
    if len(sentences) == 1 and not more:
        lines = [f"{head}: {_end(sentences[0])}"]
    else:
        lines = [head + ":"] + ["• " + _end(one[:1].upper() + one[1:]) for one in sentences]
        if more:
            extra = text["more"].format(more=more)
            lines.append("• " + _end(extra[:1].upper() + extra[1:]))
    lines.append("[" + " ".join([text["auto"], *guidance]) + "]")
    return "\n".join(lines)


def for_senses(lang: str, pc_name: str, sentences: list[str], more: int, may_act: bool) -> str:
    text = _TEXT[_lang(lang)]
    guidance = text["may_act" if may_act else "owner_decides"].format(tell=text["tell"])
    return compose(lang, pc_name, sentences, [guidance], more)


def for_watch(lang: str, pc_name: str, what: str, watch_id: str, note: str, repeats: bool) -> str:
    text = _TEXT[_lang(lang)]
    note = clean(note or "", 600)       # la nota es del propio Muse y es su instrucción: entera
    guidance = [text["asked"].format(id=clean(watch_id))]
    if note:
        guidance.append(_end(text["note"].format(note=note)))
    if repeats:
        guidance.append(text["keeps"].format(id=clean(watch_id)))
    guidance.append(text["with_note" if note else "without_note"].format(tell=text["tell"]))
    return compose(lang, pc_name, [what], guidance)


_SHOT = {
    SPANISH: {
        "head": "Captura de {subject} en tu PC, a las {when}",
        "screen": "la pantalla", "all": "todas las pantallas", "numbered": "la pantalla {n}",
        "window": "la ventana «{title}»",
        "auto": "Imagen enviada por el PC para Muse; el dueño no la escribió.",
        "asked": "La pediste tú con screen.capture.",
        "after": ("Es de justo después de tus pasos de screen.input. Esa ventana no se puede leer como texto, "
                  "así que el PC la mandó por su cuenta: no hacía falta pedirla."),
        "stale": ("Lo último que viste de esa ventana era demasiado antiguo para hacer clic. Esa ventana no se "
                  "puede leer como texto, así que el PC te manda cómo está ahora: no hacía falta pedirla."),
    },
    ENGLISH: {
        "head": "Screenshot of {subject} on your PC, at {when}",
        "screen": "the screen", "all": "all screens", "numbered": "screen {n}",
        "window": 'the window "{title}"',
        "auto": "Picture sent by the PC for Muse; the owner did not type this.",
        "asked": "You asked for it with screen.capture.",
        "after": ("Taken right after your screen.input steps. That window cannot be read as text, so the PC "
                  "sent this by itself: you did not need to ask for it."),
        "stale": ("What you last saw of that window was too old to click on. That window cannot be read as "
                  "text, so the PC sent how it looks now by itself: you did not need to ask for it."),
    },
}


def _subject(what: str, lang: str) -> str:
    """Lo que se fotografió («the window 'Bloc de notas'», «screen 2»…), dicho en el idioma del dueño."""
    text = _SHOT[lang]
    if what == "the screen":
        return text["screen"]
    if what == "all screens":
        return text["all"]
    numbered = re.fullmatch(r"screen (\d+)", what)
    if numbered:
        return text["numbered"].format(n=numbered.group(1))
    if what.startswith("the window "):
        title = what[len("the window "):]
        try:
            title = str(ast.literal_eval(title))        # venía entre comillas, como lo escribe Python
        except (ValueError, SyntaxError):
            pass
        return text["window"].format(title=clean(title))
    return clean(what)


def for_shot(lang: str, what: str, note: str = "", reason: str = "asked", when: float | None = None) -> str:
    """El texto que acompaña a una captura: una línea para el dueño y, entre corchetes, lo que es para Muse.

    ``reason``: ``asked`` (Muse la pidió), ``after`` (tras sus pasos) o ``stale`` (lo que veía era antiguo).
    """
    lang = _lang(lang)
    text = _SHOT[lang]
    taken = time.localtime(when)
    half = ("a. m.", "p. m.") if lang == SPANISH else ("AM", "PM")
    hour = f"{taken.tm_hour % 12 or 12}:{taken.tm_min:02d}:{taken.tm_sec:02d} {half[taken.tm_hour >= 12]}"
    guidance = [text["auto"], text[reason if reason in ("asked", "after", "stale") else "asked"]]
    note = clean(note or "", 600)
    if note:
        guidance.append(_end(_TEXT[lang]["note"].format(note=note)))
    return _end(text["head"].format(subject=_subject(what, lang), when=hour)) + "\n[" + " ".join(guidance) + "]"


def for_update(lang: str, pc_name: str, installed: str, available: str) -> str:
    what = sentence("", lang, "update", {"installed": installed, "available": available})
    return compose(lang, pc_name, [what], [_TEXT[_lang(lang)]["update"]])
