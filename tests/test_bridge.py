"""Bridge dispatch / threading tests: real Qt signals, real pty serial port, fake bleak."""

import json
import os
import sys
import threading
import time

import pytest

pytest.importorskip("PyQt6.QtWidgets")
pytest.importorskip("serial")
pty = pytest.importorskip("pty")

from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal  # noqa: E402

from niimblue_linux import util  # noqa: E402
from niimblue_linux.bridge import Bridge  # noqa: E402

from . import fakes  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QCoreApplication.instance() or QCoreApplication([])


class Harness:
    def __init__(self, app, bridge):
        self.app, self.bridge = app, bridge
        self.responses = {}
        self.rx = []
        self.lost = []
        bridge.response.connect(lambda rid, ok, payload: self.responses.__setitem__(rid, (ok, json.loads(payload))))
        bridge.rx.connect(self.rx.append)
        bridge.disconnected.connect(self.lost.append)
        self._n = 0

    def pump(self, cond, timeout=4.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.005)
        self.app.processEvents()
        return cond()

    def call(self, method, args=None, wait=True, rid=None):
        self._n += 1
        rid = rid or f"r{self._n}"
        self.bridge.call(rid, method, json.dumps(args) if args is not None else "")
        if wait:
            assert self.pump(lambda: rid in self.responses), f"no response to {method}"
            return self.responses[rid]
        return rid


@pytest.fixture
def h(qapp, tmp_path):
    (tmp_path / "package.json").write_text('{"version": "9.9.9"}')
    bridge = Bridge(tmp_path)
    harness = Harness(qapp, bridge)
    yield harness
    bridge.shutdown()


@pytest.fixture
def printer():
    master, slave = pty.openpty()
    path = os.ttyname(slave)
    stop = threading.Event()
    received = bytearray()

    def run():
        os.set_blocking(master, False)
        while not stop.is_set():
            try:
                data = os.read(master, 4096)
            except BlockingIOError:
                time.sleep(0.005)
                continue
            except OSError:
                return
            received.extend(data)
            if received.endswith(b"ping"):
                os.write(master, b"pong")

    th = threading.Thread(target=run, daemon=True)
    th.start()
    holder = {"master": master, "stop": stop}
    yield path, received, holder
    stop.set()
    th.join(1)
    if "master" in holder:
        os.close(holder["master"])
    os.close(slave)


def test_info(h):
    info = json.loads(h.bridge.info())
    assert info["app"] == "niimblue-linux"
    assert info["version"] == "9.9.9"
    assert info["transports"]["serial"] is True
    assert set(info["transports"]) == {"ble", "serial"}


def test_unknown_method_and_bad_args(h):
    ok, payload = h.call("nope")
    assert ok is False and "Unknown method" in payload["message"] and payload["code"] == "error"
    h.bridge.call("bad", "transport.write", "{not json")  # args parse error path
    ok, payload = h.call("transport.write", {"data": "!!!"})
    assert ok is False and "base64" in payload["message"]
    ok, payload = h.call("transport.write", {"data": ""})
    assert ok is False and payload["message"] == "Not connected"


def test_serial_connect_write_rx_disconnect(h, printer):
    path, received, _holder = printer
    ok, payload = h.call("serial.connect", {"path": path})
    assert ok is True and payload["path"] == path

    ok, _ = h.call("transport.write", {"data": util.b64encode(b"ping")})
    assert ok is True
    # chunks are independently base64-encoded; the printer's reply may be split
    assert h.pump(lambda: b"".join(util.b64decode(c) for c in h.rx) == b"pong")
    assert bytes(received) == b"ping"

    ok, _ = h.call("transport.disconnect")
    assert ok is True
    ok, _ = h.call("transport.disconnect")  # idempotent
    assert ok is True
    ok, payload = h.call("transport.write", {"data": util.b64encode(b"x")})
    assert ok is False and payload["message"] == "Not connected"
    assert h.lost == []  # intentional disconnect never emits `disconnected`


def test_unplug_emits_disconnected_once(h, printer):
    path, _received, holder = printer
    ok, _ = h.call("serial.connect", {"path": path})
    assert ok
    holder["stop"].set()
    time.sleep(0.05)
    os.close(holder.pop("master"))
    assert h.pump(lambda: len(h.lost) == 1)
    h.pump(lambda: False, 0.3)
    assert len(h.lost) == 1 and "Serial port lost" in h.lost[0]
    ok, payload = h.call("transport.write", {"data": util.b64encode(b"x")})
    assert ok is False


def test_serial_open_error_is_friendly(h, tmp_path):
    ok, payload = h.call("serial.connect", {"path": str(tmp_path / "missing")})
    assert ok is False and "does not exist" in payload["message"]


def test_reconnect_replaces_connection_silently(h, printer):
    path, _received, _holder = printer
    ok, _ = h.call("serial.connect", {"path": path})
    assert ok
    # a second connect to the same pty: old one must be closed first (exclusive lock would fail otherwise)
    h.bridge.call("a", "serial.connect", json.dumps({"path": path}))
    assert h.pump(lambda: "a" in h.responses)
    assert h.lost == []
    ok, _ = h.call("transport.disconnect")
    assert ok


def test_ble_connect_by_address(h, monkeypatch):
    monkeypatch.setitem(sys.modules, "bleak", fakes.make_module())
    ok, payload = h.call("ble.connect", {"address": "AA:BB:CC:00:00:01", "name": "D110-1234"})
    assert ok is True and payload == {"name": "D110-1234", "address": "AA:BB:CC:00:00:01"}
    client = fakes.FakeClient.instances[-1]
    ok, _ = h.call("transport.write", {"data": util.b64encode(bytes(300))})
    assert ok is True
    assert [len(w[1]) for w in client.writes] == [244, 56]

    _, callback = client.notify
    h.bridge._loop.start().call_soon_threadsafe(callback, None, bytearray(b"\x01\x02"))
    assert h.pump(lambda: h.rx == [util.b64encode(b"\x01\x02")])

    h.bridge._loop.start().call_soon_threadsafe(client.simulate_drop)
    assert h.pump(lambda: h.lost == ["Bluetooth link lost"])


def test_ble_missing_bleak_message(h, monkeypatch):
    monkeypatch.setitem(sys.modules, "bleak", None)
    ok, payload = h.call("ble.connect", {"address": "AA"})
    assert ok is False and "bleak" in payload["message"]


class FakeDialog(QObject):
    chosen = pyqtSignal(object)
    cancelled = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.opened = False
        self.rejected = False

    def open(self):
        self.opened = True

    def reject(self):
        self.rejected = True
        self.cancelled.emit()


def test_chooser_selection_connects(h, monkeypatch):
    monkeypatch.setitem(sys.modules, "bleak", fakes.make_module())
    dialog = FakeDialog()
    h.bridge._open_chooser("pick", dialog, h.bridge._start_ble)
    assert dialog.opened
    dialog.chosen.emit(util.BleDeviceInfo("AA:BB", "B21-7"))
    assert h.pump(lambda: "pick" in h.responses)
    assert h.responses["pick"] == (True, {"name": "B21-7", "address": "AA:BB"})


def test_chooser_cancel_and_supersede(h):
    d1, d2 = FakeDialog(), FakeDialog()
    h.bridge._open_chooser("one", d1, h.bridge._start_ble)
    h.bridge._open_chooser("two", d2, h.bridge._start_ble)  # supersedes the first
    assert d1.rejected
    assert h.responses["one"] == (False, {"message": "No device selected", "code": "cancelled"})
    d2.cancelled.emit()
    assert h.responses["two"][1]["code"] == "cancelled"
