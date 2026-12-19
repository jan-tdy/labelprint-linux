"""QWebChannel bridge object (``bridge`` on the page). Contract v1 - see README / app docs.

Page API:  call(reqId, methodName, argsJson)  ->  response(reqId, ok, payloadJson)
           info(callback)   rx(base64)   disconnected(reason)
Methods:   ble.connect  serial.connect  transport.write  transport.disconnect
"""

from __future__ import annotations

import concurrent.futures
import threading
from pathlib import Path
from typing import Any, Callable, Optional, Union

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QWidget

from . import deps, util
from .aioloop import AsyncLoop
from .ble import BleTransport
from .serial_port import SerialTransport
from .util import BleDeviceInfo, SerialPortInfo, TransportError

Transport = Union[BleTransport, SerialTransport]


class Bridge(QObject):
    response = pyqtSignal(str, bool, str)  # reqId, ok, payloadJson
    rx = pyqtSignal(str)  # base64 bytes received from the printer
    disconnected = pyqtSignal(str)  # unsolicited link loss only (not after transport.disconnect)

    def __init__(self, root: Path, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._version = util.get_version(root)
        self._loop = AsyncLoop()
        self._lock = threading.Lock()
        self._active: Optional[Transport] = None
        self._connecting: Optional[Transport] = None
        self._chooser: Any = None
        self._chooser_req: Optional[str] = None
        self._parent_widget: Callable[[], Optional[QWidget]] = lambda: None
        self._handlers: dict[str, Callable[[str, dict], None]] = {
            "ble.connect": self._ble_connect,
            "serial.connect": self._serial_connect,
            "transport.write": self._write,
            "transport.disconnect": self._disconnect,
        }

    def set_parent_widget(self, provider: Callable[[], Optional[QWidget]]) -> None:
        self._parent_widget = provider

    # ------------------------------------------------------------------ slots exposed to JS

    @pyqtSlot(result=str)
    def info(self) -> str:
        return util.json_dumps(
            {
                "app": "niimblue-linux",
                "version": self._version,
                "transports": {
                    "ble": util.module_available("bleak"),
                    "serial": util.module_available("serial"),
                },
            }
        )

    @pyqtSlot(str, str, str)
    def call(self, req_id: str, method: str, args_json: str) -> None:
        try:
            handler = self._handlers.get(method)
            if handler is None:
                raise TransportError(f"Unknown method: {method}")
            handler(req_id, util.parse_args_json(args_json))
        except Exception as e:  # noqa: BLE001 - everything becomes an error response
            self._fail(req_id, e)

    # ------------------------------------------------------------------ responses (any thread)

    def _ok(self, req_id: str, payload: Any = None) -> None:
        self.response.emit(req_id, True, util.json_dumps({} if payload is None else payload))

    def _fail(self, req_id: str, exc: BaseException) -> None:
        self.response.emit(req_id, False, util.json_dumps(util.exception_payload(exc)))

    def _reply_from_future(self, req_id: str, fut: "concurrent.futures.Future[Any]") -> None:
        try:
            self._ok(req_id, fut.result())
        except BaseException as e:  # noqa: BLE001 - includes CancelledError
            self._fail(req_id, e)

    # ------------------------------------------------------------------ method handlers (Qt main thread)

    def _ble_connect(self, req_id: str, args: dict) -> None:
        if not util.module_available("bleak"):
            raise TransportError(f"Bluetooth LE needs the 'bleak' package. {deps.install_hint('bleak')}")
        address = args.get("address")
        if isinstance(address, str) and address:
            name = args.get("name") if isinstance(args.get("name"), str) else ""
            self._start_ble(req_id, BleDeviceInfo(address=address, name=name or address))
            return

        from .pickers import BleChooserDialog

        self._open_chooser(req_id, BleChooserDialog(self._loop, self._parent_widget()), self._start_ble)

    def _serial_connect(self, req_id: str, args: dict) -> None:
        if not util.module_available("serial"):
            raise TransportError(f"USB serial needs the 'pyserial' package. {deps.install_hint('serial')}")
        path = args.get("path")
        if isinstance(path, str) and path:
            self._start_serial(req_id, SerialPortInfo(device=path))
            return

        from .pickers import SerialChooserDialog

        self._open_chooser(req_id, SerialChooserDialog(self._parent_widget()), self._start_serial)

    def _open_chooser(self, req_id: str, dialog: Any, on_chosen: Callable[[str, Any], None]) -> None:
        self._close_chooser()  # a newer request supersedes an open chooser (-> cancelled)
        self._chooser, self._chooser_req = dialog, req_id

        def chosen(item: Any) -> None:
            self._chooser = None
            try:
                on_chosen(req_id, item)
            except Exception as e:  # noqa: BLE001
                self._fail(req_id, e)

        def cancelled() -> None:
            if self._chooser is dialog:
                self._chooser = None
            self._fail(req_id, TransportError("No device selected", "cancelled"))

        dialog.chosen.connect(chosen)
        dialog.cancelled.connect(cancelled)
        dialog.open()

    def _close_chooser(self) -> None:
        dialog, self._chooser = self._chooser, None
        if dialog is not None:
            try:
                dialog.reject()  # emits cancelled -> responds to the superseded request
            except RuntimeError:
                pass

    def _start_ble(self, req_id: str, target: BleDeviceInfo) -> None:
        transport = BleTransport(
            self._loop,
            on_rx=self._on_rx,
            on_lost=lambda reason: self._on_lost(transport, reason),
        )
        self._begin(req_id, transport, transport.connect(target))

    def _start_serial(self, req_id: str, port: SerialPortInfo) -> None:
        transport = SerialTransport(
            on_rx=self._on_rx,
            on_lost=lambda reason: self._on_lost(transport, reason),
        )
        has_ids = port.vid is not None and port.pid is not None
        self._begin(req_id, transport, transport.connect(port.device, port if has_ids else None))

    def _begin(self, req_id: str, transport: Transport, fut: "concurrent.futures.Future[dict]") -> None:
        self._drop_connections(except_transport=transport)
        with self._lock:
            self._connecting = transport

        def done(f: "concurrent.futures.Future[dict]") -> None:
            with self._lock:
                if self._connecting is transport:
                    self._connecting = None
                    ok = f.exception() is None
                    if ok:
                        self._active = transport
            self._reply_from_future(req_id, f)

        fut.add_done_callback(done)

    def _drop_connections(self, except_transport: Optional[Transport] = None) -> None:
        """Intentionally close the active / in-flight connection (no ``disconnected`` signal)."""
        with self._lock:
            old = [t for t in (self._active, self._connecting) if t is not None and t is not except_transport]
            self._active = None
            self._connecting = None
        for t in old:
            t.disconnect()

    def _write(self, req_id: str, args: dict) -> None:
        data = util.b64decode(str(args.get("data", "")))
        with self._lock:
            transport = self._active
        if transport is None:
            raise TransportError("Not connected")
        transport.write(data).add_done_callback(lambda f: self._reply_from_future(req_id, f))

    def _disconnect(self, req_id: str, _args: dict) -> None:
        with self._lock:
            old = [t for t in (self._active, self._connecting) if t is not None]
            self._active = None
            self._connecting = None
        if not old:
            self._ok(req_id)
            return
        pending = [t.disconnect() for t in old]
        remaining = [len(pending)]
        lock = threading.Lock()

        def one_done(_f: Any) -> None:
            with lock:
                remaining[0] -= 1
                last = remaining[0] == 0
            if last:
                self._ok(req_id)

        for f in pending:
            f.add_done_callback(one_done)

    # ------------------------------------------------------------------ callbacks from transports (worker threads)

    def _on_rx(self, data: bytes) -> None:
        self.rx.emit(util.b64encode(data))

    def _on_lost(self, transport: Transport, reason: str) -> None:
        with self._lock:
            if self._active is not transport:
                return
            self._active = None
        transport.disconnect()
        self.disconnected.emit(reason)

    # ------------------------------------------------------------------ lifecycle

    def shutdown(self) -> None:
        self._close_chooser()
        with self._lock:
            old = [t for t in (self._active, self._connecting) if t is not None]
            self._active = None
            self._connecting = None
        for t in old:
            try:
                t.disconnect().result(3)
            except Exception:  # noqa: BLE001 - best effort on exit
                pass
        self._loop.stop()
