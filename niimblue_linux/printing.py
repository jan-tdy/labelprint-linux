"""``window.print()`` support: QPrintDialog -> ``QWebEngineView.print(QPrinter)``.

Why this is not just ``page.print(printer, callback)``:

* In Qt 6 ``print()`` lives on ``QWebEngineView`` (``print(printer)`` + ``printFinished(bool)``), not on the page.
* The editor prints through a hidden ``<iframe srcdoc>`` that it removes in ``onafterprint``. QtWebEngine only reports
  the request after that, and ``view.print()`` always prints the *top* frame, i.e. the whole editor UI. So the iframe's
  document is captured by a page-side hook (``webpage.print_hook_script``) and printed from a hidden helper view.
* ``QPrinter.HighResolution`` never finished on Qt 6.6 (1200 dpi rasterisation); ``PrinterResolution`` works on
  6.6-6.12.

``webpage.AppPage.print_requested`` normalises the two Qt signals (``printRequested`` / ``printRequestedByFrame``);
the decisions (what to print, one job at a time, error texts) are pure and live in ``util``.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtWidgets import QMessageBox

from . import APP_TITLE, util

try:  # some distributions ship QtPrintSupport separately
    from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
except ImportError:  # pragma: no cover - depends on the installation
    QPrintDialog = QPrinter = None  # type: ignore[assignment,misc]


class PrintSetupError(RuntimeError):
    """Printing cannot even start on this installation (shown as "Printing is not available")."""


_NO_PRINT_SUPPORT = "QtPrintSupport is not installed (it ships with PyQt6; check your distribution's packages)."


def default_printer_factory() -> Any:
    if QPrinter is None:
        raise PrintSetupError(_NO_PRINT_SUPPORT)
    return QPrinter(QPrinter.PrinterMode.PrinterResolution)


def default_dialog_factory(printer: Any, parent: Any) -> Any:
    if QPrintDialog is None:
        raise PrintSetupError(_NO_PRINT_SUPPORT)
    dialog = QPrintDialog(printer, parent)
    dialog.setWindowTitle("Print")
    return dialog


def default_view_factory(profile: Any) -> Any:
    """Hidden view for printing a captured document: no JavaScript, no bridge, never shown."""
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PyQt6.QtWebEngineWidgets import QWebEngineView

    view = QWebEngineView()
    page = QWebEnginePage(profile, view)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, False)
    view.setPage(page)
    return view


def default_report_error(parent: Any, text: str) -> None:
    QMessageBox.warning(parent, APP_TITLE, text)


class PrintController(QObject):
    """Turns ``page.print_requested`` into a print dialog and a print job; reports every failure in a message box.

    ``printer_factory()``, ``dialog_factory(printer, parent)``, ``view_factory(profile)`` and
    ``report_error(parent, text)`` can be replaced (tests do). ``job_finished(status, detail)`` is emitted once per job,
    after cleanup and after the error box was dismissed, with status ``printed``, ``cancelled`` or ``error``.
    """

    job_finished = pyqtSignal(str, str)

    def __init__(
        self,
        window: Any,
        page: Any,
        profile: Any,
        *,
        printer_factory: Optional[Callable[[], Any]] = None,
        dialog_factory: Optional[Callable[[Any, Any], Any]] = None,
        view_factory: Optional[Callable[[Any], Any]] = None,
        report_error: Optional[Callable[[Any, str], None]] = None,
        coalesce_ms: int = util.PRINT_COALESCE_MS,
        timeout_ms: int = util.PRINT_TIMEOUT_MS,
    ) -> None:
        super().__init__(window)
        self._window, self._page, self._profile = window, page, profile
        self._printer_factory = printer_factory or default_printer_factory
        self._dialog_factory = dialog_factory or default_dialog_factory
        self._view_factory = view_factory or default_view_factory
        self._report_error = report_error or default_report_error
        self._gate = util.PrintGate()
        self._pending: Optional[util.PrintRequest] = None
        self._request = util.PrintRequest()
        self._helper: Any = None  # hidden view that prints a captured document
        self._target: Any = None  # the view whose print() is in flight
        self._printer: Any = None  # must stay alive until printFinished
        self._coalesce = self._single_shot(coalesce_ms, self._dispatch)
        self._watchdog = self._single_shot(timeout_ms, self._on_timeout)
        page.print_requested.connect(self._on_request)

    def _on_timeout(self) -> None:
        self._fail("timeout", "No answer from the print system.")

    def _single_shot(self, interval_ms: int, slot: Callable[[], None]) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval_ms)
        timer.timeout.connect(slot)
        return timer

    # -- request -> snapshot -> (helper view) -> dialog -> print
    def _on_request(self, request: util.PrintRequest) -> None:
        self._pending = util.merge_print_requests(self._pending, request)
        self._coalesce.start()  # a second signal for the same window.print() lands within the window

    def _dispatch(self) -> None:
        request, self._pending = self._pending, None
        if request is None:
            return
        if not self._gate.try_begin():
            self._page.take_print_snapshot(lambda _html: None)  # drop it, it must not leak into the next job
            self._notify("A print dialog is already open.")
            return
        self._request = request
        self._watchdog.start()
        self._page.take_print_snapshot(self._on_snapshot)

    def _on_snapshot(self, html: Any) -> None:
        if not self._gate.busy:  # timed out meanwhile
            return
        plan = util.plan_print(self._request, html if isinstance(html, str) else None)
        if plan.action == "error":
            self._fail("load", plan.message)
        elif plan.action == "page":
            self._ask_and_print(self._window.view)
        else:
            self._load_helper(plan.html)

    def _load_helper(self, html: str) -> None:
        try:
            self._helper = view = self._view_factory(self._profile)
            view.page().loadFinished.connect(self._on_helper_loaded)
            view.page().setHtml(html, QUrl("about:blank"))
        except Exception as e:  # noqa: BLE001
            self._fail("load", str(e) or type(e).__name__)

    def _on_helper_loaded(self, ok: bool) -> None:
        if not self._gate.busy or self._helper is None:
            return
        if ok:
            self._ask_and_print(self._helper)
        else:
            self._fail("load", "The label document did not load.")

    def _ask_and_print(self, view: Any) -> None:
        self._watchdog.stop()  # the user may take as long as they like in the dialog
        try:
            printer = self._printer_factory()
            accepted = util.dialog_accepted(self._dialog_factory(printer, self._window).exec())
        except PrintSetupError as e:
            self._fail("setup", str(e))
            return
        except Exception as e:  # noqa: BLE001
            self._fail("dialog", str(e) or type(e).__name__)
            return
        if not accepted:
            self._finish("cancelled", "")
            return
        self._printer, self._target = printer, view
        try:
            view.printFinished.connect(self._on_print_finished)
            self._watchdog.start()
            view.print(printer)
        except Exception as e:  # noqa: BLE001
            self._fail("print", str(e) or type(e).__name__)

    def _on_print_finished(self, ok: bool) -> None:
        if not self._gate.busy or self._printer is None:
            return
        name = self._printer.printerName() or "PDF file"
        if ok:
            self._finish("printed", name)
            self._notify(f"Sent to {name}")
        else:
            self._fail("print", f"{name} did not accept the job.")

    # -- end of a job
    def _finish(self, status: str, detail: str, report: bool = False) -> None:
        """Release everything, tell the user about an error (``detail`` is its text), then announce the end."""
        self._watchdog.stop()
        if self._target is not None:
            try:
                self._target.printFinished.disconnect(self._on_print_finished)
            except (TypeError, RuntimeError):
                pass
        self._dispose_helper()
        self._printer = self._target = None
        self._gate.end()  # before the (modal) message box, so nothing stays blocked behind it
        if report:
            self._report_error(self._window, detail)
        self.job_finished.emit(status, detail)

    def _fail(self, stage: str, detail: str) -> None:
        self._finish("error", util.print_error_text(stage, detail), report=True)

    def _dispose_helper(self) -> None:
        helper, self._helper = self._helper, None
        if helper is not None:
            helper.deleteLater()

    def _notify(self, text: str) -> None:
        status_bar = getattr(self._window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(text, 5000)

    def shutdown(self) -> None:
        """Before the QApplication quits: the helper view is a top-level widget nobody else owns."""
        self._coalesce.stop()
        self._watchdog.stop()
        self._dispose_helper()
