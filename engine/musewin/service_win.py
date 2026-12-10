"""El servicio del SDK en Windows: sesión con Muse y comandos con aprobación.

``WindowsService`` hereda toda la conexión del SDK (reconexión, rotación de
tokens, registro del dispositivo) y cambia dos cosas: se describe como un PC
con Windows y pasa cada comando por ``Approver`` antes de ejecutarlo.

``run`` sustituye a ``musegadget.service.run_service``, que usa señales y un
socket de Unix. Con ``app=True`` el motor habla con la app de Windows que lo
lanzó (``app_link``): ella pregunta al usuario y muestra el estado.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from musegadget import __version__, config, device_guide, identity as identity_module, tls
from musegadget.executor import error
from musegadget.link_client import acknowledgement
from musegadget.service import Service

from musewin import first_setup
from musewin.app_link import AppLink
from musewin.approvals import ActivityLog, Approver, Decision, Rules, ask_with_dialog
from musewin import sessions
from musewin.executor_win import WindowsExecutor, sessions_dir
from musewin.permissions import Permissions

log = logging.getLogger(__name__)

# Los ids que empiezan por "muse-" están reservados (protocols/DEVICE.md).
MODEL_ID = "windows-pc"
MODEL_NAME = "Windows PC"
GUIDE_FILE = Path(__file__).with_name("data") / "guide.md"

_REFUSALS = {
    Decision.DENY: "the owner declined this command on the PC; do not retry it, ask them first",
    Decision.TIMEOUT: "the owner did not answer the approval dialog on the PC in time; "
                      "ask them to be at the PC and try again",
    Decision.OFF: "the owner has turned off this kind of action for Muse in the app on the PC "
                  "(Permisos); do not retry it, tell them in case they want to turn it on",
}


def windows_guide() -> str:
    return device_guide.check(GUIDE_FILE.read_text(encoding="utf-8"))


def activity_log_path() -> Path:
    return config.state_dir().parent / "activity.jsonl"


def rules_path() -> Path:
    return config.state_dir().parent / "always-allow.json"


CHAT_RETRY_S = 15
MAX_NEWS_CHARS = 400


class ChatNews:
    """De los eventos del chat, saca el texto de cada mensaje nuevo de Muse, una sola vez.

    Al suscribirse, Muse puede repetir lo último que ya dijo: lo que llega en
    los primeros segundos se da por visto y no se avisa.
    """

    QUIET_S = 3.0

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._started = now()
        self._seen: dict[str, None] = {}

    def take(self, event: dict) -> str | None:
        payload = event.get("payload")
        if not isinstance(payload, dict) or payload.get("role") == "user":
            return None
        if event.get("event") not in ("message.assistant", "delta.message_done"):
            return None
        if payload.get("display_text_ready") is False:
            return None     # el texto definitivo llega en otro evento
        text = next((payload[key] for key in ("display_text", "text", "content")
                     if isinstance(payload.get(key), str) and payload[key].strip()), None)
        if text is None:
            return None
        message_id = payload.get("message_id") or event.get("message_id") or payload.get("id")
        if not isinstance(message_id, str) or not message_id:
            return None
        if message_id in self._seen:
            return None
        self._seen[message_id] = None
        if len(self._seen) > 512:
            del self._seen[next(iter(self._seen))]
        if self._now() - self._started < self.QUIET_S:
            return None
        text = " ".join(text.split())
        return text if len(text) <= MAX_NEWS_CHARS else text[:MAX_NEWS_CHARS - 1] + "…"


@dataclass
class WindowsService(Service):
    model_id: str = MODEL_ID
    model_name: str = MODEL_NAME
    guide: str | None = field(default_factory=windows_guide)
    # Sin quien apruebe, nada se ejecuta.
    approver: Approver | None = None
    activity: ActivityLog | None = None
    # Recibe los cambios de estado de la conexión, para mostrarlos.
    on_status: Callable[[dict], None] | None = None

    def run_command(self, name: str, params: dict, timeout_ms: int | None = None) -> dict:
        """Un comando de Muse: se pregunta primero y se anota siempre. Nunca lanza."""
        started = time.monotonic()
        decision = Decision.DENY
        try:
            if self.approver is not None:
                decision = self.approver.check(name, params)
            if decision.allowed:
                result = self.executor.run(name, params, timeout_ms)
            else:
                log.info("%s not run: %s", name, decision.value)
                result = error(_REFUSALS[decision])
        except Exception as exc:
            log.exception("%s failed", name)
            result = error(f"internal error ({type(exc).__name__})")
        if self.activity is not None:
            self.activity.record(name, params, decision, result,
                                 int((time.monotonic() - started) * 1000))
        return result

    async def serve(self, session, vm: dict, stop: asyncio.Event):
        self._status("connecting")
        announcer = asyncio.ensure_future(self._announce(session))
        loop = asyncio.get_running_loop()

        async def post_image(data: bytes, mime_type: str, message: str, chat: str | None) -> dict:
            return acknowledgement(await session.send_image(
                data, mime_type, chat, message=message, filename="screenshot.png"))

        def send_image(data: bytes, mime_type: str, message: str, chat: str | None):
            """Para ``screen.capture``, que corre en un hilo: manda la imagen por esta sesión."""
            return asyncio.run_coroutine_threadsafe(post_image(data, mime_type, message, chat), loop)

        self.executor.send_image = send_image
        # Sin app a la que avisar, no hace falta escuchar el chat.
        watcher = asyncio.ensure_future(self._watch_chat(session) if self.on_status is not None else asyncio.sleep(0))
        try:
            return await super().serve(session, vm, stop)
        finally:
            self.executor.send_image = None
            announcer.cancel()
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            self._status("disconnected")

    async def _announce(self, session) -> None:
        await session.registered.wait()
        self._status("connected")
        for _ in range(40):     # el nombre del Muse llega poco después, si llega
            if session.muse_name:
                self._status("connected", session.muse_name)
                return
            await asyncio.sleep(0.5)

    async def _watch_chat(self, session) -> None:
        """Avisa a la app de cada mensaje nuevo de Muse, para que pueda notificarlo.

        Solo escucha: no manda nada. Si Muse no deja suscribirse, se reintenta
        más tarde sin molestar a la conexión.
        """
        await session.registered.wait()
        wait = CHAT_RETRY_S
        while True:
            news = ChatNews()
            try:
                opened = asyncio.Event()
                async for event in session.subscribe_chat(opened=opened):
                    wait = CHAT_RETRY_S
                    text = news.take(event)
                    if text and self.on_status is not None:
                        self.on_status({"event": "muse_message", "text": text})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.info("chat messages: %s; trying again in %ds", type(exc).__name__, wait)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 300)

    def _status(self, state: str, muse_name: str | None = None) -> None:
        if self.on_status is not None:
            self.on_status({"event": "status", "state": state, "muse_name": muse_name})


def permissions_path() -> Path:
    return config.state_dir().parent / "permissions.json"


def _single_instance() -> object | None:
    """Un mutex con nombre: None si ya hay otro motor en marcha en esta sesión."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    handle = kernel32.CreateMutexW(None, False, r"Local\MuseWindowsEngine")
    if not handle or ctypes.get_last_error() == 183:    # ERROR_ALREADY_EXISTS
        return None
    return handle


