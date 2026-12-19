"""``main.py --smoke-test``: load the page headless and verify bundle + bridge come up."""

from __future__ import annotations

import json
import time
from typing import Any

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QApplication

# Evaluated repeatedly in the page. A page may set ``document.body.dataset.smokeFail`` (self-test hook)
# to report its own failure.
_STATE_JS = """
(function () {
  var b = window.__niimblueBridgeReady;
  if (b && !window.__smoke) {
    window.__smoke = { bridge: false, info: null };
    b.then(function (br) { window.__smoke.bridge = true; br.info(function (r) { window.__smoke.info = r; }); });
  }
  var app = document.querySelector('#app');
  var s = window.__smoke || {};
  return JSON.stringify({
    promise: !!b, bridge: !!s.bridge, info: s.info || null,
    appChildren: app ? app.children.length : -1,
    fail: (document.body && document.body.dataset && document.body.dataset.smokeFail) || ''
  });
})()
"""


class SmokeTest(QObject):
    def __init__(self, app: QApplication, page: Any, timeout_s: float = 30.0) -> None:
        super().__init__(app)
        self._app = app
        self._page = page
        self._deadline = time.monotonic() + timeout_s
        self._last: dict = {}
        self._done = False
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def _finish(self, code: int, message: str) -> None:
        if self._done:
            return
        self._done = True
        self._timer.stop()
        print(message, flush=True)
        self._app.exit(code)

    def _poll(self) -> None:
        if self._done:
            return
        if time.monotonic() > self._deadline:
            self._finish(1, f"SMOKE FAIL: timeout, last state: {self._last}")
            return
        self._page.runJavaScript(_STATE_JS, self._on_state)

    def _on_state(self, raw: Any) -> None:
        if self._done or not isinstance(raw, str):
            return
        try:
            self._last = state = json.loads(raw)
        except ValueError:
            return
        if state.get("fail"):
            self._finish(1, f"SMOKE FAIL: page reported: {state['fail']}")
        elif state.get("bridge") and state.get("info") and state.get("appChildren", 0) > 0:
            self._finish(0, f"SMOKE OK bridge info={state['info']} app_children={state['appChildren']}")
