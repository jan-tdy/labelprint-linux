"""Pure helpers (no Qt, no bleak, no pyserial imports) so they are unit-testable anywhere."""

from __future__ import annotations

import base64
import binascii
import importlib.util
import json
import mimetypes
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Optional, Sequence
from urllib.parse import unquote, urlsplit

SCHEME = "niimblue"
APP_HOST = "app"
START_URL = f"{SCHEME}://{APP_HOST}/index.html"

NIIMBOT_SERVICE = "e7810a71-73ae-499d-8c15-faa9aef0c3f2"
BT_BASE_SUFFIX = "-0000-1000-8000-00805f9b34fb"  # Bluetooth SIG 16/32-bit UUID base
MIN_BLE_CHUNK = 20


# --------------------------------------------------------------------------- errors / payloads


class TransportError(Exception):
    """Error that is shown to the page as-is (``code`` is ``error`` or ``cancelled``)."""

    def __init__(self, message: str, code: str = "error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def error_payload(message: str, code: str = "error") -> dict:
    return {"message": message, "code": code}


def exception_payload(exc: BaseException) -> dict:
    """Convert any exception into the ``{"message", "code"}`` payload of a failed response."""
    if isinstance(exc, TransportError):
        return error_payload(exc.message, exc.code)
    text = str(exc).strip()
    return error_payload(text or type(exc).__name__)


def parse_args_json(text: str) -> dict:
    """Parse the ``argsJson`` of a bridge call; must be a JSON object (empty string = ``{}``)."""
    if not text or not text.strip():
        return {}
    try:
        value = json.loads(text)
    except ValueError as e:
        raise TransportError(f"Invalid arguments JSON: {e}") from e
    if not isinstance(value, dict):
        raise TransportError("Arguments must be a JSON object")
    return value


def module_available(name: str) -> bool:
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def get_version(root: Path) -> str:
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
        version = data.get("version")
        return str(version) if version else "dev"
    except (OSError, ValueError, AttributeError):
        return "dev"


# --------------------------------------------------------------------------- bytes


def b64decode(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError, TypeError) as e:
        raise TransportError(f"Invalid base64 data: {e}") from e


def b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def chunk_size_for_mtu(mtu: Optional[int]) -> int:
    """ATT payload per write-without-response = MTU - 3, never below 20 bytes."""
    if not mtu or mtu < 0:
        return MIN_BLE_CHUNK
    return max(MIN_BLE_CHUNK, int(mtu) - 3)


def chunk_bytes(data: bytes, size: int) -> list[bytes]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    return [data[i : i + size] for i in range(0, len(data), size)]


# --------------------------------------------------------------------------- static files

_MIME = {
    ".html": "text/html",
    ".htm": "text/html",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".wasm": "application/wasm",
    ".txt": "text/plain",
    ".map": "application/json",
    ".pdf": "application/pdf",
}


def guess_mime(path: str | Path) -> str:
    ext = PurePosixPath(str(path)).suffix.lower()
    if ext in _MIME:
        return _MIME[ext]
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def resolve_asset(root: Path, url_path: str) -> Optional[Path]:
    """Map a URL path to a file below ``root``.

    Returns ``None`` for traversal attempts or missing files. Extension-less paths that do not exist
    fall back to ``index.html`` (SPA behaviour); missing files *with* an extension are real 404s.
    """
    raw = unquote(url_path or "/")
    if "\x00" in raw:
        return None
    rel = raw.lstrip("/")
    if rel == "" or rel.endswith("/"):
        rel += "index.html"
    root_resolved = root.resolve()
    candidate = (root_resolved / rel).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    if "." not in PurePosixPath(rel).name:
        index = root_resolved / "index.html"
        return index if index.is_file() else None
    return None


def safe_download_name(name: str, default: str = "download") -> str:
    """Strip directories / control characters from a suggested download file name."""
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".")
    return name or default


# --------------------------------------------------------------------------- navigation


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else ""


