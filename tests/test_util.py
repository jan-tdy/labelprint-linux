from pathlib import Path

import pytest

from niimblue_linux import util
from niimblue_linux.util import BleDeviceInfo, SerialPortInfo, TransportError


# ---------------------------------------------------------------- bytes


def test_base64_roundtrip_and_errors():
    data = bytes(range(256))
    assert util.b64decode(util.b64encode(data)) == data
    assert util.b64decode("") == b""
    with pytest.raises(TransportError):
        util.b64decode("not base64!!")


@pytest.mark.parametrize(
    "mtu,expected", [(None, 20), (0, 20), (23, 20), (24, 21), (185, 182), (247, 244), (517, 514), (-5, 20)]
)
def test_chunk_size_for_mtu(mtu, expected):
    assert util.chunk_size_for_mtu(mtu) == expected


def test_chunk_bytes():
    assert util.chunk_bytes(b"", 20) == []
    assert util.chunk_bytes(b"abc", 20) == [b"abc"]
    chunks = util.chunk_bytes(bytes(50), 20)
    assert [len(c) for c in chunks] == [20, 20, 10]
    assert b"".join(chunks) == bytes(50)
    with pytest.raises(ValueError):
        util.chunk_bytes(b"x", 0)


# ---------------------------------------------------------------- payloads


def test_parse_args_json():
    assert util.parse_args_json("") == {}
    assert util.parse_args_json("  ") == {}
    assert util.parse_args_json('{"a": 1}') == {"a": 1}
    for bad in ("[1]", "3", "{nope", '"s"'):
        with pytest.raises(TransportError):
            util.parse_args_json(bad)


def test_exception_payload():
    assert util.exception_payload(TransportError("x", "cancelled")) == {"message": "x", "code": "cancelled"}
    assert util.exception_payload(ValueError("boom")) == {"message": "boom", "code": "error"}
    assert util.exception_payload(RuntimeError())["message"] == "RuntimeError"


def test_get_version(tmp_path):
    assert util.get_version(tmp_path) == "dev"
    (tmp_path / "package.json").write_text('{"version": "1.2.3"}')
    assert util.get_version(tmp_path) == "1.2.3"
    (tmp_path / "package.json").write_text("not json")
    assert util.get_version(tmp_path) == "dev"


def test_module_available():
    assert util.module_available("json")
    assert not util.module_available("definitely_not_a_module_xyz")


# ---------------------------------------------------------------- static files


def test_guess_mime():
    assert util.guess_mime("a/b.js") == "text/javascript"
    assert util.guess_mime("a.MJS") == "text/javascript"
    assert util.guess_mime("a.css") == "text/css"
    assert util.guess_mime("a.svg") == "image/svg+xml"
    assert util.guess_mime("a.woff2") == "font/woff2"
    assert util.guess_mime("a.wasm") == "application/wasm"
    assert util.guess_mime("a.json") == "application/json"
    assert util.guess_mime("a.unknownext") == "application/octet-stream"


@pytest.fixture
def www(tmp_path):
    root = tmp_path / "www"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<html></html>")
    (root / "assets" / "app.js").write_text("1")
    (tmp_path / "secret.txt").write_text("secret")
    return root


def test_resolve_asset_basic(www):
    assert util.resolve_asset(www, "/") == (www / "index.html").resolve()
    assert util.resolve_asset(www, "/index.html") == (www / "index.html").resolve()
    assert util.resolve_asset(www, "/assets/app.js") == (www / "assets" / "app.js").resolve()
    assert util.resolve_asset(www, "") == (www / "index.html").resolve()


def test_resolve_asset_spa_fallback_and_404(www):
    assert util.resolve_asset(www, "/some/route") == (www / "index.html").resolve()
    assert util.resolve_asset(www, "/missing.js") is None
    assert util.resolve_asset(www, "/assets/") is None  # directory without index.html


@pytest.mark.parametrize(
    "path",
    ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/..%2fsecret.txt", "/a\x00b", "//../secret.txt"],
)
def test_resolve_asset_blocks_traversal(www, path):
    result = util.resolve_asset(www, path)
    assert result is None or Path(result).resolve().is_relative_to(www.resolve())
    assert result is None or result.name != "secret.txt"


def test_resolve_asset_blocks_symlink_escape(www, tmp_path):
    (www / "link.txt").symlink_to(tmp_path / "secret.txt")
    assert util.resolve_asset(www, "/link.txt") is None


def test_safe_download_name():
    assert util.safe_download_name("label.png") == "label.png"
    assert util.safe_download_name("../../etc/passwd") == "passwd"
    assert util.safe_download_name("a\\b\\c.json") == "c.json"
    assert util.safe_download_name("") == "download"
    assert util.safe_download_name("..") == "download"
    assert util.safe_download_name("ok\x00name.png") == "okname.png"


# ---------------------------------------------------------------- navigation


ORIGINS = ["niimblue://app", "http://localhost:5173"]


@pytest.mark.parametrize(
    "url,main,expected",
    [
        ("niimblue://app/index.html", True, "internal"),
        ("niimblue://app/", True, "internal"),
        ("niimblue://evil/x", True, "block"),
        ("about:blank", True, "internal"),
        ("about:srcdoc", True, "block"),
        ("http://localhost:5173/", True, "internal"),
        ("https://example.com/x", True, "external"),
        ("http://example.com", False, "external"),
        ("mailto:a@b.c", True, "external"),
        ("file:///etc/passwd", True, "block"),
        ("javascript:alert(1)", True, "block"),
        ("blob:niimblue://app/123-456", True, "internal"),
        ("blob:https://evil.example/1", True, "block"),
        ("data:text/html,hi", True, "block"),
        ("data:text/html,hi", False, "internal"),
        ("ftp://x/y", True, "block"),
    ],
)
def test_navigation_decision(url, main, expected):
    assert util.navigation_decision(url, ORIGINS, main) == expected


