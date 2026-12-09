"""Motor de Muse para Windows.

Reutiliza el Linux Device SDK oficial (``vendor/muse-gadget-sdk``) sin
modificarlo y sustituye solo las piezas que dependen de Linux. Importar este
paquete instala esas sustituciones; hazlo antes de importar ``musegadget``.
"""

from musewin import _bootstrap

_bootstrap.install()