def navigation_decision(url: str, allowed_origins: Iterable[str] = (), is_main_frame: bool = True) -> str:
    """Return ``internal`` (load it), ``external`` (open in system browser) or ``block``."""
    allowed = {o.lower().rstrip("/") for o in allowed_origins}
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme == SCHEME:
        return "internal" if parts.netloc.lower() == APP_HOST else "block"
    if scheme == "about":
        return "internal" if url == "about:blank" else "block"
    if scheme == "blob":
        inner = origin_of(url[len("blob:") :])
        return "internal" if inner == f"{SCHEME}://{APP_HOST}" or inner in allowed else "block"
    if scheme == "data":
        return "block" if is_main_frame else "internal"
    if origin_of(url) in allowed:
        return "internal"
    if scheme in ("http", "https", "mailto"):
        return "external"
    return "block"


# --------------------------------------------------------------------------- printing (window.print())

PRINT_COALESCE_MS = 50  # both print signals of one window.print() call are folded into one job
PRINT_TIMEOUT_MS = 120_000  # give up on a job whose printFinished() never arrives


@dataclass(frozen=True)
class PrintRequest:
    """One ``window.print()`` call, as far as QtWebEngine tells us.

    Measured behaviour for a call made inside the editor's hidden ``<iframe srcdoc>``:

    * Qt 6.6 / 6.7: ``QWebEnginePage.printRequested()`` only - no hint which frame asked.
    * Qt 6.8+: ``QWebEnginePage.printRequestedByFrame(QWebEngineFrame)`` only (``isMainFrame()`` is False, url
      ``about:srcdoc``); ``printRequested()`` is then reserved for the main frame.

    ``is_main_frame`` is therefore ``None`` ("unknown") unless a by-frame signal said otherwise.
    """

    is_main_frame: Optional[bool] = None
    frame_url: str = ""


def merge_print_requests(pending: Optional[PrintRequest], new: PrintRequest) -> PrintRequest:
    """Fold a second report of the same ``window.print()`` into the first; keep the more informative one."""
    if pending is None:
        return new
    if pending.is_main_frame is None and new.is_main_frame is not None:
        return new
    return pending


@dataclass(frozen=True)
class PrintPlan:
    """What to do with a print request: ``html`` (print a captured document), ``page`` or ``error``."""

    action: str
    html: str = ""
    message: str = ""


def plan_print(request: PrintRequest, snapshot_html: Optional[str]) -> PrintPlan:
    """Decide what to print.

    ``snapshot_html`` is the document of the *sub-frame* that called ``window.print()``, captured by the page-side hook
    right before the call (the editor removes its hidden iframe in ``onafterprint``, which fires before we are told).
    A main-frame request prints the live page itself; a sub-frame request without a snapshot cannot be honoured, because
    ``QWebEngineView.print()`` would print the whole editor UI instead of the label.
    """
    if request.is_main_frame is True:
        return PrintPlan("page")
    if snapshot_html:
        return PrintPlan("html", html=snapshot_html)
    if request.is_main_frame is False:
        return PrintPlan(
            "error",
            message="The page asked to print from an embedded frame, but its content could not be captured.",
        )
    return PrintPlan("page")


def dialog_accepted(result: Any) -> bool:
    """``QDialog.exec()`` returns an int in PyQt6 but a ``DialogCode`` enum elsewhere; accept both."""
    return getattr(result, "value", result) == 1


def print_error_text(stage: str, detail: str = "") -> str:
    """Text for the error box. ``stage`` is one of ``setup``, ``dialog``, ``load``, ``print``, ``timeout``."""
    detail = (detail or "").strip()
    headline = {
        "setup": "Printing is not available",
        "dialog": "Could not open the print dialog",
        "load": "Could not prepare the document for printing",
        "print": "The print job failed",
        "timeout": "The print job did not finish",
    }.get(stage, "Printing failed")
    return f"{headline}:\n{detail}" if detail else f"{headline}."


class PrintGate:
    """Single-flight guard: one print dialog / job at a time (``window.print()`` can be fired repeatedly)."""

    def __init__(self) -> None:
        self._busy = False

    @property
    def busy(self) -> bool:
        return self._busy

    def try_begin(self) -> bool:
        if self._busy:
            return False
        self._busy = True
        return True

    def end(self) -> None:
        self._busy = False


# --------------------------------------------------------------------------- BLE


@dataclass
class BleDeviceInfo:
    address: str
    name: str = ""
    rssi: Optional[int] = None
    service_uuids: tuple[str, ...] = ()
    device: Any = field(default=None, repr=False, compare=False)  # bleak BLEDevice, if known


_NIIMBOT_NAME = re.compile(r"^[A-Za-z]\d{1,3}[A-Za-z]{0,2}(?:[-_ ].*)?$")


