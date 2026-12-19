import os
import sys
from pathlib import Path

import pytest

from niimblue_linux import deps
from niimblue_linux.deps import DEPS, Dep

BY_MODULE = {d.module: d for d in DEPS}


def probe_missing(*modules):
    return lambda name: name not in modules


def test_nothing_missing():
    assert deps.find_missing(probe=lambda _n: True) == []


def test_find_missing_reports_each_dep_once():
    missing = deps.find_missing(probe=probe_missing("PyQt6.QtWebEngineCore", "serial"))
    assert [d.module for d in missing] == ["PyQt6.QtWebEngineCore", "serial"]


def test_the_reported_user_case_maps_to_real_debian_packages():
    # PyQt6 itself present, WebEngine + pyserial missing: the exact situation that broke Code Master's
    # automatic "python3-<pip name>" guess (python3-pyqt6-webengine / python3-pyserial do not exist).
    missing = deps.find_missing(
        probe=probe_missing("PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineWidgets", "serial")
    )
    pkgs = deps.apt_packages(missing)
    assert "python3-pyqt6.qtwebengine" in pkgs and "python3-serial" in pkgs
    assert "python3-pyqt6-webengine" not in pkgs and "python3-pyserial" not in pkgs
    assert pkgs == sorted(set(pkgs))  # deduplicated: both WebEngine modules share one package
    assert pkgs.count("python3-pyqt6.qtwebengine") == 1


def test_required_flags():
    assert BY_MODULE["PyQt6.QtWebEngineCore"].required
    assert not BY_MODULE["bleak"].required
    assert not BY_MODULE["serial"].required


def test_pip_requirements_use_pypi_names():
    reqs = deps.pip_requirements(DEPS)
    assert "PyQt6-WebEngine" in reqs and "pyserial" in reqs and "bleak" in reqs


@pytest.mark.parametrize(
    "info,expected",
    [
        ({"ID": "ubuntu", "ID_LIKE": "debian"}, True),
        ({"ID": "debian"}, True),
        ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian"}, True),
        ({"ID": "pop", "ID_LIKE": "ubuntu debian"}, True),
        ({"ID": "fedora"}, False),
        ({"ID": "arch"}, False),
        ({"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"}, False),
        ({}, False),
    ],
)
def test_is_apt_family(info, expected):
    assert deps.is_apt_family(info) is expected


def test_read_os_release(tmp_path):
    f = tmp_path / "os-release"
    f.write_text('NAME="Ubuntu"\nID=ubuntu\nID_LIKE="debian"\n# comment\nVERSION_ID="24.04"\n')
    info = deps.read_os_release(str(f))
    assert info["ID"] == "ubuntu" and info["ID_LIKE"] == "debian" and info["VERSION_ID"] == "24.04"
    assert deps.read_os_release(str(tmp_path / "missing")) == {}


def test_can_use_apt_needs_both_tools():
    ubuntu = {"ID": "ubuntu", "ID_LIKE": "debian"}
    have = {"pkexec": "/usr/bin/pkexec", "apt-get": "/usr/bin/apt-get"}
    assert deps.can_use_apt(ubuntu, which=have.get)
    assert not deps.can_use_apt(ubuntu, which={"apt-get": "x"}.get)
    assert not deps.can_use_apt({"ID": "fedora"}, which=have.get)


def test_data_and_venv_paths_follow_env(tmp_path):
    assert deps.data_dir({"NIIMBLUE_DATA_DIR": str(tmp_path)}) == tmp_path
    assert deps.data_dir({"XDG_DATA_HOME": str(tmp_path)}) == tmp_path / "niimblue-linux"
    env = {"NIIMBLUE_DATA_DIR": str(tmp_path)}
    assert deps.venv_dir(env) == tmp_path / "venv"
    assert deps.venv_python(env) == tmp_path / "venv" / "bin" / "python"


def test_venv_steps_create_then_install_requirements(tmp_path):
    env = {"NIIMBLUE_DATA_DIR": str(tmp_path)}
    create, install = deps.venv_steps(requirements=Path("/x/requirements.txt"), env=env, python="/usr/bin/python3")
    assert create == ["/usr/bin/python3", "-m", "venv", str(tmp_path / "venv")]
    assert install == [str(tmp_path / "venv" / "bin" / "python"), "-m", "pip", "install", "-r", "/x/requirements.txt"]
    assert "--user" not in install  # PEP 668 systems refuse it anyway


