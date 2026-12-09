"""Periférico GATT de Windows para el emparejado de Muse.

Equivale a ``musegadget.ble_server`` (BlueZ) con la API GATT de Windows
(``GattServiceProvider``). Anuncia el servicio de configuración y expone dos
características: RX (el móvil escribe comandos) y TX (el PC notifica
respuestas). ``run`` bloquea el hilo que lo llama; ``send_packets`` se llama
desde otro hilo porque espacia las notificaciones.

Diferencias con Linux que no se pueden evitar desde aquí:

- Windows anuncia el nombre de la radio Bluetooth del equipo, no uno elegido
  por la app. Ver ``musewin.bt_name``.
- Windows no deja añadir datos de fabricante a este anuncio.
- No hay una API para cortar la conexión del móvil desde el periférico;
  ``disconnect`` solo suelta la referencia al dispositivo.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from typing import Callable

from winrt.windows.devices.bluetooth import BluetoothAdapter, BluetoothError, BluetoothLEDevice
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristicProperties,
    GattLocalCharacteristicParameters,
    GattProtectionLevel,
    GattServiceProvider,
    GattServiceProviderAdvertisementStatus,
    GattServiceProviderAdvertisingParameters,
    GattWriteOption,
)
from winrt.windows.storage.streams import DataWriter

from musegadget.ble_framing import CHUNK_STAGGER_S, MAX_PACKET_BYTES

log = logging.getLogger(__name__)

SERVICE_UUID = "7fdd3d1c-38ea-46cf-8b46-314ecf5f240c"
RX_UUID = "4d593029-28a2-4a6e-a1f0-3c2d5e8f9b01"
TX_UUID = "d75dc4ca-7b2b-4e9c-8f0a-1d2e3f4a5b6c"

# Windows aborta un anuncio en el que no caben a la vez el nombre de 16
# caracteres y un UUID de 128 bits (31 bytes en total), y no usa la respuesta
# de escaneo para repartirlos. Por eso el nombre se anuncia con un segundo
# servicio de UUID corto, y el de Muse se publica sin hacerlo visible.
NAME_SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
NAME_CHARACTERISTIC_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"

# Hasta conocer el MTU negociado se asume uno que admite paquetes de 160
# bytes, como hace el SDK de Linux.
_ASSUMED_MTU = MAX_PACKET_BYTES + 3
_NOTIFY_TIMEOUT_S = 5.0
_ABORT_GRACE_S = 4.0

# Por qué se cerró el último servidor antes de tiempo, o None.
last_failure: str | None = None

# Quien muestra el progreso del emparejado recibe aquí "advertising", "aborted",
# "connected" y "disconnected". Se llama desde hilos de Windows: debe ser breve.
on_event: Callable[[str], None] | None = None

# El servidor que está anunciando ahora, para poder cancelarlo desde fuera.
current: "BleServer | None" = None


def cancel() -> bool:
    """Cierra la configuración abierta, si la hay."""
    server = current
    if server is None:
        return False
    server.stop()
    return True


def _emit(name: str) -> None:
    listener = on_event
    if listener is None:
        return
    try:
        listener(name)
    except Exception:
        log.exception("pairing listener failed")


async def advertising_status(seconds: float = 3.0) -> str:
    """Anuncia el servicio unos segundos y devuelve el estado que da Windows.

    ``STARTED`` es el único que significa que el móvil puede ver el equipo.
    """
    adapter = await BluetoothAdapter.get_default_async()
    if adapter is None:
        return "NO_ADAPTER"
    if not adapter.is_peripheral_role_supported:
        return "NO_PERIPHERAL_ROLE"
    try:
        muse = await _provider(SERVICE_UUID)
        provider = await _name_provider()
    except RuntimeError as err:
        return str(err)
    _start(muse, discoverable=False)
    _start(provider, discoverable=True)
    try:
        # ABORTED puede ser pasajero justo al arrancar: se espera a STARTED.
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            if provider.advertisement_status == GattServiceProviderAdvertisementStatus.STARTED:
                break
        return provider.advertisement_status.name
    finally:
        provider.stop_advertising()
        muse.stop_advertising()


async def _provider(service_uuid: str):
    created = await GattServiceProvider.create_async(uuid.UUID(service_uuid))
    if created.error != BluetoothError.SUCCESS:
        raise RuntimeError(f"GATT service registration failed: {created.error.name}")
    return created.service_provider


async def _name_provider():
    """El servicio de UUID corto cuyo anuncio lleva el nombre del equipo."""
    provider = await _provider(NAME_SERVICE_UUID)
    parameters = GattLocalCharacteristicParameters()
    parameters.characteristic_properties = GattCharacteristicProperties.READ
    parameters.read_protection_level = GattProtectionLevel.PLAIN
    parameters.static_value = _to_buffer(b"muse")
    created = await provider.service.create_characteristic_async(
        uuid.UUID(NAME_CHARACTERISTIC_UUID), parameters)
    if created.error != BluetoothError.SUCCESS:
        raise RuntimeError(f"GATT characteristic registration failed: {created.error.name}")
    return provider


def _start(provider, *, discoverable: bool) -> None:
    parameters = GattServiceProviderAdvertisingParameters()
    parameters.is_connectable = True
    parameters.is_discoverable = discoverable
    provider.start_advertising_with_parameters(parameters)


def _to_buffer(data: bytes):
    writer = DataWriter()
    try:
        writer.write_bytes(data)
    except TypeError:
        writer.write_bytes(list(data))
    return writer.detach_buffer()


def _to_bytes(buffer) -> bytes:
    return bytes(buffer) if buffer is not None else b""


class BleServer:
    """Implementa el ``Transport`` del emparejado mientras la configuración está abierta."""

    def __init__(
        self,
        local_name: str,
        on_write: Callable[[bytes], None],
        on_disconnect: Callable[[], None],
    ) -> None:
        self._local_name = local_name
        self._on_write = on_write
        self._on_disconnect = on_disconnect
        self._mtu = _ASSUMED_MTU
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._stop_requested = False
        self._tx = None
        self._last_value = b""
        self._session = None
        self._subscribed = False

    # -- Transport --------------------------------------------------------------

    def mtu(self) -> int:
        with self._lock:
            return self._mtu

    def send_packets(self, packets: list[bytes]) -> None:
        for i, packet in enumerate(packets):
            if i:
                time.sleep(CHUNK_STAGGER_S)
            loop = self._loop
            if loop is None or loop.is_closed():
                return
            future = asyncio.run_coroutine_threadsafe(self._notify(packet), loop)
            try:
                future.result(timeout=_NOTIFY_TIMEOUT_S)
            except Exception as err:  # el emparejado sigue; la app reintenta
                log.warning("notification failed: %s", type(err).__name__)

    def disconnect(self, delay: float) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(
            loop.call_later, delay, lambda: asyncio.ensure_future(self._disconnect_now())
        )

    # -- Lifecycle --------------------------------------------------------------

    def run(self) -> None:
        """Anuncia y atiende hasta :meth:`stop`. Bloquea."""
        asyncio.run(self._serve())

    def stop(self) -> None:
        with self._lock:
            self._stop_requested = True
            loop, stop = self._loop, self._stop
        if loop is not None and stop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(stop.set)

    # -- Internals (event loop) -------------------------------------------------

    async def _serve(self) -> None:
        stop = asyncio.Event()
        with self._lock:
            self._loop = asyncio.get_running_loop()
            self._stop = stop
            if self._stop_requested:
                stop.set()
        global current
        current = self

        adapter = await BluetoothAdapter.get_default_async()
        if adapter is None:
            raise RuntimeError("no Bluetooth adapter found")
        if not adapter.is_peripheral_role_supported:
            raise RuntimeError("this Bluetooth adapter can't act as a peripheral")

        provider = await _provider(SERVICE_UUID)
        name_provider = await _name_provider()

        rx = await self._characteristic(
            provider, RX_UUID,
            GattCharacteristicProperties.WRITE | GattCharacteristicProperties.WRITE_WITHOUT_RESPONSE,
        )
        self._tx = await self._characteristic(
            provider, TX_UUID,
            GattCharacteristicProperties.READ | GattCharacteristicProperties.NOTIFY,
        )

        writes: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def on_write_requested(_sender, args) -> None:
            # El aplazamiento se pide en el hilo del evento; el resto, en orden, en el bucle.
            loop.call_soon_threadsafe(writes.put_nowait, (args, args.get_deferral()))

        def on_read_requested(_sender, args) -> None:
            asyncio.run_coroutine_threadsafe(self._handle_read(args, args.get_deferral()), loop)

        def on_subscribers_changed(sender, _args) -> None:
            loop.call_soon_threadsafe(self._subscribers_changed, list(sender.subscribed_clients))

        tokens = (
            (rx.remove_write_requested, rx.add_write_requested(on_write_requested)),
            (self._tx.remove_read_requested, self._tx.add_read_requested(on_read_requested)),
            (self._tx.remove_subscribed_clients_changed,
             self._tx.add_subscribed_clients_changed(on_subscribers_changed)),
        )
        writer = asyncio.ensure_future(self._handle_writes(writes))

        def on_status_changed(sender, _args) -> None:
            status = sender.advertisement_status
            log.info("advertising status: %s", status.name)
            if status == GattServiceProviderAdvertisementStatus.STARTED:
                _emit("advertising")
            if status == GattServiceProviderAdvertisementStatus.ABORTED:
                # Windows suele emitir ABORTED y enseguida STARTED; solo es un
                # fallo si sigue abortado pasado un margen.
                loop.call_soon_threadsafe(loop.call_later, _ABORT_GRACE_S, check_aborted)

        def check_aborted() -> None:
            if name_provider.advertisement_status != GattServiceProviderAdvertisementStatus.ABORTED:
                return
            # El adaptador rechazó el anuncio: el móvil no verá nada, así que
            # no tiene sentido dejar la configuración abierta.
            global last_failure
            last_failure = "advertising_aborted"
            log.error("advertising stayed aborted")
            _emit("aborted")
            self.stop()

        tokens += ((name_provider.remove_advertisement_status_changed,
                    name_provider.add_advertisement_status_changed(on_status_changed)),)

        _start(provider, discoverable=False)
        _start(name_provider, discoverable=True)
        log.info("GATT services registered; advertising (expected name %s)", self._local_name)
        try:
            await stop.wait()
        finally:
            writer.cancel()
            for started in (name_provider, provider):
                try:
                    started.stop_advertising()
                except OSError as err:
                    log.warning("could not stop advertising: %s", err)
            for remove, token in tokens:
                try:
                    remove(token)
                except OSError:
                    pass
            with self._lock:
                self._loop = None
            current = None

    @staticmethod
    async def _characteristic(provider, characteristic_uuid: str, properties):
        parameters = GattLocalCharacteristicParameters()
        parameters.characteristic_properties = properties
        parameters.read_protection_level = GattProtectionLevel.PLAIN
        parameters.write_protection_level = GattProtectionLevel.PLAIN
        created = await provider.service.create_characteristic_async(
            uuid.UUID(characteristic_uuid), parameters)
        if created.error != BluetoothError.SUCCESS:
            raise RuntimeError(f"GATT characteristic registration failed: {created.error.name}")
        return created.characteristic

    async def _handle_writes(self, writes: asyncio.Queue) -> None:
        # Una escritura cada vez: los trozos de un mensaje deben llegar en orden.
        while True:
            args, deferral = await writes.get()
            try:
                request = await args.get_request_async()
                if request is None:
                    continue
                self._note_session(args.session)
                data = _to_bytes(request.value)
                if request.option == GattWriteOption.WRITE_WITH_RESPONSE:
                    request.respond()
                self._on_write(data)
            except Exception:
                log.exception("write request failed")
            finally:
                deferral.complete()

    async def _handle_read(self, args, deferral) -> None:
        try:
            request = await args.get_request_async()
            if request is not None:
                request.respond_with_value(_to_buffer(self._last_value))
        except Exception:
            log.exception("read request failed")
        finally:
            deferral.complete()

    async def _notify(self, packet: bytes) -> None:
        self._last_value = packet
        tx = self._tx
        if tx is None or not list(tx.subscribed_clients):
            return
        await tx.notify_value_async(_to_buffer(packet))

    def _note_session(self, session) -> None:
        if session is None:
            return
        try:
            mtu = int(session.max_pdu_size)
        except (AttributeError, OSError, TypeError, ValueError):
            return
        with self._lock:
            self._session = session
            if mtu > 0 and mtu != self._mtu:
                self._mtu = mtu
                log.info("ATT MTU %d", mtu)

    def _subscribers_changed(self, clients: list) -> None:
        if clients:
            log.info("client subscribed to %s", TX_UUID)
            self._subscribed = True
            _emit("connected")
            self._note_session(clients[0].session)
            return
        if not self._subscribed:
            return
        # Windows no avisa de la desconexión al periférico; perder al único
        # suscriptor es la señal de que el móvil se fue.
        log.info("client unsubscribed or disconnected")
        self._subscribed = False
        _emit("disconnected")
        with self._lock:
            self._session = None
            self._mtu = _ASSUMED_MTU
        self._on_disconnect()

    async def _disconnect_now(self) -> None:
        with self._lock:
            session = self._session
        if session is None:
            return
        try:
            device = await BluetoothLEDevice.from_id_async(session.device_id.id)
            if device is not None:
                device.close()
        except Exception as err:
            log.warning("disconnect failed: %s", type(err).__name__)