def looks_like_niimbot(name: str) -> bool:
    """Names look like ``D110-F123456``, ``B21_1234``, ``H1S-...``, ``B1-...``."""
    return bool(name) and bool(_NIIMBOT_NAME.match(name.strip()))


def has_niimbot_service(info: BleDeviceInfo) -> bool:
    return any(u.lower() == NIIMBOT_SERVICE for u in info.service_uuids)


def ble_device_score(info: BleDeviceInfo) -> int:
    return (2 if has_niimbot_service(info) else 0) + (1 if looks_like_niimbot(info.name) else 0)


def rank_ble_devices(devices: Sequence[BleDeviceInfo], include_unnamed: bool = False) -> list[BleDeviceInfo]:
    """Named devices only (unless asked); NIIMBOT-looking / service-matching first, then by RSSI."""
    shown = [d for d in devices if include_unnamed or d.name.strip()]
    return sorted(
        shown,
        key=lambda d: (
            -ble_device_score(d),
            0 if d.name.strip() else 1,  # unnamed last
            -(d.rssi if d.rssi is not None else -999),
            d.name.lower(),
            d.address,
        ),
    )


def _is_sig_uuid(uuid: str) -> bool:
    return uuid.lower().endswith(BT_BASE_SUFFIX) or len(uuid) < 5


def pick_characteristic(
    services: Iterable[tuple[str, Iterable[tuple[str, Iterable[str]]]]],
) -> Optional[tuple[str, str]]:
    """Choose the NIIMBOT data characteristic from ``(service_uuid, [(char_uuid, [props])])``.

    Prefers the known NIIMBOT service; otherwise the first characteristic of any non-standard
    service that has BOTH ``notify`` and ``write-without-response``.
    """
    normalized = [
        (s.lower(), [(c.lower(), {p.lower() for p in props}) for c, props in chars]) for s, chars in services
    ]

    def suitable(props: set[str]) -> bool:
        return "notify" in props and "write-without-response" in props

    for s, chars in normalized:
        if s == NIIMBOT_SERVICE:
            for c, props in chars:
                if suitable(props):
                    return s, c
    for s, chars in normalized:
        if _is_sig_uuid(s):
            continue
        for c, props in chars:
            if suitable(props):
                return s, c
    return None


# --------------------------------------------------------------------------- serial


@dataclass
class SerialPortInfo:
    device: str
    description: str = ""
    vid: Optional[int] = None
    pid: Optional[int] = None
    manufacturer: str = ""


def serial_display_name(vid: Optional[int], pid: Optional[int], path: str) -> str:
    """Same format as the web client: ``Serial (VID:3513 PID:3510)`` (lowercase hex)."""
    if vid is None or pid is None:
        return f"Serial ({path})"
    return f"Serial (VID:{vid:x} PID:{pid:x})"


def _port_rank(p: SerialPortInfo) -> int:
    base = PurePosixPath(p.device).name
    if base.startswith(("ttyACM", "ttyUSB")):
        return 0
    if base.startswith("rfcomm"):
        return 1
    if p.vid is not None:
        return 2
    return 3


def rank_serial_ports(ports: Sequence[SerialPortInfo]) -> list[SerialPortInfo]:
    """USB CDC / USB-serial first, then rfcomm, then other ports with a VID, then legacy ttyS*."""
    return sorted(ports, key=lambda p: (_port_rank(p), p.device))


def serial_port_label(p: SerialPortInfo) -> str:
    extra = f" [{p.vid:04x}:{p.pid:04x}]" if p.vid is not None and p.pid is not None else ""
    desc = p.description if p.description and p.description != "n/a" else p.manufacturer
    return f"{p.device}{extra}" + (f" - {desc}" if desc else "")


def friendly_serial_error(path: str, errno: Optional[int], text: str) -> str:
    if errno == 13 or "ermission denied" in text:
        return (
            f"Permission denied opening {path}. Add your user to the 'dialout' group "
            "(sudo usermod -aG dialout $USER), then log out and in again."
        )
    if errno == 16 or "resource busy" in text.lower() or "could not exclusively lock" in text.lower():
        return f"{path} is busy (another program is using the printer port)."
    if errno == 2 or "no such file" in text.lower():
        return f"{path} does not exist (printer unplugged?)."
    return f"Could not open {path}: {text}"