def test_apt_commands():
    assert deps.apt_install_argv(["a", "b"]) == ["pkexec", "apt-get", "install", "-y", "a", "b"]
    assert deps.apt_install_text(["a", "b"]) == "sudo apt install a b"


def test_reexec_decision():
    m = [DEPS[2]]
    assert deps.should_reexec_into_venv(m, venv_python_exists=True, in_private_venv=False, guard_set=False)
    assert not deps.should_reexec_into_venv([], True, False, False)  # nothing missing: stay on system python
    assert not deps.should_reexec_into_venv(m, False, False, False)  # no venv yet
    assert not deps.should_reexec_into_venv(m, True, True, False)  # already inside it
    assert not deps.should_reexec_into_venv(m, True, False, True)  # loop guard


def test_install_hint_is_distro_aware():
    assert "sudo apt install python3-serial" in deps.install_hint("serial", {"ID": "ubuntu"})
    assert "python3-bleak" in deps.install_hint("bleak", {"ID": "debian"})
    hint = deps.install_hint("bleak", {"ID": "fedora"})
    assert "sudo apt" not in hint and "pip install bleak" in hint


def test_describe_mentions_both_routes_on_apt_systems(monkeypatch):
    monkeypatch.setattr(deps, "read_os_release", lambda *_a: {"ID": "ubuntu", "ID_LIKE": "debian"})
    text = deps.describe([BY_MODULE["PyQt6.QtWebEngineCore"], BY_MODULE["serial"]])
    assert "sudo apt install" in text and "python3-pyqt6.qtwebengine" in text and "python3-serial" in text
    assert "-m venv" in text and "PEP 668" in text
    assert "(optional)" in text


def test_startup_check_is_silent_when_everything_is_installed(monkeypatch):
    monkeypatch.setattr(deps, "find_missing", lambda *a, **k: [])
    assert deps.startup_check([]) is deps.OK


def test_startup_check_honours_skip_env(monkeypatch):
    monkeypatch.setenv(deps.SKIP_ENV, "1")
    monkeypatch.setattr(deps, "find_missing", lambda *a, **k: pytest.fail("must not probe"))
    assert deps.startup_check([]) is deps.OK


def test_startup_check_smoke_test_tolerates_missing_optional(monkeypatch, capsys):
    monkeypatch.delenv(deps.SKIP_ENV, raising=False)
    monkeypatch.setattr(deps, "find_missing", lambda *a, **k: [BY_MODULE["serial"]])
    monkeypatch.setattr(deps, "reexec_into_venv_if_useful", lambda *_a, **_k: None)
    assert deps.startup_check(["--smoke-test"]) is deps.OK
    assert "warning" in capsys.readouterr().err


def test_startup_check_falls_back_to_text_without_qt(monkeypatch, capsys):
    monkeypatch.delenv(deps.SKIP_ENV, raising=False)
    monkeypatch.setattr(deps, "find_missing", lambda *a, **k: [BY_MODULE["PyQt6.QtWidgets"]])
    monkeypatch.setattr(deps, "reexec_into_venv_if_useful", lambda *_a, **_k: None)
    monkeypatch.setattr(deps, "text_fallback", lambda missing: 3)
    # force the "no Qt widgets" branch regardless of what is installed here / already imported by other tests
    import niimblue_linux

    monkeypatch.setitem(sys.modules, "niimblue_linux.deps_dialog", None)
    monkeypatch.delattr(niimblue_linux, "deps_dialog", raising=False)
    assert deps.startup_check([]) == deps.EXIT_MISSING


def test_main_py_reports_missing_qt_without_a_traceback(tmp_path):
    """Run main.py with an interpreter view in which PyQt6 cannot be imported (the user's situation)."""
    import subprocess

    root = Path(__file__).resolve().parent.parent
    blocker = tmp_path / "PyQt6.py"  # shadows the real package: `import PyQt6.QtWidgets` then fails
    blocker.write_text("raise ImportError('blocked for test')\n")
    env = dict(os.environ, PYTHONPATH=str(tmp_path), NIIMBLUE_DATA_DIR=str(tmp_path / "data"))
    env["PATH"] = str(tmp_path)  # hide zenity/kdialog so no dialog can pop up on a developer desktop
    env.pop(deps.SKIP_ENV, None)
    proc = subprocess.run(
        [sys.executable, str(root / "main.py")], env=env, capture_output=True, text=True, timeout=60, cwd=root
    )
    assert proc.returncode == deps.EXIT_MISSING
    assert "Traceback" not in proc.stderr
    assert "missing some Python packages" in proc.stderr and "-m venv" in proc.stderr
