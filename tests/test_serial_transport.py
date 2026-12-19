import os
import threading
import time

import pytest

pytest.importorskip("serial")
pty = pytest.importorskip("pty")

from niimblue_linux import serial_port  # noqa: E402
from niimblue_linux.util import TransportError  # noqa: E402


@pytest.fixture
def fake_port():
    """A pty pair: the 'printer' side answers b'pong' to b'ping'."""
    master, slave = pty.openpty()
    path = os.ttyname(slave)
    received = bytearray()
    stop = threading.Event()

    def printer():
        os.set_blocking(master, False)
        while not stop.is_set():
            try:
                data = os.read(master, 4096)
            except BlockingIOError:
                time.sleep(0.01)
                continue
            except OSError:
                return
            received.extend(data)
            if received.endswith(b"ping"):
                os.write(master, b"pong")

    th = threading.Thread(target=printer, daemon=True)
    th.start()
    holder = {"master": master, "stop": stop}
    yield path, received, holder
    stop.set()
    th.join(1)
    if "master" in holder:
        os.close(holder["master"])
    os.close(slave)


def wait_until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_roundtrip(fake_port):
    path, received, _holder = fake_port
    rx, lost = [], []
    t = serial_port.SerialTransport(rx.append, lost.append)
    info = t.connect(path).result(3)
    assert info["path"] == path
    assert info["name"] == f"Serial ({path})"  # a pty has no VID/PID
    t.write(b"hello ping").result(3)
    assert wait_until(lambda: b"".join(rx) == b"pong")
    assert bytes(received) == b"hello ping"
    t.disconnect().result(3)
    assert lost == []


def test_large_write_is_complete(fake_port):
    path, received, _holder = fake_port
    t = serial_port.SerialTransport(lambda b: None, lambda r: None)
    t.connect(path).result(3)
    payload = bytes(range(256)) * 8
    t.write(payload).result(3)
    assert wait_until(lambda: bytes(received) == payload)
    t.disconnect().result(3)


def test_open_failure_is_friendly(tmp_path):
    t = serial_port.SerialTransport(lambda b: None, lambda r: None)
    with pytest.raises(TransportError, match="does not exist"):
        t.connect(str(tmp_path / "nope")).result(3)


def test_write_before_connect_fails():
    t = serial_port.SerialTransport(lambda b: None, lambda r: None)
    with pytest.raises(TransportError, match="Not connected"):
        t.write(b"x").result(3)


def test_unplug_reports_lost(fake_port):
    path, _received, holder = fake_port
    lost = []
    t = serial_port.SerialTransport(lambda b: None, lost.append)
    t.connect(path).result(3)
    holder["stop"].set()  # stop the fake printer thread before its fd goes away
    time.sleep(0.05)
    os.close(holder.pop("master"))  # remote end vanishes -> read errors / EIO
    assert wait_until(lambda: len(lost) == 1)
    t.disconnect().result(3)
