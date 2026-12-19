"""The missing-dependencies dialog, driven offscreen (no display needed)."""

import sys
import time

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QCoreApplication  # noqa: E402

from niimblue_linux import deps, deps_dialog  # noqa: E402
from niimblue_linux.deps import DEPS  # noqa: E402

BY_MODULE = {d.module: d for d in DEPS}
HARD = [BY_MODULE["PyQt6.QtWebEngineCore"], BY_MODULE["PyQt6.QtWebEngineWidgets"]]
OPTIONAL = [BY_MODULE["bleak"], BY_MODULE["serial"]]


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path))


def wait_for(cond, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def make(missing, qapp, apt=True):
    # the dialog asks deps.can_use_apt(info); fake it so the test does not depend on the host
    import niimblue_linux.deps as d

    orig = d.can_use_apt
    d.can_use_apt = lambda *_a, **_k: apt
    try:
        return deps_dialog.DepsDialog(missing, info={"ID": "ubuntu", "ID_LIKE": "debian"})
    finally:
        d.can_use_apt = orig


def test_required_missing_blocks_and_shows_commands(qapp):
    dlg = make(HARD, qapp)
    assert dlg.required_missing
    assert not dlg.continue_btn.isVisibleTo(dlg) and not dlg.ignore_box.isVisibleTo(dlg)
    assert dlg.apt_btn.isVisibleTo(dlg)
    text = dlg.log.toPlainText()
    assert "sudo apt install" in text and "python3-pyqt6.qtwebengine" in text and "-m venv" in text


def test_only_optional_missing_can_continue(qapp):
    dlg = make(OPTIONAL, qapp)
    assert not dlg.required_missing
    assert dlg.continue_btn.isVisibleTo(dlg) and dlg.ignore_box.isVisibleTo(dlg)
    assert "python3-bleak" in dlg.log.toPlainText() and "python3-serial" in dlg.log.toPlainText()


def test_apt_button_hidden_without_apt(qapp):
    assert not make(HARD, qapp, apt=False).apt_btn.isVisibleTo(None)


def test_continue_remembers_choice(qapp):
    assert not deps_dialog.optional_ignored()
    dlg = make(OPTIONAL, qapp)
    dlg.ignore_box.setChecked(True)
    dlg.continue_btn.click()
    assert dlg.result_code == deps_dialog.CONTINUE
    assert deps_dialog.optional_ignored()


def test_successful_steps_report_installed_and_log_output(qapp):
    dlg = make(HARD, qapp)
    dlg._run_steps([[sys.executable, "-c", "print('hello from step one')"], [sys.executable, "-c", "pass"]])
    assert wait_for(lambda: dlg.result_code == deps_dialog.INSTALLED)
    assert "hello from step one" in dlg.log.toPlainText()


def test_failed_step_stops_and_reenables_buttons(qapp):
    dlg = make(HARD, qapp)
    ran_second = []
    dlg._run_steps([[sys.executable, "-c", "import sys; sys.exit(3)"], [sys.executable, "-c", "print('second')"]])
    assert wait_for(lambda: "exit code 3" in dlg.log.toPlainText())
    assert wait_for(lambda: dlg.venv_btn.isEnabled())
    assert dlg.result_code == deps_dialog.QUIT
    assert "second" not in dlg.log.toPlainText() and not ran_second


def test_command_that_cannot_start(qapp):
    dlg = make(HARD, qapp)
    dlg._run_steps([["/nonexistent/definitely-not-here"]])
    assert wait_for(lambda: "Could not start" in dlg.log.toPlainText())
    assert wait_for(lambda: dlg.venv_btn.isEnabled())
    assert dlg.result_code == deps_dialog.QUIT
