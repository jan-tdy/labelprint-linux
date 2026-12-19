"""QtWebEngine glue: custom ``niimblue://`` scheme, page policy, QWebChannel bootstrap."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional

from PyQt6.QtCore import QBuffer, QByteArray, QFile, QIODevice, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineUrlRequestJob,
    QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)

from . import util


def register_scheme() -> None:
    """Must run BEFORE the QApplication is created."""
    scheme = QWebEngineUrlScheme(util.SCHEME.encode())
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    flags = QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.CorsEnabled
    fetch_api = getattr(QWebEngineUrlScheme.Flag, "FetchApiAllowed", None)  # Qt >= 6.6
    if fetch_api is not None:
        flags |= fetch_api
    scheme.setFlags(flags)
    QWebEngineUrlScheme.registerScheme(scheme)


class AssetHandler(QWebEngineUrlSchemeHandler):
    """Serves the prebuilt web bundle from ``root`` for ``niimblue://app/...``."""

    def __init__(self, root: Path, parent: Optional[Any] = None) -> None:
        super().__init__(parent)
        self._root = root

    def requestStarted(self, job: QWebEngineUrlRequestJob) -> None:
        url = job.requestUrl()
        if job.requestMethod() != QByteArray(b"GET") or url.host() != util.APP_HOST:
            job.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        path = util.resolve_asset(self._root, url.path())
        if path is None:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        try:
            data = path.read_bytes()
        except OSError:
            job.fail(QWebEngineUrlRequestJob.Error.RequestFailed)
            return
        buf = QBuffer(job)  # lifetime tied to the job
        buf.setData(QByteArray(data))
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(QByteArray(util.guess_mime(path).encode()), buf)


_BOOTSTRAP_JS = """
;(function () {
  if (window.__niimblueBridgeReady) return;
  window.__niimblueBridgeReady = new Promise(function (resolve) {
    function init() {
      if (typeof qt !== 'undefined' && qt.webChannelTransport) {
        new QWebChannel(qt.webChannelTransport, function (channel) { resolve(channel.objects.bridge); });
      } else {
        setTimeout(init, 10);
      }
    }
    init();
  });
})();
"""


def bridge_script() -> QWebEngineScript:
    f = QFile(":/qtwebchannel/qwebchannel.js")
    if not f.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("qwebchannel.js resource not found (is PyQt6-WebEngine installed correctly?)")
    source = bytes(f.readAll()).decode("utf-8")
    f.close()
    script = QWebEngineScript()
    script.setName("niimblue-bridge")
    script.setSourceCode(source + "\n" + _BOOTSTRAP_JS)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setRunsOnSubFrames(False)
    return script


# Runs in every sub-frame (not the top frame). The editor prints through a hidden ``<iframe srcdoc>`` and removes it in
# ``onafterprint``, which fires as soon as ``print()`` returns - i.e. BEFORE QtWebEngine tells Python that printing was
# requested. So the frame's document is copied into the top window right before the call; ``take_print_snapshot()``
# collects it. The doctype is kept so the helper page lays out exactly like the original (standards vs quirks mode).
_PRINT_HOOK_JS = """
;(function () {
  if (window === window.top || window.__niimblueFramePrintHook) return;
  window.__niimblueFramePrintHook = true;
  var original = window.print;
  window.print = function () {
    try {
      var dt = document.doctype ? new XMLSerializer().serializeToString(document.doctype) : '';
      window.top.__niimblueFramePrint = dt + document.documentElement.outerHTML;
    } catch (e) { /* cross-origin top: nothing to hand over */ }
    return original.apply(this, arguments);
  };
})();
"""

_TAKE_PRINT_SNAPSHOT_JS = """
(function () {
  var s = window.__niimblueFramePrint;
  window.__niimblueFramePrint = null;
  return typeof s === 'string' ? s : null;
})()
"""


def print_hook_script() -> QWebEngineScript:
    script = QWebEngineScript()
    script.setName("niimblue-print-hook")
    script.setSourceCode(_PRINT_HOOK_JS)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setRunsOnSubFrames(True)
    return script


def configure_profile(profile: QWebEngineProfile, data_dir: Path, cache_dir: Path, handler: AssetHandler) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    profile.setPersistentStoragePath(str(data_dir / "storage"))
    profile.setCachePath(str(cache_dir))
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
    profile.installUrlSchemeHandler(util.SCHEME.encode(), handler)
    profile.scripts().insert(bridge_script())
    profile.scripts().insert(print_hook_script())
    s = profile.settings()
    s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanPaste, True)


