"""PrintController with fake page / view / dialog / printer: no display, no QtWebEngine process, no real printer."""

import time

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QCoreApplication, QObject, QTimer, pyqtSignal  # noqa: E402

from niimblue_linux import printing  # noqa: E402
from niimblue_linux.util import PrintRequest  # noqa: E402

DOC = "<!DOCTYPE html><html><body><img src='data:image/png;base64,AAAA'></body></html>"
SUBFRAME = PrintRequest(is_main_frame=False, frame_url="about:srcdoc")
UNKNOWN = PrintRequest()
MAIN = PrintRequest(is_main_frame=True)


@pytest.fixture(scope="module")
def qapp():
    return QCoreApplication.instance() or QCoreApplication([])


def spin(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out waiting for the print controller"
        QCoreApplication.processEvents()
        time.sleep(0.005)


def spin_for(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


class FakePage(QObject):
    print_requested = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.snapshot = None
        self.taken = 0

    def take_print_snapshot(self, callback):
        self.taken += 1
        snapshot, self.snapshot = self.snapshot, None
        QTimer.singleShot(0, lambda: callback(snapshot))


class FakeInnerPage(QObject):
    loadFinished = pyqtSignal(bool)

    def __init__(self, load_ok):
        super().__init__()
        self.load_ok = load_ok
        self.html = None
        self.base_url = None

    def setHtml(self, html, base_url):
        self.html, self.base_url = html, base_url
        QTimer.singleShot(0, lambda: self.loadFinished.emit(self.load_ok))


class FakeView(QObject):
    """The two things QWebEngineView gives us: print(printer) + printFinished(bool)."""

    printFinished = pyqtSignal(bool)

    def __init__(self, load_ok=True, print_ok=True, finishes=True):
        super().__init__()
        self._page = FakeInnerPage(load_ok)
        self.print_ok, self.finishes = print_ok, finishes
        self.printed_with = []
        self.disposed = False

    def page(self):
        return self._page

    def print(self, printer):
        self.printed_with.append(printer)
        if self.finishes:
            QTimer.singleShot(0, lambda: self.printFinished.emit(self.print_ok))

    def deleteLater(self):
        self.disposed = True


class FakeStatusBar:
    def __init__(self):
        self.messages = []

    def showMessage(self, text, _ms=0):
        self.messages.append(text)


class FakeWindow(QObject):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self._status = FakeStatusBar()

    def statusBar(self):
        return self._status


class FakePrinter:
    def __init__(self, name="Brother-QL"):
        self._name = name

    def printerName(self):
        return self._name


class FakeDialog:
    def __init__(self, result=1, during_exec=None, raises=None):
        self.result, self.during_exec, self.raises = result, during_exec, raises

    def exec(self):
        if self.raises:
            raise self.raises
        if self.during_exec:
            self.during_exec()
        return self.result


class Harness:
    def __init__(self, qapp, **ctl_kwargs):
        self.main_view = FakeView()
        self.window = FakeWindow(self.main_view)
        self.page = FakePage()
        self.helpers = []
        self.dialogs = []
        self.errors = []
        self.finished = []
        self.dialog_factory = lambda printer, parent: self._make_dialog(printer, parent)
        self.next_dialog = lambda: FakeDialog()
        self.next_helper = lambda: FakeView()
        kwargs = dict(
            printer_factory=lambda: FakePrinter(),
            dialog_factory=self.dialog_factory,
            view_factory=self._make_helper,
            report_error=lambda parent, text: self.errors.append(text),
            coalesce_ms=5,
            timeout_ms=5000,
        )
        kwargs.update(ctl_kwargs)
        self.ctl = printing.PrintController(self.window, self.page, profile=object(), **kwargs)
        self.ctl.job_finished.connect(lambda status, detail: self.finished.append((status, detail)))

    def _make_dialog(self, printer, parent):
        self.dialogs.append((printer, parent))
        return self.next_dialog()

    def _make_helper(self, profile):
        view = self.next_helper()
        self.helpers.append(view)
        return view

    def request(self, req, snapshot=None):
        self.page.snapshot = snapshot
        self.page.print_requested.emit(req)

    def wait_for_jobs(self, n=1):
        spin(lambda: len(self.finished) >= n)


@pytest.fixture
def h(qapp):
    harness = Harness(qapp)
    yield harness
    harness.ctl.shutdown()


# ---------------------------------------------------------------- the editor's hidden-iframe print


@pytest.mark.parametrize("request_", [SUBFRAME, UNKNOWN], ids=["qt>=6.8 by-frame", "qt<6.8 no frame info"])
def test_iframe_print_goes_through_a_helper_view_not_the_editor_view(h, request_):
    h.request(request_, snapshot=DOC)
    h.wait_for_jobs()

    assert h.finished == [("printed", "Brother-QL")]
    (helper,) = h.helpers
    assert helper.page().html == DOC
    assert helper.page().base_url.toString() == "about:blank"
    assert helper.printed_with == [h.dialogs[0][0]]  # the printer the dialog configured
    assert h.main_view.printed_with == []  # printing it would have printed the whole editor UI
    assert h.errors == []
    assert h.window.statusBar().messages == ["Sent to Brother-QL"]
    spin(lambda: helper.disposed)


def test_main_frame_print_prints_the_window_view(h):
    h.request(MAIN)
    h.wait_for_jobs()
    assert h.finished == [("printed", "Brother-QL")]
    assert h.helpers == []
    assert len(h.main_view.printed_with) == 1
    assert h.page.taken == 1


def test_both_signals_for_one_window_print_open_one_dialog(h):
    h.page.snapshot = DOC
    h.page.print_requested.emit(UNKNOWN)
    h.page.print_requested.emit(SUBFRAME)
    h.wait_for_jobs()
    spin_for(0.05)
    assert len(h.dialogs) == 1
    assert h.finished == [("printed", "Brother-QL")]
    assert h.page.taken == 1


def test_two_separate_prints_in_a_row_both_work(h):
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs(1)
    h.request(SUBFRAME, snapshot=DOC + "<!-- 2 -->")
    h.wait_for_jobs(2)
    assert [s for s, _ in h.finished] == ["printed", "printed"]
    assert [v.page().html for v in h.helpers] == [DOC, DOC + "<!-- 2 -->"]


# ---------------------------------------------------------------- cancel and failures


def test_cancelling_the_dialog_prints_nothing_and_shows_no_error(h):
    h.next_dialog = lambda: FakeDialog(result=0)
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs()
    assert h.finished == [("cancelled", "")]
    assert h.errors == []
    assert h.helpers[0].printed_with == []
    spin(lambda: h.helpers[0].disposed)


def test_subframe_without_captured_document_is_reported(h):
    h.request(SUBFRAME, snapshot=None)
    h.wait_for_jobs()
    assert h.finished[0][0] == "error"
    assert len(h.errors) == 1 and "embedded frame" in h.errors[0]
    assert h.dialogs == [] and h.main_view.printed_with == []


def test_helper_page_that_fails_to_load_is_reported(h):
    h.next_helper = lambda: FakeView(load_ok=False)
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs()
    assert h.errors == ["Could not prepare the document for printing:\nThe label document did not load."]
    assert h.dialogs == []
    assert h.helpers[0].disposed


def test_view_factory_exception_is_reported(h):
    def boom():
        raise RuntimeError("no WebEngine")

    h.next_helper = boom
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs()
    assert h.errors == ["Could not prepare the document for printing:\nno WebEngine"]


def test_printer_rejecting_the_job_is_reported_with_its_name(h):
    h.next_helper = lambda: FakeView(print_ok=False)
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs()
    assert h.finished[0][0] == "error"
    assert h.errors == ["The print job failed:\nBrother-QL did not accept the job."]


def test_dialog_that_raises_is_reported(h):
    h.next_dialog = lambda: FakeDialog(raises=RuntimeError("cups unreachable"))
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs()
    assert h.errors == ["Could not open the print dialog:\ncups unreachable"]
    assert h.helpers[0].printed_with == []


def test_print_that_never_finishes_times_out_and_unblocks_the_next_job(qapp):
    h = Harness(qapp, timeout_ms=60)
    try:
        h.next_helper = lambda: FakeView(finishes=False)
        h.request(SUBFRAME, snapshot=DOC)
        h.wait_for_jobs()
        assert h.errors == ["The print job did not finish:\nNo answer from the print system."]

        h.next_helper = lambda: FakeView()
        h.request(SUBFRAME, snapshot=DOC)
        h.wait_for_jobs(2)
        assert h.finished[-1][0] == "printed"
    finally:
        h.ctl.shutdown()


def test_slow_user_in_the_dialog_is_not_a_timeout(qapp):
    h = Harness(qapp, timeout_ms=40)
    try:
        h.next_dialog = lambda: FakeDialog(during_exec=lambda: spin_for(0.15))  # nested loop, like a modal dialog
        h.request(SUBFRAME, snapshot=DOC)
        h.wait_for_jobs()
        assert h.finished == [("printed", "Brother-QL")]
        assert h.errors == []
    finally:
        h.ctl.shutdown()


def test_missing_qtprintsupport_is_reported(qapp, monkeypatch):
    monkeypatch.setattr(printing, "QPrinter", None)
    monkeypatch.setattr(printing, "QPrintDialog", None)
    h = Harness(qapp, printer_factory=printing.default_printer_factory, dialog_factory=printing.default_dialog_factory)
    try:
        h.request(SUBFRAME, snapshot=DOC)
        h.wait_for_jobs()
        assert h.errors and h.errors[0].startswith("Printing is not available:\nQtPrintSupport is not installed")
    finally:
        h.ctl.shutdown()


# ---------------------------------------------------------------- re-entrancy


def test_print_requested_while_a_dialog_is_open_is_ignored_and_its_snapshot_dropped(h):
    def second_print_while_dialog_is_open():
        h.request(SUBFRAME, snapshot=DOC + "<!-- second -->")
        spin(lambda: h.page.taken >= 2)
        spin_for(0.03)

    h.next_dialog = lambda: FakeDialog(during_exec=second_print_while_dialog_is_open)
    h.request(SUBFRAME, snapshot=DOC)
    h.wait_for_jobs()

    assert len(h.dialogs) == 1
    assert [v.page().html for v in h.helpers] == [DOC]
    assert h.page.snapshot is None  # the second call's document was consumed, not left for the next job
    assert "A print dialog is already open." in h.window.statusBar().messages
