"""A tiny fake NIIMBOT printer behind a pseudo-terminal, speaking just enough of the protocol for the editor to
finish its connect handshake. Packet layout: ``55 55 <cmd> <len> <data...> <checksum> aa aa`` where the checksum is
``cmd ^ len ^ data[0] ^ ...``."""

import os
import threading
import time
from typing import Callable, List, Optional, Tuple

HEAD = b"\x55\x55"
TAIL = b"\xaa\xaa"

CMD_CONNECT = 0xC1
CMD_PRINTER_INFO = 0x40
CMD_NOT_SUPPORTED = 0x00

PRINTER_INFO_MODEL_ID = 0x08


def build_packet(cmd: int, data: bytes = b"") -> bytes:
    chk = cmd ^ len(data)
    for b in data:
        chk ^= b
    return HEAD + bytes([cmd, len(data)]) + data + bytes([chk]) + TAIL


def split_packets(buf: bytearray) -> List[Tuple[int, bytes]]:
    """Remove complete, valid packets from the front of ``buf`` and return them as (cmd, data)."""
    out: List[Tuple[int, bytes]] = []
    while True:
        i = buf.find(HEAD)
        if i < 0:
            buf.clear()
            return out
        del buf[:i]
        if len(buf) < 4:
            return out
        total = 2 + 1 + 1 + buf[3] + 1 + 2
        if len(buf) < total:
            return out
        raw = bytes(buf[:total])
        del buf[:total]
        cmd, ln = raw[2], raw[3]
        data = raw[4 : 4 + ln]
        chk = cmd ^ ln
        for b in data:
            chk ^= b
        if raw[4 + ln] == chk and raw.endswith(TAIL):
            out.append((cmd, data))


def default_responder(cmd: int, data: bytes) -> bytes:
    if cmd == CMD_CONNECT:
        return build_packet(0xC2, b"\x02")  # ConnectResult.ConnectedNew
    if cmd == CMD_PRINTER_INFO and data[:1] == bytes([PRINTER_INFO_MODEL_ID]):
        return build_packet(0x48, b"\x09\x00")  # model id, same bytes as in niimbluelib's sample dump
    return build_packet(CMD_NOT_SUPPORTED, b"\x01")


class FakeNiimbot:
    """Use as ``with FakeNiimbot() as printer: ... printer.path ...``."""

    def __init__(self, responder: Optional[Callable[[int, bytes], bytes]] = None) -> None:
        import pty

        self.responder = responder or default_responder
        self.seen: List[Tuple[int, bytes]] = []
        self._master, self._slave = pty.openpty()
        self.path = os.ttyname(self._slave)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        os.set_blocking(self._master, False)
        buf = bytearray()
        while not self._stop.is_set():
            try:
                chunk = os.read(self._master, 4096)
            except BlockingIOError:
                time.sleep(0.005)
                continue
            except OSError:
                return
            buf.extend(chunk)
            for cmd, data in split_packets(buf):
                self.seen.append((cmd, data))
                os.write(self._master, self.responder(cmd, data))

    def saw(self, cmd: int, data: Optional[bytes] = None) -> bool:
        return any(c == cmd and (data is None or d == data) for c, d in list(self.seen))

    def __enter__(self) -> "FakeNiimbot":
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(1)
        os.close(self._master)
        os.close(self._slave)
