"""End-to-end with the REAL committed editor bundle: UI -> TypeScript client -> QWebChannel -> Python bridge ->
pyserial -> pty-backed fake NIIMBOT printer. Needs PyQt6-WebEngine and niimblue_linux/www (slow, ~15 s)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("serial")
pytest.importorskip("PyQt6.QtWebEngineWidgets")

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    not (ROOT / "niimblue_linux" / "www" / "index.html").is_file(),
    reason="editor bundle not built (npm ci && npm run build:app)",
)


def _run(scenario: str, tmp_path: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        flags += " --no-sandbox"
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --disable-gpu").strip()
    env["NIIMBLUE_DATA_DIR"] = str(tmp_path / "data")
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")
    env["XDG_CONFIG_HOME"] = str(tmp_path / "config")  # QSettings
    return subprocess.run(
        [sys.executable, str(ROOT / "tests" / "e2e_editor_driver.py"), scenario],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("scenario", ["connect", "cancel"])
def test_editor_serial_flow(scenario: str, tmp_path: Path) -> None:
    proc = _run(scenario, tmp_path)
    assert proc.returncode == 0 and f"E2E OK {scenario}" in proc.stdout, (proc.stdout + proc.stderr)[-4000:]
