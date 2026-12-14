"""Primera configuración desde la app: el token SDK y el estado del dispositivo.

El token es una credencial del usuario. Llega de la app por la tubería del
motor, se guarda en la carpeta de estado y no se escribe en ningún registro ni
se devuelve: lo único que sale de aquí es si hay uno guardado.
"""

from __future__ import annotations

import logging
import os

from musegadget import config

from musewin import bt_name, secret_store

log = logging.getLogger(__name__)

NOT_A_TOKEN = "not_a_token"
NOT_SAVED = "not_saved"
NO_ENCRYPTION = "no_encryption"


def token_problem() -> str | None:
    """``None`` si hay un token guardado y con buen formato; si no, qué le pasa."""
    try:
        return None if config.sdk_token() else "missing"
    except ValueError:
        return NOT_A_TOKEN


def state(identity) -> dict:
    """Lo que la app necesita para saber qué pasos faltan."""
    return {
        "event": "setup",
        "has_token": token_problem() is None,
        "paired": config.load_json(config.PAIRING_FILE) is not None,
        "node_id": identity.node_id,
        "ble_name": identity.ble_name,
        "advertised_name": bt_name.advertised_name(),
    }


def save_token(token: object) -> str | None:
    """Guarda el token SDK. Devuelve ``None`` si quedó guardado, o el motivo si no."""
    if not isinstance(token, str):
        return NOT_A_TOKEN
    token = token.strip()
    pattern = getattr(config, "_SDK_TOKEN", None)
    if not token or len(token) > 512 or (pattern is not None and not pattern.fullmatch(token)):
        return NOT_A_TOKEN
    directory = config.state_dir()
    target = directory / config.SDK_TOKEN_FILE
    partial = target.with_name(target.name + ".new")
    try:
        text = secret_store.token_text(token)
    except OSError as exc:
        log.warning("the SDK token was not saved: Windows could not encrypt it (%s)", exc.errno)
        return NO_ENCRYPTION
    try:
        config._make_dir(directory)
        partial.write_text(text, encoding="utf-8")
        os.replace(partial, target)
    except OSError as exc:
        log.warning("could not save the SDK token: %s", type(exc).__name__)
        try:
            partial.unlink()
        except OSError:
            pass
        return NOT_SAVED
    log.info("SDK token saved (%s)", config.sdk_token_fingerprint(token))
    return None
