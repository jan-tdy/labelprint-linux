"""USB / RFCOMM serial transport (pyserial, imported lazily)."""

from __future__ import annotations

import concurrent.futures
import threading
from typing import Any, Callable, Optional

from . import deps, util
from .util import SerialPortInfo, TransportError

BAUD_RATE = 115200  # same as the Web Serial client


def _import_serial() -> Any:
    try:
        import serial
    except ImportError as e:
        raise TransportError(f"USB serial needs the 'pyserial' package. {deps.install_hint('serial')}") from e
    return serial


def list_ports() -> list[SerialPortInfo]:
    _import_serial()
    from serial.tools import list_ports as lp

    ports = []
    for p in lp.comports():
        ports.append(
            SerialPortInfo(
                device=p.device,
                description=p.description or "",
                vid=p.vid,
                pid=p.pid,
                manufacturer=p.manufacturer or "",
            )
        )
    return util.rank_serial_ports(ports)


class SerialTransport:
    """One serial connection. Writes are serialized on a single worker thread; a reader thread feeds rx."""

    kind = "serial"

    def __init__(self, on_rx: Callable[[bytes], None], on_lost: Callable[[str], None]) -> None:
        self._on_rx = on_rx
        self._on_lost = on_lost
        self._exec = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="niimblue-serial")
        self._ser: Any = None
        self._reader: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._closing = False

    # ----- public (thread-safe, return concurrent futures)

    def connect(self, path: str, info: Optional[SerialPortInfo] = None) -> "concurrent.futures.Future[dict]":
        return self._exec.submit(self._connect, path, info)

    def write(self, data: bytes) -> "concurrent.futures.Future[None]":
        return self._exec.submit(self._write, data)

    def disconnect(self) -> "concurrent.futures.Future[None]":
        self._closing = True
        self._stop.set()  # lets a pending connect()/reader notice immediately
        return self._exec.submit(self._disconnect)

    # ----- worker thread

    def _connect(self, path: str, info: Optional[SerialPortInfo]) -> dict:
        serial = _import_serial()
        if self._closing:
            raise TransportError("Connection cancelled", "cancelled")
        try:
            ser = serial.Serial(
                path,
                baudrate=BAUD_RATE,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.1,
                write_timeout=5,
                exclusive=True,
            )
        except (serial.SerialException, OSError, ValueError) as e:
            errno = e.args[0] if e.args and isinstance(e.args[0], int) else getattr(e, "errno", None)
            raise TransportError(util.friendly_serial_error(path, errno, str(e))) from e
        self._ser = ser
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, args=(ser,), name="niimblue-serial-rx", daemon=True)
        self._reader.start()
        vid = info.vid if info else None
        pid = info.pid if info else None
        if info is None:
            vid, pid = _lookup_vid_pid(path)
        return {"name": util.serial_display_name(vid, pid, path), "path": path}

    def _read_loop(self, ser: Any) -> None:
        while not self._stop.is_set():
            try:
                data = ser.read(max(1, ser.in_waiting))
            except Exception as e:  # noqa: BLE001 - unplugged: SerialException / OSError / TypeError
                if not self._stop.is_set() and not self._closing:
                    self._closing = True
                    self._on_lost(f"Serial port lost: {e}")
                return
            if data:
                self._on_rx(bytes(data))

    def _write(self, data: bytes) -> None:
        ser = self._ser
        if ser is None:
            raise TransportError("Not connected")
        try:
            ser.write(data)
            ser.flush()
        except Exception as e:  # noqa: BLE001
            raise TransportError(f"Serial write failed: {e}") from e

    def _disconnect(self) -> None:
        self._closing = True
        self._stop.set()
        ser, self._ser = self._ser, None
        reader, self._reader = self._reader, None
        if reader is not None and reader is not threading.current_thread():
            reader.join(1.0)
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                pass
        self._exec.shutdown(wait=False)


def _lookup_vid_pid(path: str) -> tuple[Optional[int], Optional[int]]:
    try:
        for p in list_ports():
            if p.device == path:
                return p.vid, p.pid
    except Exception:  # noqa: BLE001
        pass
    return None, None
