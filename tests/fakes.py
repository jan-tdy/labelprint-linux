"""A minimal fake ``bleak`` module for testing BLE code without hardware."""

import types

from niimblue_linux import util


class FakeChar:
    def __init__(self, uuid, properties):
        self.uuid = uuid
        self.properties = properties


class FakeService:
    def __init__(self, uuid, characteristics):
        self.uuid = uuid
        self.characteristics = characteristics


DATA_CHAR = FakeChar("bef8d6c9-9c21-4c9e-b632-bd58c1009f9f", ["read", "notify", "write-without-response"])


def make_services():
    return [
        FakeService("00001800-0000-1000-8000-00805f9b34fb", [FakeChar("00002a00-0000-1000-8000-00805f9b34fb", ["read"])]),
        FakeService(util.NIIMBOT_SERVICE, [DATA_CHAR]),
    ]


class FakeClient:
    instances = []
    mtu = 247
    fail_connect = None

    def __init__(self, target, disconnected_callback=None, timeout=None):
        self.target = target
        self.disconnected_callback = disconnected_callback
        self.timeout = timeout
        self.services = make_services()
        self.mtu_size = FakeClient.mtu
        self.connected = False
        self.notify = None
        self.writes = []
        FakeClient.instances.append(self)

    async def connect(self):
        if FakeClient.fail_connect:
            raise FakeClient.fail_connect
        self.connected = True

    async def start_notify(self, char, callback):
        self.notify = (char, callback)

    async def write_gatt_char(self, char, data, response=True):
        self.writes.append((char, bytes(data), response))

    async def disconnect(self):
        was, self.connected = self.connected, False
        if was and self.disconnected_callback:
            self.disconnected_callback(self)

    # test helper: link dropped by the remote side
    def simulate_drop(self):
        self.connected = False
        if self.disconnected_callback:
            self.disconnected_callback(self)


class FakeDevice:
    def __init__(self, address, name):
        self.address = address
        self.name = name


class FakeAdv:
    def __init__(self, local_name, rssi, service_uuids):
        self.local_name = local_name
        self.rssi = rssi
        self.service_uuids = service_uuids


class FakeScanner:
    @staticmethod
    async def discover(timeout=5.0, return_adv=False, **_kw):
        assert return_adv
        return {
            "AA:BB:CC:00:00:01": (FakeDevice("AA:BB:CC:00:00:01", "D110-1234"), FakeAdv("D110-1234", -55, [util.NIIMBOT_SERVICE])),
            "AA:BB:CC:00:00:02": (FakeDevice("AA:BB:CC:00:00:02", None), FakeAdv(None, -70, [])),
        }


def make_module():
    FakeClient.instances = []
    FakeClient.fail_connect = None
    FakeClient.mtu = 247
    mod = types.ModuleType("bleak")
    mod.BleakClient = FakeClient
    mod.BleakScanner = FakeScanner
    return mod