def test_origin_of():
    assert util.origin_of("http://LocalHost:5173/a?b") == "http://localhost:5173"
    assert util.origin_of("niimblue://app/") == "niimblue://app"
    assert util.origin_of("about:blank") == ""


# ---------------------------------------------------------------- BLE


@pytest.mark.parametrize(
    "name,expected",
    [
        ("D110-F123456", True),
        ("B21_1234", True),
        ("B1-AB12345", True),
        ("H1S-0001", True),
        ("D11", True),
        ("B203-ZZ", True),
        ("Galaxy Buds", False),
        ("", False),
        ("MX-123", False),
        ("JBL Flip 5", False),
    ],
)
def test_looks_like_niimbot(name, expected):
    assert util.looks_like_niimbot(name) is expected


def test_rank_ble_devices():
    devs = [
        BleDeviceInfo("00:00:00:00:00:01", "Headphones", -40),
        BleDeviceInfo("00:00:00:00:00:02", "D110-A", -80),
        BleDeviceInfo("00:00:00:00:00:03", "", -30),
        BleDeviceInfo("00:00:00:00:00:04", "Printer?", -70, (util.NIIMBOT_SERVICE.upper(),)),
        BleDeviceInfo("00:00:00:00:00:05", "B21-X", -50),
    ]
    ranked = util.rank_ble_devices(devs)
    assert [d.address[-2:] for d in ranked] == ["04", "05", "02", "01"]  # service > name pattern > rest; unnamed hidden
    all_ranked = util.rank_ble_devices(devs, include_unnamed=True)
    assert len(all_ranked) == 5 and all_ranked[-1].name == ""


SIG = "-0000-1000-8000-00805f9b34fb"


def test_pick_characteristic_prefers_niimbot_service():
    services = [
        ("00001800" + SIG, [("00002a00" + SIG, ["read"])]),
        ("0000ff00-0000-1000-8000-aaaaaaaaaaaa", [("c1", ["notify", "write-without-response"])]),
        (util.NIIMBOT_SERVICE.upper(), [("bef8d6c9-9c21-4c9e-b632-bd58c1009f9f", ["Notify", "Write-Without-Response", "read"])]),
    ]
    assert util.pick_characteristic(services) == (util.NIIMBOT_SERVICE, "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f")


def test_pick_characteristic_fallback_needs_both_props_and_skips_sig_services():
    services = [
        # standard service with both properties must be ignored
        ("0000180f" + SIG, [("00002a19" + SIG, ["notify", "write-without-response"])]),
        # custom service, only notify
        ("aaaa0000-1111-2222-3333-444444444444", [("c0", ["notify"]), ("c1", ["write-without-response"])]),
        # custom service with both
        ("bbbb0000-1111-2222-3333-444444444444", [("c2", ["notify", "write-without-response", "write"])]),
    ]
    assert util.pick_characteristic(services) == ("bbbb0000-1111-2222-3333-444444444444", "c2")
    assert util.pick_characteristic(services[:2]) is None
    assert util.pick_characteristic([]) is None


# ---------------------------------------------------------------- serial


def test_serial_display_name():
    assert util.serial_display_name(0x3513, 0x3510, "/dev/ttyACM0") == "Serial (VID:3513 PID:3510)"
    assert util.serial_display_name(0x1A86, 0x7523, "/dev/ttyUSB0") == "Serial (VID:1a86 PID:7523)"
    assert util.serial_display_name(None, None, "/dev/ttyACM0") == "Serial (/dev/ttyACM0)"


def test_rank_serial_ports():
    ports = [
        SerialPortInfo("/dev/ttyS3"),
        SerialPortInfo("/dev/ttyAMA0", vid=1, pid=2),
        SerialPortInfo("/dev/rfcomm0"),
        SerialPortInfo("/dev/ttyUSB1"),
        SerialPortInfo("/dev/ttyACM0"),
        SerialPortInfo("/dev/ttyS0"),
    ]
    got = [p.device for p in util.rank_serial_ports(ports)]
    assert got == ["/dev/ttyACM0", "/dev/ttyUSB1", "/dev/rfcomm0", "/dev/ttyAMA0", "/dev/ttyS0", "/dev/ttyS3"]


def test_serial_port_label():
    p = SerialPortInfo("/dev/ttyACM0", "B1 printer", 0x3513, 0x3510)
    assert util.serial_port_label(p) == "/dev/ttyACM0 [3513:3510] - B1 printer"
    assert util.serial_port_label(SerialPortInfo("/dev/ttyS0", "n/a")) == "/dev/ttyS0"


def test_friendly_serial_error():
    assert "dialout" in util.friendly_serial_error("/dev/ttyACM0", 13, "x")
    assert "dialout" in util.friendly_serial_error("/dev/ttyACM0", None, "[Errno 13] Permission denied: '/dev/x'")
    assert "busy" in util.friendly_serial_error("/dev/ttyACM0", 16, "x")
    assert "does not exist" in util.friendly_serial_error("/dev/ttyACM9", 2, "x")
    assert util.friendly_serial_error("/dev/x", 5, "weird").startswith("Could not open /dev/x")
