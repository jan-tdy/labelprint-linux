"""Drive the REAL QtWebEngine print path headless: AppPage signals -> sub-frame hook -> PrintController -> QPrinter.

Run by tests/test_print_integration.py in a subprocess (one QApplication per process):

    python tests/print_driver.py <scenario> <out_dir>

The site (``NIIMBLUE_WWW_DIR``) calls ``window.print()`` exactly like ``FileUtils.printImageUrls`` in
``src/utils/file_utils.ts`` (hidden ``<iframe srcdoc>`` removed in ``onafterprint``). Only the native print dialog is
replaced by a stub that points the QPrinter at a PDF file; everything else is the shipped code.

Scenarios: ``iframe`` (3 labels -> a 3-page PDF, not the editor UI), ``repeat`` (two prints in a row), ``main``
(``window.print()`` in the top frame), ``cancel`` (dialog rejected), ``dialog_error`` (dialog raises -> error box).
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QT_VERSION_STR, QObject, QTimer  # noqa: E402
from PyQt6.QtPrintSupport import QPrinter  # noqa: E402

from niimblue_linux import app as app_module  # noqa: E402
from niimblue_linux import printing, smoke  # noqa: E402

LABELS = 3


def pdf_pages(path: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page\b", path.read_bytes()))


class Driver(QObject):
    def __init__(self, qapp, out_dir: Path, scenario: str) -> None:
        super().__init__(qapp)
        self.qapp, self.out_dir, self.scenario = qapp, out_dir, scenario
        self.results: list = []  # (status, detail) per finished job
        self.errors: list = []  # texts the error box would have shown
        self.dialogs = 0
        QTimer.singleShot(60_000, self.on_timeout)

    def pdf(self, n: int) -> Path:
        return self.out_dir / f"print{n}.pdf"

    # -- stand-ins for the native dialog / message box
    def dialog_factory(self, printer, parent):
        self.dialogs += 1
        if self.scenario == "dialog_error":
            raise RuntimeError("cups unreachable")
        driver = self

        class Dialog:
            def exec(self) -> int:
                if driver.scenario == "cancel":
                    return 0
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(str(driver.pdf(driver.dialogs)))
                return 1

        return Dialog()

    def report_error(self, parent, text: str) -> None:
        self.errors.append(text)

    # -- outcome
    def on_timeout(self) -> None:
        self.finish(1, f"PRINT FAIL timeout; results={self.results} errors={self.errors}")

    def finish(self, code: int, message: str) -> None:
        print(message, flush=True)
        self.qapp.exit(code)

    def on_job_finished(self, status: str, detail: str) -> None:
        self.results.append((status, detail))
        s, n = self.scenario, len(self.results)
        if s in ("iframe", "main", "repeat"):
            if status != "printed":
                return self.finish(1, f"PRINT FAIL job {n}: {status} {detail!r}; errors={self.errors}")
            pages = pdf_pages(self.pdf(n))
            want = 1 if s == "main" else LABELS  # the label document, never the one-page editor UI
            if pages != want:
                return self.finish(1, f"PRINT FAIL job {n}: PDF has {pages} pages, expected {want}")
            if s == "repeat" and n == 1:
                self.page.runJavaScript("window.printAgain()")
                return None
            return self.finish(0, f"PRINT OK {s} qt={QT_VERSION_STR} jobs={n} pages={pages}")
        if s == "cancel":
            ok = status == "cancelled" and not self.errors and not self.pdf(1).exists()
        elif s == "dialog_error":
            ok = status == "error" and self.errors == ["Could not open the print dialog:\ncups unreachable"]
        else:
            ok = False
        verdict = "OK" if ok else "FAIL"
        return self.finish(0 if ok else 1, f"PRINT {verdict} {s} results={self.results} errors={self.errors}")


def main() -> int:
    scenario, out_dir = sys.argv[1], Path(sys.argv[2])
    holder: dict = {}

    original_init = printing.PrintController.__init__

    def init(self, window, page, profile, **kw):
        original_init(self, window, page, profile, **kw)
        self.job_finished.connect(lambda status, detail: holder["driver"].on_job_finished(status, detail))

    printing.PrintController.__init__ = init  # default_* factories below are read by __init__, so patch before it runs

    def make_driver(qapp, page):
        driver = Driver(qapp, out_dir, scenario)
        driver.page = page
        holder["driver"] = driver
        return driver

    # The factories must exist before the controller is constructed, the Driver only after the page: late-bind them.
    class Late:
        def __init__(self, name):
            self.name = name

        def __call__(self, *a):
            return getattr(holder["driver"], self.name)(*a)

    printing.default_dialog_factory = Late("dialog_factory")
    printing.default_report_error = Late("report_error")
    smoke.SmokeTest = make_driver  # app.main imports it lazily, after it created the controller
    return app_module.main(["--smoke-test"])


if __name__ == "__main__":
    sys.exit(main())
