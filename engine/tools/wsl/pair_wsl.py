"""Empareja con la app de Muse desde WSL usando el SDK oficial sin modificar.

Windows no puede emitir el anuncio Bluetooth que la app espera, así que el
emparejado (que solo se hace una vez) se hace aquí con BlueZ. Usa la misma
identidad y el mismo token que el motor de Windows y deja ``pairing.json``
en su carpeta de estado.
"""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path

from musegadget import config
from musegadget.pair import PairOutcome, pair


def main(windows_state: Path, force: bool) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    state = config.state_dir()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    (state / config.OWNED_MARK_FILE).touch(mode=0o600)
    for name in (config.IDENTITY_FILE, config.SDK_TOKEN_FILE):
        source = windows_state / name
        if not source.is_file():
            print(f"Falta {name} en {windows_state}; ejecuta antes el motor en Windows.")
            return 1
        shutil.copyfile(source, state / name)
        (state / name).chmod(0o600)

    def on_open(window) -> None:
        print(f"Configuración abierta {window.timeout_s // 60} minutos como {window.ble_name}. "
              "En la app de Muse: Ajustes > Dispositivos > Añadir dispositivo.", flush=True)

    result = pair(on_open=on_open, force=force)
    print(f"Resultado: {result.outcome.value}", flush=True)
    if result.outcome is not PairOutcome.PAIRED:
        return 1
    shutil.copyfile(state / config.PAIRING_FILE, windows_state / config.PAIRING_FILE)
    print(f"Emparejado copiado a {windows_state}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), "--force" in sys.argv[2:]))