def run(app: bool = False) -> int:
    tls.client_context()
    mutex = _single_instance()
    if mutex is None:
        print("El motor ya está en marcha en este equipo.", file=sys.stderr)
        return 1
    try:
        sdk_token = config.sdk_token()
    except ValueError as exc:
        log.warning("running without an SDK token: %s", exc)
        sdk_token = None
    executor = WindowsExecutor()
    identity = identity_module.load_or_create()
    link = AppLink() if app else None
    send = link.send if link else None
    rules = Rules(rules_path(), on_change=(lambda current: send({"event": "rules", "rules": current}))
                  if send else None)

    permissions = Permissions(
        permissions_path(),
        on_change=(lambda current: send({"event": "permissions", "permissions": current})) if send else None)

    async def main() -> None:
        service = WindowsService(
            identity=identity,
            executor=executor,
            sdk_token=sdk_token,
            approver=Approver(link.ask if link else ask_with_dialog, rules, permissions),
            activity=ActivityLog(activity_log_path(),
                                 on_record=(lambda entry: send({"event": "activity", "entry": entry}))
                                 if send else None),
            on_status=send,
        )
        log.info("commands run as %s with %s", executor.account.name, executor.shell)
        if link is not None:
            loop = asyncio.get_running_loop()

            def on_op(message: dict) -> None:
                if message.get("op") == "forget_rule":
                    rules.remove(message.get("rule"))
                elif message.get("op") == "set_permission":
                    if not permissions.set(message.get("command"), message.get("mode")):
                        # Que la app vuelva a mostrar lo que de verdad está guardado.
                        link.send({"event": "permissions", "permissions": permissions.as_dict()})
                elif message.get("op") == "set_token":
                    # Solo se responde si quedó guardado: el token no vuelve a salir de aquí.
                    problem = first_setup.save_token(message.get("token"))
                    link.send({"event": "token", "ok": problem is None, "problem": problem})
                    link.send(first_setup.state(identity))
                elif message.get("op") == "unpair":
                    config.forget_owner()
                    link.send(first_setup.state(identity))
                elif message.get("op") == "setup_state":
                    # La vinculación se hace fuera de la app: aquí solo se vuelve a mirar.
                    link.send(first_setup.state(identity))
                elif message.get("op") == "stop":
                    loop.call_soon_threadsafe(service.stop)

            link.on_op = on_op
            link.on_closed = lambda: loop.call_soon_threadsafe(service.stop)
            link.send({
                "event": "hello", "version": __version__, "node_id": identity.node_id,
                "ble_name": identity.ble_name, "shell": executor.shell,
                "paired": config.load_json(config.PAIRING_FILE) is not None,
            })
            link.send(first_setup.state(identity))
            link.send({"event": "permissions", "permissions": permissions.as_dict()})
            link.send({"event": "rules", "rules": rules.list()})
            link.start()
        await service.run()

    # Las sesiones de muse-session viven lo que vive el motor: ni heredadas ni huérfanas.
    sessions.stop_all(sessions_dir())
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    finally:
        sessions.stop_all(sessions_dir())
    return 0