def _open_external(url: QUrl) -> None:
    if url.scheme().lower() in ("http", "https", "mailto"):
        QDesktopServices.openUrl(url)


class _ExternalPage(QWebEnginePage):
    """Target of ``window.open`` / ``target=_blank``: hands the URL to the system browser."""

    def acceptNavigationRequest(self, url: QUrl, nav_type: Any, is_main_frame: bool) -> bool:
        if url.toString() != "about:blank":
            _open_external(url)
            QTimer.singleShot(0, self.deleteLater)
        return False


class AppPage(QWebEnginePage):
    #: ``util.PrintRequest`` - one emission per ``window.print()``, whichever Qt signal reported it
    print_requested = pyqtSignal(object)

    def __init__(
        self,
        profile: QWebEngineProfile,
        parent: Any,
        allowed_origins: Iterable[str],
        log_console: bool = False,
    ) -> None:
        super().__init__(profile, parent)
        self._allowed = tuple(allowed_origins)
        self._log_console = log_console
        self._wire_permissions()
        self._wire_printing()

    def acceptNavigationRequest(self, url: QUrl, nav_type: Any, is_main_frame: bool) -> bool:
        decision = util.navigation_decision(url.toString(), self._allowed, is_main_frame)
        if decision == "internal":
            return True
        if decision == "external":
            _open_external(url)
        return False

    def createWindow(self, window_type: Any) -> QWebEnginePage:
        return _ExternalPage(self.profile(), self)

    def javaScriptConsoleMessage(self, level: Any, message: str, line: int, source: str) -> None:
        if self._log_console:
            print(f"[js {level.name if hasattr(level, 'name') else level}] {message} ({source}:{line})", flush=True)

    def _wire_permissions(self) -> None:
        allowed = {o.lower().rstrip("/") for o in self._allowed}
        if hasattr(self, "permissionRequested"):  # Qt >= 6.8

            def on_permission(perm: Any) -> None:
                clip = getattr(type(perm).PermissionType, "ClipboardReadWrite", None)
                same_origin = util.origin_of(perm.origin().toString()) in allowed
                if same_origin and clip is not None and perm.permissionType() == clip:
                    perm.grant()
                else:
                    perm.deny()

            self.permissionRequested.connect(on_permission)
        elif hasattr(self, "featurePermissionRequested"):  # Qt < 6.8

            def on_feature(origin: QUrl, feature: Any) -> None:
                clip = getattr(QWebEnginePage.Feature, "ClipboardReadWrite", None)
                ok = util.origin_of(origin.toString()) in allowed and feature == clip
                policy = (
                    QWebEnginePage.PermissionPolicy.PermissionGrantedByUser
                    if ok
                    else QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
                )
                self.setFeaturePermission(origin, feature, policy)

            self.featurePermissionRequested.connect(on_feature)

    # -- window.print()
    def _wire_printing(self) -> None:
        # Qt 6.0+: main frame (and, before 6.8, every frame - the caller is unknown).
        self.printRequested.connect(lambda: self.print_requested.emit(util.PrintRequest()))
        by_frame = getattr(self, "printRequestedByFrame", None)  # Qt >= 6.8: sub-frames report only through this one
        if by_frame is not None:
            by_frame.connect(self._on_print_requested_by_frame)

    def _on_print_requested_by_frame(self, frame: Any) -> None:
        try:
            known = bool(frame.isValid())  # the iframe may already be gone
            request = util.PrintRequest(
                is_main_frame=bool(frame.isMainFrame()) if known else None,
                frame_url=frame.url().toString() if known else "",
            )
        except Exception:  # noqa: BLE001 - a half-dead frame must not lose the print request
            request = util.PrintRequest()
        self.print_requested.emit(request)

    def take_print_snapshot(self, callback: Any) -> None:
        """Hand ``callback`` the document of the sub-frame that last called ``window.print()`` (``str`` or ``None``)."""
        self.runJavaScript(_TAKE_PRINT_SNAPSHOT_JS, callback)


def attach_channel(page: QWebEnginePage, bridge: Any) -> QWebChannel:
    channel = QWebChannel(page)
    channel.registerObject("bridge", bridge)
    page.setWebChannel(channel, QWebEngineScript.ScriptWorldId.MainWorld)
    return channel
