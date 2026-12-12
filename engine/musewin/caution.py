"""Lo que el PC le recuerda a Muse cuando un comando se ejecuta sin que el dueño lo vea.

Con un permiso en «sin preguntar» (o una regla de «permitir siempre»), nadie
mira el comando antes de que corra: el único filtro es Muse. Esto no frena ni
pregunta nada; añade una nota al resultado:

- la primera vez que ocurre desde que arrancó el motor, para que Muse mida él
  mismo las consecuencias de lo que no tiene vuelta atrás;
- cada vez que el comando parece difícil de deshacer, para que le cuente al
  dueño lo que cambió.
"""

from __future__ import annotations

import re

# Los comandos que cambian cosas en el PC.
ACTING = ("system.run", "system.admin", "file.write", "file.edit", "file.create", "file.restore", "screen.input")

ONLY_CHECK = (
    "The owner lets this run without asking, so nobody saw this command before it ran: "
    "you are the only check. Before anything that cannot be undone (deleting, overwriting, "
    "uninstalling, changing system settings, closing programs with unsaved work), weigh it "
    "yourself: is it clearly what they asked for, and is there a way back (Recycle Bin, a "
    "copy, a rename)? Prefer the reversible way and, if in doubt, ask them in the chat "
    "first. Remember this: it is said once."
)
HARD_TO_UNDO = (
    "This ran without the owner seeing it and may be hard to undo. "
    "Tell them plainly what you changed."
)

_HARD = re.compile(
    r"""(?ix)
    \b(remove-item|rm|del|erase|rmdir|rd|clear-content|clear-recyclebin)\b
    | \b(format-volume|clear-disk|remove-partition|initialize-disk|diskpart|bcdedit)\b
    | \bformat(\.com)?\s+[a-z]:
    | \bcipher\s+/w
    | \b(uninstall-\w+|remove-appxpackage|remove-windowscapability|disable-windowsoptionalfeature)\b
    | \b(winget|choco|scoop|pip|npm)\s+(uninstall|remove)\b
    | \bmsiexec\b[^|;\n]*\s/x
    | \breg(\.exe)?\s+delete\b | \bremove-itemproperty\b
    | \b(stop-computer|restart-computer|shutdown|stop-process|taskkill|stop-service)\b
    | \b(remove-localuser|remove-service|unregister-scheduledtask)\b
    | \bsc(\.exe)?\s+delete\b | \bschtasks\b[^|;\n]*\s/delete | \bnet\s+user\b[^|;\n]*\s/delete
    | \bgit\s+(reset\s+--hard|clean\s+-\w*f|push\b[^|;\n]*(--force|\s-f\b)|branch\s+-D|checkout\s+--\s|stash\s+(drop|clear))
    | \b(drop\s+(table|database)|truncate\s+table)\b
    """)


def hard_to_undo(name: str, params: dict) -> bool:
    """Si el comando parece de los que no tienen vuelta atrás. Es una pista, no un filtro."""
    if name not in ("system.run", "system.admin"):
        return False
    command = params.get("command")
    return isinstance(command, str) and _HARD.search(command) is not None


def note(name: str, params: dict, first: bool) -> str | None:
    """La nota para un comando que cambió cosas sin que el dueño lo viera, o None."""
    if name not in ACTING:
        return None
    parts = ([ONLY_CHECK] if first else []) + ([HARD_TO_UNDO] if hard_to_undo(name, params) else [])
    return " ".join(parts) or None
