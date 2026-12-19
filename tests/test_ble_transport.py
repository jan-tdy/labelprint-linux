import sys
import time

import pytest

from niimblue_linux import ble, util
from niimblue_linux.aioloop import AsyncLoop
from niimblue_linux.util import BleDeviceInfo, TransportError

from . import fakes  # noqa: F401  (package-relative import needs tests/__init__.py)


@pytest.fixture
def bleak(monkeypatch):
    mod = fakes.make_module()
    monkeypatch.setitem(sys.modules, "bleak", mod)
    return mod


@pytest.fixture
def loop():
    lp = AsyncLoop()
    yield lp
    lp.stop()


def wait_until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def make_transport(loop):
    rx, lost = [], []
    t = ble.BleTransport(loop, rx.append, lost.append)
    return t, rx, lost


def test_scan_devices(bleak, loop):
    devices = loop.submit(ble.scan_devices(0.1)).result(3)
    by_addr = {d.address: d for d in devices}
    assert by_addr["AA:BB:CC:00:00:01"].name == "D110-1234"
    assert by_addr["AA:BB:CC:00:00:01"].rssi == -55
    assert by_addr["AA:BB:CC:00:00:02"].name == ""
    ranked = util.rank_ble_devices(devices)
    assert [d.name for d in ranked] == ["D110-1234"]


def test_connect_notify_write_chunking_disconnect(bleak, loop):
    t, rx, lost = make_transport(loop)
    info = t.connect(BleDeviceInfo("AA:BB:CC:00:00:01", "D110-1234")).result(3)
    assert info == {"name": "D110-1234", "address": "AA:BB:CC:00:00:01"}
    client = fakes.FakeClient.instances[-1]
    assert client.target == "AA:BB:CC:00:00:01"  # no BLEDevice cached -> address string
    char, callback = client.notify
    assert char is fakes.DATA_CHAR  # NIIMBOT service characteristic, not the generic-access one

    callback(char, bytearray(b"\x55\x55\x01"))
    assert rx == [b"\x55\x55\x01"]

    payload = bytes(range(256)) * 2  # 512 bytes; MTU 247 -> 244 per write
    t.write(payload).result(3)
    sizes = [len(w[1]) for w in client.writes]
    assert sizes == [244, 244, 24]
    assert b"".join(w[1] for w in client.writes) == payload
    assert all(w[0] is fakes.DATA_CHAR and w[2] is False for w in client.writes)  # write-without-response

    t.disconnect().result(3)
    assert client.connected is False
    assert lost == []  # intentional disconnect is not "lost"


def test_default_mtu_chunks_of_20(bleak, loop):
    fakes.FakeClient.mtu = 23
    t, _rx, _lost = make_transport(loop)
    t.connect(BleDeviceInfo("AA", "x")).result(3)
    t.write(bytes(45)).result(3)
    assert [len(w[1]) for w in fakes.FakeClient.instances[-1].writes] == [20, 20, 5]
    t.disconnect().result(3)


def test_uses_device_object_when_known(bleak, loop):
    dev = fakes.FakeDevice("AA", "n")
    t, _rx, _lost = make_transport(loop)
    t.connect(BleDeviceInfo("AA", "n", device=dev)).result(3)
    assert fakes.FakeClient.instances[-1].target is dev
    t.disconnect().result(3)


def test_unsolicited_drop_is_reported_once(bleak, loop):
    t, _rx, lost = make_transport(loop)
    t.connect(BleDeviceInfo("AA", "x")).result(3)
    client = fakes.FakeClient.instances[-1]
    loop.start().call_soon_threadsafe(client.simulate_drop)
    assert wait_until(lambda: lost == ["Bluetooth link lost"])
    with pytest.raises(TransportError):
        t.write(b"x").result(3)
    t.disconnect().result(3)
    assert lost == ["Bluetooth link lost"]


def test_connect_failure_is_transport_error(bleak, loop):
    fakes.FakeClient.fail_connect = OSError("adapter off")
    t, _rx, _lost = make_transport(loop)
    with pytest.raises(TransportError, match="adapter off"):
        t.connect(BleDeviceInfo("AA", "x")).result(3)


def test_no_suitable_characteristic(bleak, loop, monkeypatch):
    monkeypatch.setattr(fakes, "make_services", lambda: [fakes.FakeService("aaaa0000-1111-2222-3333-444444444444", [fakes.FakeChar("c", ["read"])])])
    t, _rx, _lost = make_transport(loop)
    with pytest.raises(TransportError, match="No suitable"):
        t.connect(BleDeviceInfo("AA", "x")).result(3)
    assert fakes.FakeClient.instances[-1].connected is False  # cleaned up


def test_write_before_connect_fails(bleak, loop):
    t, _rx, _lost = make_transport(loop)
    with pytest.raises(TransportError, match="Not connected"):
        t.write(b"x").result(3)


def test_missing_bleak_gives_friendly_error(loop, monkeypatch):
    monkeypatch.setitem(sys.modules, "bleak", None)  # makes `import bleak` raise ImportError
    t, _rx, _lost = make_transport(loop)
    with pytest.raises(TransportError, match="bleak"):
        t.connect(BleDeviceInfo("AA", "x")).result(3)
