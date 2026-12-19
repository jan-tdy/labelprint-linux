"""Drive the REAL editor bundle (niimblue_linux/www) in headless QtWebEngine against a pty-backed fake printer.

Run by tests/test_e2e_editor.py in a subprocess (one QApplication per process):

    python tests/e2e_editor_driver.py connect   # click "Serial (USB)" -> connect -> connected -> disconnect
    python tests/e2e_editor_driver.py cancel    # chooser closed by the user: no error toast, stays disconnected

The native serial chooser dialog is replaced by a stub that answers immediately; everything else (Svelte UI,
TypeScript client, QWebChannel, Python bridge, pyserial) is real.
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QObject, QTimer, pyqtSignal  # noqa: E402

from niimblue_linux import app as app_module  # noqa: E402
from niimblue_linux import pickers, smoke  # noqa: E402
from niimblue_linux.util import SerialPortInfo  # noqa: E402
from tests.fake_niimbot import CMD_CONNECT, CMD_PRINTER_INFO, PRINTER_INFO_MODEL_ID, FakeNiimbot  # noqa: E402

STATE_JS = """
(function () {
  var root = document.querySelector('div.input-group.justify-content-end');
  var btns = root ? Array.prototype.slice.call(root.querySelectorAll('button')) : [];
  var byText = function (t) { return btns.filter(function (b) { return b.textContent.indexOf(t) >= 0; })[0]; };
  var serial = byText('Serial (USB)'), ble = byText('Bluetooth');
  var toasts = Array.prototype.slice.call(document.querySelectorAll('.toastify'));
  return JSON.stringify({
    hasSerialBtn: !!serial, hasBleBtn: !!ble,
    serialActive: !!serial && serial.classList.contains('btn-light'),
    canConnect: !!root && !!root.querySelector(':scope > button.btn-primary:not([disabled])'),
    connected: !!root && !!root.querySelector(':scope > button.btn-danger'),
    toasts: toasts.map(function (t) { return t.textContent.trim(); }),
    label: root ? root.textContent.replace(/\\s+/g, ' ').trim() : ''
  });
})()
"""

CLICK_SERIAL_JS = """
(function () {
  var root = document.querySelector('div.input-group.justify-content-end');
  var b = Array.prototype.slice.call(root.querySelectorAll('button')).filter(function (b) {
    return b.textContent.indexOf('Serial (USB)') >= 0; })[0];
  b.click(); return true;
})()
"""

CLICK_CONNECT_JS = "document.querySelector('div.input-group.justify-content-end > button.btn-primary').click(); true"
CLICK_DISCONNECT_JS = "document.querySelector('div.input-group.justify-content-end > button.btn-danger').click(); true"


class StubChooser(QObject):
    """Stands in for pickers.SerialChooserDialog: answers right after open()."""

    chosen = pyqtSignal(object)
    cancelled = pyqtSignal()
    mode = "connect"
    path = ""

    def __init__(self, _parent=None) -> None:
        super().__init__()

    def open(self) -> None:
        if StubChooser.mode == "connect":
            QTimer.singleShot(30, lambda: self.chosen.emit(SerialPortInfo(device=StubChooser.path)))
        else:
            QTimer.singleShot(30, self.cancelled.emit)

    def reject(self) -> None:
        self.cancelled.emit()


class Driver(QObject):
    def __init__(self, qapp, page, printer: FakeNiimbot, scenario: str) -> None:
        super().__init__(qapp)
        self.qapp, self.page, self.printer, self.scenario = qapp, page, printer, scenario
        self.step = "wait_ui"
        self.state: dict = {}
        self.t0 = time.monotonic()
        self.deadline = self.t0 + 60
        self.step_started = time.monotonic()
        self.settle_until = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(lambda: self.page.runJavaScript(STATE_JS, self.on_state))
        self.timer.start()

    def finish(self, code: int, msg: str) -> None:
        self.timer.stop()
        print(msg, flush=True)
        self.qapp.exit(code)

    def goto(self, step: str) -> None:
        self.step, self.step_started = step, time.monotonic()
        print(f"[e2e] -> {step} (+{time.monotonic() - self.t0:.1f}s)", flush=True)

    def on_state(self, raw) -> None:
        if not isinstance(raw, str):
            return
        s = self.state = json.loads(raw)
        if time.monotonic() > self.deadline:
            self.finish(1, f"E2E FAIL timeout in step {self.step}; state={s}; printer saw={self.printer.seen}")
            return

        if self.step == "wait_ui":
            if s["hasSerialBtn"] and s["hasBleBtn"] and s["canConnect"]:
                self.page.runJavaScript(CLICK_SERIAL_JS)
                self.goto("serial_selected")
        elif self.step == "serial_selected":
            if s["serialActive"]:
                self.page.runJavaScript(CLICK_CONNECT_JS)
                self.goto("connecting" if self.scenario == "connect" else "cancelling")
        elif self.step == "connecting":
            if s["connected"]:
                if not self.printer.saw(CMD_CONNECT, b"\x01"):
                    self.finish(1, f"E2E FAIL connected but printer never saw CONNECT; saw={self.printer.seen}")
                    return
                if not self.printer.saw(CMD_PRINTER_INFO, bytes([PRINTER_INFO_MODEL_ID])):
                    self.finish(1, f"E2E FAIL no model-id request; saw={self.printer.seen}")
                    return
                self.page.runJavaScript(CLICK_DISCONNECT_JS)
                self.goto("disconnecting")
            elif s["toasts"]:
                self.finish(1, f"E2E FAIL error toast while connecting: {s['toasts']}; saw={self.printer.seen}")
        elif self.step == "disconnecting":
            if not s["connected"] and s["canConnect"]:
                self.finish(0, f"E2E OK connect ({len(self.printer.seen)} packets seen) label={s['label']!r}")
            elif time.monotonic() - self.step_started > 3.0:  # heartbeat failures would only disconnect after ~5 s
                self.finish(1, f"E2E FAIL the disconnect button did not disconnect promptly; state={s}")
        elif self.step == "cancelling":
            if time.monotonic() - self.step_started < 2.0:  # give a wrongly-raised toast time to appear
                return
            if s["connected"] or s["toasts"] or not s["canConnect"]:
                self.finish(1, f"E2E FAIL after cancel: connected={s['connected']} toasts={s['toasts']} state={s}")
            else:
                self.finish(0, "E2E OK cancel (no toast, still disconnected)")


def main() -> int:
    scenario = sys.argv[1] if len(sys.argv) > 1 else "connect"
    with FakeNiimbot() as printer:
        StubChooser.mode, StubChooser.path = scenario, printer.path
        pickers.SerialChooserDialog = StubChooser  # bridge imports it lazily at call time
        smoke.SmokeTest = lambda qapp, page: Driver(qapp, page, printer, scenario)  # app.main imports it lazily
        return app_module.main(["--smoke-test"])


if __name__ == "__main__":
    sys.exit(main())
