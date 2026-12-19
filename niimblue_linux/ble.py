"""Bluetooth LE transport (bleak). bleak is imported lazily so the app still starts without it."""

from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Any, Callable, Optional

from . import deps, util
from .aioloop import AsyncLoop
from .util import BleDeviceInfo, TransportError

CONNECT_TIMEOUT = 20.0


def _import_bleak() -> Any:
    try:
        import bleak
    except ImportError as e:
        raise TransportError(f"Bluetooth LE needs the 'bleak' package. {deps.install_hint('bleak')}") from e
    return bleak


async def scan_devices(timeout: float = 5.0) -> list[BleDeviceInfo]:
    """Scan for ``timeout`` seconds and return every advertising device."""
    bleak = _import_bleak()
    try:
        found = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
    except Exception as e:  # BleakError: adapter missing / powered off / no DBus permissions
        raise TransportError(f"Bluetooth scan failed: {e}") from e
    result: list[BleDeviceInfo] = []
    for address, (device, adv) in found.items():
        name = (getattr(adv, "local_name", None) or getattr(device, "name", None) or "").strip()
        result.append(
            BleDeviceInfo(
                address=address,
                name=name,
                rssi=getattr(adv, "rssi", None),
                service_uuids=tuple(getattr(adv, "service_uuids", None) or ()),
                device=device,
            )
        )
    return result


class BleTransport:
    """One BLE connection. Create a new instance per connect; all I/O runs on the asyncio thread."""

    kind = "ble"

    def __init__(
        self,
        loop: AsyncLoop,
        on_rx: Callable[[bytes], None],
        on_lost: Callable[[str], None],
    ) -> None:
        self._loop = loop
        self._on_rx = on_rx
        self._on_lost = on_lost
        self._client: Any = None
        self._char: Any = None
        self._chunk = util.MIN_BLE_CHUNK
        self._closing = False
        self._write_lock: Optional[asyncio.Lock] = None

    # ----- public (thread-safe, return concurrent futures)

    def connect(self, target: BleDeviceInfo) -> "concurrent.futures.Future[dict]":
        return self._loop.submit(self._connect(target))

    def write(self, data: bytes) -> "concurrent.futures.Future[None]":
        return self._loop.submit(self._write(data))

    def disconnect(self) -> "concurrent.futures.Future[None]":
        self._closing = True
        return self._loop.submit(self._disconnect())

    # ----- coroutines (asyncio thread)

    async def _connect(self, target: BleDeviceInfo) -> dict:
        bleak = _import_bleak()
        self._write_lock = asyncio.Lock()
        client = bleak.BleakClient(
            target.device if target.device is not None else target.address,
            disconnected_callback=self._bleak_disconnected,
            timeout=CONNECT_TIMEOUT,
        )
        try:
            if self._closing:
                raise TransportError("Connection cancelled", "cancelled")
            await client.connect()
            char = self._find_characteristic(client)
            await client.start_notify(char, self._notify)
            if self._closing:
                raise TransportError("Connection cancelled", "cancelled")
        except BaseException as e:
            await self._quiet_disconnect(client)
            if isinstance(e, (TransportError, asyncio.CancelledError)):
                raise
            raise TransportError(f"Bluetooth connect failed: {e}") from e
        self._client = client
        self._char = char
        try:
            self._chunk = util.chunk_size_for_mtu(getattr(client, "mtu_size", None))
        except Exception:  # noqa: BLE001 - mtu_size is backend specific
            self._chunk = util.MIN_BLE_CHUNK
        return {"name": target.name or target.address, "address": target.address}

    def _find_characteristic(self, client: Any) -> Any:
        lookup: dict[tuple[str, str], Any] = {}
        described: list[tuple[str, list[tuple[str, list[str]]]]] = []
        for service in client.services:
            chars = []
            for ch in service.characteristics:
                lookup[(service.uuid.lower(), ch.uuid.lower())] = ch
                chars.append((ch.uuid, list(ch.properties)))
            described.append((service.uuid, chars))
        picked = util.pick_characteristic(described)
        if picked is None:
            raise TransportError("No suitable NIIMBOT data characteristic found on this device.")
        return lookup[picked]

    def _notify(self, _sender: Any, data: bytearray) -> None:
        self._on_rx(bytes(data))

    def _bleak_disconnected(self, _client: Any) -> None:
        was_open = self._client is not None
        self._client = None
        if was_open and not self._closing:
            self._on_lost("Bluetooth link lost")

    async def _write(self, data: bytes) -> None:
        lock = self._write_lock
        if lock is None:
            raise TransportError("Not connected")
        async with lock:
            client = self._client
            if client is None:
                raise TransportError("Not connected")
            try:
                for chunk in util.chunk_bytes(data, self._chunk):
                    await client.write_gatt_char(self._char, chunk, response=False)
            except TransportError:
                raise
            except Exception as e:  # noqa: BLE001
                raise TransportError(f"Bluetooth write failed: {e}") from e

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await self._quiet_disconnect(client)

    @staticmethod
    async def _quiet_disconnect(client: Any) -> None:
        try:
            await asyncio.wait_for(client.disconnect(), 5)
        except Exception:  # noqa: BLE001 - already gone / BlueZ hiccup
            pass
