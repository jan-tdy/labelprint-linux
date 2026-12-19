"""Application entry: window, profile, downloads, CLI."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Optional

from PyQt6 import sip
from PyQt6.QtCore import QSettings, QUrl
from PyQt6.QtGui import QAction, QGuiApplication, QIcon, QKeySequence
from PyQt6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

from . import APP_NAME, APP_TITLE, printing, util, webpage
from .bridge import Bridge

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
BUILD_HINT = "Web bundle not found. Build it first:  npm ci && npm run build:app"


def data_dir() -> Path:
    env = os.environ.get("NIIMBLUE_DATA_DIR")
    if env:
        return Path(env)
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / APP_NAME


def www_dir() -> Path:
    env = os.environ.get("NIIMBLUE_WWW_DIR")
    return Path(env) if env else PACKAGE_DIR / "www"


class MainWindow(QMainWindow):
    def __init__(self, page: Any, settings: QSettings) -> None:
        super().__init__()
        self._settings = settings
        self.setWindowTitle(APP_TITLE)
        icon_path = PACKAGE_DIR / "icon.svg"
        if icon_path.is_file():
            icon = QIcon(str(icon_path))
            if not icon.isNull():  # null when the Qt SVG plugin is missing
                self.setWindowIcon(icon)
        self.view = QWebEngineView(self)
        self.view.setPage(page)
        self.setCentralWidget(self.view)
        self.resize(1280, 800)
        geometry = settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        zoom = settings.value("zoom", 1.0, type=float)
        self.view.setZoomFactor(min(max(zoom, 0.25), 5.0))
        self._add_shortcuts()

    def _add_shortcuts(self) -> None:
        def act(text: str, keys: list[str], fn: Any) -> None:
            a = QAction(text, self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.triggered.connect(fn)
            self.addAction(a)

        act("Quit", ["Ctrl+Q"], self.close)
        act("Reload", ["F5", "Ctrl+R"], self.view.reload)
        act("Zoom in", ["Ctrl++", "Ctrl+="], lambda: self._zoom(+0.1))
        act("Zoom out", ["Ctrl+-"], lambda: self._zoom(-0.1))
        act("Reset zoom", ["Ctrl+0"], lambda: self._zoom(None))
        act("Fullscreen", ["F11"], lambda: self.showNormal() if self.isFullScreen() else self.showFullScreen())

    def _zoom(self, delta: Optional[float]) -> None:
        z = 1.0 if delta is None else min(max(self.view.zoomFactor() + delta, 0.25), 5.0)
        self.view.setZoomFactor(z)
        self._settings.setValue("zoom", z)

    def closeEvent(self, event: Any) -> None:
        self._settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(event)

    # -- file downloads (editor exports PNG / JSON / PDF via <a download> or blob URLs)
    def on_download(self, item: QWebEngineDownloadRequest) -> None:
        name = util.safe_download_name(item.downloadFileName())
        start = Path(self._settings.value("last_dir", str(Path.home()), type=str))
        if not start.is_dir():
            start = Path.home()
        path, _ = QFileDialog.getSaveFileName(self, "Save file", str(start / name))
        if not path:
            item.cancel()
            return
        target = Path(path)
        self._settings.setValue("last_dir", str(target.parent))
        item.setDownloadDirectory(str(target.parent))
        item.setDownloadFileName(target.name)
        item.isFinishedChanged.connect(lambda: self._download_finished(item, target))
        item.accept()

    def _download_finished(self, item: QWebEngineDownloadRequest, target: Path) -> None:
        if item.state() == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            self.statusBar().showMessage(f"Saved {target}", 5000)
        elif item.state() != QWebEngineDownloadRequest.DownloadState.DownloadCancelled:
            QMessageBox.warning(self, APP_TITLE, f"Could not save {target.name}:\n{item.interruptReasonString()}")


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    p = argparse.ArgumentParser(prog="niimblue-linux", description="NiimBlue Linux label printer app")
    p.add_argument("--smoke-test", action="store_true", help="load the page headless, check bridge, exit 0/1")
    p.add_argument("--dev-url", default=os.environ.get("NIIMBLUE_DEV_URL"), help="load a Vite dev server instead")
    p.add_argument("--debug", action="store_true", help="print page console messages")
    p.add_argument("--version", action="store_true")
    return p.parse_known_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args, qt_args = parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.version:
        print(f"{APP_TITLE} {util.get_version(REPO_ROOT)}")
        return 0

    www = www_dir()
    if not args.dev_url and not (www / "index.html").is_file():
        print(f"{BUILD_HINT}\n(looked in {www})", file=sys.stderr)
        return 2

    webpage.register_scheme()  # before QApplication exists
    QGuiApplication.setDesktopFileName(APP_NAME)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_TITLE)
    app.setOrganizationName("JapySoft")

    profile = QWebEngineProfile(APP_NAME)
    handler = webpage.AssetHandler(www, profile)
    webpage.configure_profile(profile, data_dir(), cache_dir(), handler)

    allowed = [f"{util.SCHEME}://{util.APP_HOST}"]
    start_url = util.START_URL
    if args.dev_url:
        allowed.append(util.origin_of(args.dev_url))
        start_url = args.dev_url

    bridge = Bridge(REPO_ROOT)
    page = webpage.AppPage(profile, None, allowed, log_console=args.debug or args.smoke_test)
    webpage.attach_channel(page, bridge)

    settings = QSettings("JapySoft", APP_NAME)
    window = MainWindow(page, settings)
    bridge.set_parent_widget(lambda: window)
    profile.downloadRequested.connect(window.on_download)
    print_controller = printing.PrintController(window, page, profile)  # window.print() -> QPrintDialog
    app.aboutToQuit.connect(print_controller.shutdown)
    app.aboutToQuit.connect(bridge.shutdown)

    if args.smoke_test:
        from .smoke import SmokeTest

        smoke = SmokeTest(app, page)  # noqa: F841 - parented to app
    window.show()
    page.setUrl(QUrl(start_url))

    code = app.exec()

    # Tear down in order so Qt does not warn about a profile outliving its page.
    window.view.setPage(None)
    sip.delete(page)
    sip.delete(window)
    del page, window, handler, profile, print_controller
    return code
