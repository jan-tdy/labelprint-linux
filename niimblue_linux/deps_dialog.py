"""Small Qt dialog shown by ``deps.startup_check`` when Python packages are missing.

It can run the install itself: apt via ``pkexec`` on Debian / Ubuntu family systems, or a private virtual
environment (works everywhere, including PEP 668 systems). Only needs ``PyQt6.QtWidgets``.
"""

from __future__ import annotations

import sys
from typing import Optional, Sequence

from PyQt6.QtCore import QProcess, QSettings
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from . import APP_NAME, APP_TITLE, deps

CONTINUE = "continue"  # only optional packages missing, run without them
INSTALLED = "installed"  # an install finished: start again
QUIT = "quit"

_IGNORE_KEY = "deps/ignore_optional"


def _settings() -> QSettings:
    return QSettings("JapySoft", APP_NAME)


def optional_ignored() -> bool:
    return _settings().value(_IGNORE_KEY, False, type=bool)


class DepsDialog(QDialog):
    def __init__(self, missing: Sequence[deps.Dep], info: Optional[dict] = None) -> None:
        super().__init__()
        self.missing = list(missing)
        self.required_missing = any(d.required for d in self.missing)
        info = info if info is not None else deps.read_os_release()
        self.apt_packages = deps.apt_packages(self.missing)
        self.apt_available = deps.can_use_apt(info)
        self.result_code = QUIT
        self._steps: list[list[str]] = []
        self._proc: Optional[QProcess] = None

        self.setWindowTitle(APP_TITLE)
        self.resize(720, 460)
        layout = QVBoxLayout(self)

        names = "\n".join(f"  \u2022 {d.label}{'' if d.required else ' (optional)'}" for d in self.missing)
        head = (
            f"{APP_TITLE} needs a few more Python packages before it can start:"
            if self.required_missing
            else f"{APP_TITLE} can start, but some optional packages are missing:"
        )
        intro = QLabel(f"{head}\n\n{names}")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlainText(self._command_overview())
        layout.addWidget(self.log, 1)

        self.ignore_box = QCheckBox("Don't ask again about optional packages")
        self.ignore_box.setVisible(not self.required_missing)
        layout.addWidget(self.ignore_box)

        row = QHBoxLayout()
        self.apt_btn = QPushButton("Install with apt (asks for your password)")
        self.apt_btn.setVisible(self.apt_available)
        self.apt_btn.clicked.connect(self._install_apt)
        self.venv_btn = QPushButton("Install into a private virtual environment (pip)")
        self.venv_btn.clicked.connect(self._install_venv)
        self.continue_btn = QPushButton("Continue without them")
        self.continue_btn.setVisible(not self.required_missing)
        self.continue_btn.clicked.connect(self._continue)
        self.quit_btn = QPushButton("Quit")
        self.quit_btn.clicked.connect(self.reject)
        for b in (self.apt_btn, self.venv_btn, self.continue_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.quit_btn)
        layout.addLayout(row)

    # ------------------------------------------------------------------ text

    def _command_overview(self) -> str:
        parts = []
        if deps.is_apt_family(deps.read_os_release()):
            parts.append("With apt:\n  " + deps.apt_install_text(self.apt_packages))
        parts.append("Or into a private virtual environment (no system changes):\n" + "\n".join(
            "  " + line for line in deps.venv_install_text().splitlines()
        ))
        parts.append(
            "Plain `pip install --user` is refused on systems with an externally managed Python (PEP 668), "
            "which is why these two routes are offered."
        )
        return "\n\n".join(parts)

    # ------------------------------------------------------------------ actions

    def _continue(self) -> None:
        if self.ignore_box.isChecked():
            _settings().setValue(_IGNORE_KEY, True)
        self.result_code = CONTINUE
        self.accept()

    def _install_apt(self) -> None:
        self._run_steps([deps.apt_install_argv(self.apt_packages)])

    def _install_venv(self) -> None:
        self._run_steps(deps.venv_steps())

    def _set_busy(self, busy: bool) -> None:
        for b in (self.apt_btn, self.venv_btn, self.continue_btn):
            b.setEnabled(not busy)

    def _run_steps(self, steps: Sequence[Sequence[str]]) -> None:
        self._steps = [list(s) for s in steps]
        self.log.clear()
        self._set_busy(True)
        self._next_step()

    def _next_step(self) -> None:
        if not self._steps:
            self._finish(True)
            return
        argv = self._steps.pop(0)
        self.log.appendPlainText("$ " + " ".join(argv))
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyRead.connect(lambda p=proc: self._append(bytes(p.readAll()).decode("utf-8", "replace")))
        proc.finished.connect(lambda code, _status, p=proc: self._step_finished(code, p))
        proc.errorOccurred.connect(lambda err, p=proc: self._step_error(err, p))
        self._proc = proc
        proc.start(argv[0], argv[1:])

    def _append(self, text: str) -> None:
        text = text.rstrip()
        if text:
            self.log.appendPlainText(text)

    def _step_finished(self, code: int, proc: QProcess) -> None:
        if proc is not self._proc:
            return
        self._proc = None
        if code == 0:
            self._next_step()
        else:
            self.log.appendPlainText(f"\nThe command failed (exit code {code}).")
            self._finish(False)

    def _step_error(self, err: QProcess.ProcessError, proc: QProcess) -> None:
        if proc is not self._proc or err != QProcess.ProcessError.FailedToStart:
            return
        self._proc = None
        self.log.appendPlainText("\nCould not start the command.")
        self._finish(False)

    def _finish(self, ok: bool) -> None:
        self._set_busy(False)
        if ok:
            self.result_code = INSTALLED
            self.accept()
        else:
            self.log.appendPlainText(
                "Installation did not finish. You can run the commands above in a terminal instead.\n"
                "(Without python3-venv, `python3 -m venv` fails: sudo apt install python3-venv)"
            )

    def reject(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc = None
        super().reject()


def run(missing: Sequence[deps.Dep]) -> str:
    """Show the dialog (creating a temporary QApplication) and return CONTINUE / INSTALLED / QUIT."""
    app = QApplication.instance() or QApplication([sys.argv[0]])
    dialog = DepsDialog(missing)
    dialog.exec()
    result = dialog.result_code
    dialog.deleteLater()
    del app
    return result
