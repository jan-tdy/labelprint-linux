"""window.print() with the real QtWebEngine: the editor's hidden-iframe print reaches a (stubbed) print dialog and a
QPrinter, and the printed document is the label, not the editor UI. Slow (~10 s each); needs PyQt6-WebEngine."""

import base64
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtWebEngineWidgets")
pytest.importorskip("PyQt6.QtPrintSupport")

ROOT = Path(__file__).resolve().parent.parent


def solid_png_data_url(rgb: tuple[int, int, int], size: int = 8) -> str:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * size
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * size))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode()


# Same document and iframe lifecycle as FileUtils.printImageUrls in src/utils/file_utils.ts.
SITE = """<!doctype html><html><head><meta charset="utf-8"><title>print stub</title></head>
<body><div id="app"><h1>EDITOR UI</h1><p>The editor chrome - this must never end up on the label.</p></div>
<script>
const SOURCES = __SOURCES__;
function printImageUrls(sources) {
  const imgs = sources.map((src) => `<img src="${src}"/>`);
  const html = `
    <html>
      <head>
        <style>
          html, body { margin: 0; padding: 0; }
          img { display: block; width: 100vw; height: 100vh; image-rendering: pixelated;
                ${imgs.length > 1 ? "page-break-after: always;" : ""} }
        </style>
      </head>
      <body>
        ${imgs.join("\\n")}
      </body>
    </html>
    `;
  const iframe = document.createElement("iframe");
  iframe.onload = () => {
    const iframeWindow = iframe.contentWindow;
    iframeWindow.onafterprint = () => iframe.remove();
    iframeWindow.print();
  };
  iframe.style.display = "none";
  iframe.src = "about:blank";
  iframe.srcdoc = html;
  document.body.appendChild(iframe);
}
window.printAgain = () => printImageUrls(SOURCES);
window.addEventListener("load", () => setTimeout(() => { __ACTION__ }, 300));
</script></body></html>"""

ACTIONS = {
    "iframe": "printImageUrls(SOURCES);",
    "repeat": "printImageUrls(SOURCES);",
    "main": "window.print();",
    "cancel": "printImageUrls(SOURCES);",
    "dialog_error": "printImageUrls(SOURCES);",
}


def run_scenario(scenario: str, tmp_path: Path) -> subprocess.CompletedProcess:
    www, out = tmp_path / "www", tmp_path / "out"
    www.mkdir()
    out.mkdir()
    sources = [solid_png_data_url(c) for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))]
    html = SITE.replace("__SOURCES__", repr(sources).replace("'", '"')).replace("__ACTION__", ACTIONS[scenario])
    (www / "index.html").write_text(html)

    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        flags += " --no-sandbox"
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --disable-gpu").strip()
    env.update(
        NIIMBLUE_WWW_DIR=str(www),
        NIIMBLUE_DATA_DIR=str(tmp_path / "data"),
        XDG_CACHE_HOME=str(tmp_path / "cache"),
        XDG_CONFIG_HOME=str(tmp_path / "config"),  # QSettings
    )
    return subprocess.run(
        [sys.executable, str(ROOT / "tests" / "print_driver.py"), scenario, str(out)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("scenario", ["iframe", "repeat", "main", "cancel", "dialog_error"])
def test_window_print(scenario: str, tmp_path: Path) -> None:
    proc = run_scenario(scenario, tmp_path)
    assert proc.returncode == 0 and f"PRINT OK {scenario}" in proc.stdout, (proc.stdout + proc.stderr)[-4000:]
