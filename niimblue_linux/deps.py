"""Startup dependency check with install help that works on PEP 668 ("externally managed") systems.

Pure Python, no Qt: it has to run before anything heavy is imported. ``main.py`` calls :func:`startup_check`;
if packages are missing it offers (in a small dialog, see ``deps_dialog.py``) to install them either with the
distribution's package manager (apt) or into a private virtual environment under the app's data directory,
and then relaunches. A private venv that already exists is picked up automatically when the system Python
lacks something.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Sequence

from . import APP_NAME, APP_TITLE
from .util import module_available

REPO_ROOT = Path(__file__).resolve().parent.parent

# Exit codes / results of startup_check()
OK = None  # nothing to do, start the app
EXIT_MISSING = 3  # required packages missing and nothing was installed
RELAUNCH = -1  # something was installed: start again

REEXEC_GUARD = "NIIMBLUE_VENV_REEXEC"
SKIP_ENV = "NIIMBLUE_SKIP_DEPS_CHECK"  # set after the user chose "continue without"


@dataclass(frozen=True)
class Dep:
    module: str  # import name, probed without importing it fully
    label: str
    pip: str  # name in requirements.txt / PyPI
    apt: str  # Debian / Ubuntu package
    required: bool


DEPS: tuple[Dep, ...] = (
    Dep("PyQt6.QtWidgets", "PyQt6", "PyQt6", "python3-pyqt6", True),
    Dep("PyQt6.QtWebChannel", "PyQt6 WebChannel", "PyQt6", "python3-pyqt6.qtwebchannel", True),
    Dep("PyQt6.QtWebEngineCore", "PyQt6 WebEngine", "PyQt6-WebEngine", "python3-pyqt6.qtwebengine", True),
    Dep("PyQt6.QtWebEngineWidgets", "PyQt6 WebEngine widgets", "PyQt6-WebEngine", "python3-pyqt6.qtwebengine", True),
    Dep("bleak", "Bluetooth LE support (bleak)", "bleak", "python3-bleak", False),
    Dep("serial", "USB serial support (pyserial)", "pyserial", "python3-serial", False),
)

# Not checked (the window icon just falls back), but installed together with the rest on apt systems.
APT_EXTRAS = ("python3-pyqt6.qtsvg",)


# --------------------------------------------------------------------------- detection


def find_missing(deps: Iterable[Dep] = DEPS, probe: Callable[[str], bool] = module_available) -> list[Dep]:
    return [d for d in deps if not probe(d.module)]


def read_os_release(path: str = "/etc/os-release") -> dict[str, str]:
    info: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                key, sep, value = line.strip().partition("=")
                if sep and key:
                    info[key] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return info


def is_apt_family(info: Mapping[str, str]) -> bool:
    ids = {info.get("ID", "").lower(), *info.get("ID_LIKE", "").lower().split()}
    return bool(ids & {"debian", "ubuntu"})


def apt_packages(missing: Iterable[Dep], extras: Sequence[str] = APT_EXTRAS) -> list[str]:
    return sorted({d.apt for d in missing} | set(extras))


def pip_requirements(missing: Iterable[Dep]) -> list[str]:
    return sorted({d.pip for d in missing})


# --------------------------------------------------------------------------- private venv


def data_dir(env: Mapping[str, str] = os.environ) -> Path:
    override = env.get("NIIMBLUE_DATA_DIR")
    if override:
        return Path(override)
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


def venv_dir(env: Mapping[str, str] = os.environ) -> Path:
    return data_dir(env) / "venv"


def venv_python(env: Mapping[str, str] = os.environ) -> Path:
    return venv_dir(env) / "bin" / "python"


def running_in_private_venv(env: Mapping[str, str] = os.environ) -> bool:
    try:
        return Path(sys.prefix).resolve() == venv_dir(env).resolve()
    except OSError:
        return False


def should_reexec_into_venv(
    missing: Sequence[Dep], venv_python_exists: bool, in_private_venv: bool, guard_set: bool
) -> bool:
    """Use the private venv only when this interpreter lacks something, the venv exists, and we are not
    already in it (``guard_set`` stops a loop when the venv is incomplete too)."""
    return bool(missing) and venv_python_exists and not in_private_venv and not guard_set


def reexec_into_venv_if_useful(missing: Sequence[Dep], env: Mapping[str, str] = os.environ) -> None:
    py = venv_python(env)
    if should_reexec_into_venv(missing, py.is_file(), running_in_private_venv(env), bool(os.environ.get(REEXEC_GUARD))):
        os.environ[REEXEC_GUARD] = "1"
        os.execv(str(py), [str(py), *sys.argv])


# --------------------------------------------------------------------------- commands


def apt_install_argv(packages: Sequence[str]) -> list[str]:
    return ["pkexec", "apt-get", "install", "-y", *packages]


def apt_install_text(packages: Sequence[str]) -> str:
    return "sudo apt install " + " ".join(packages)


def venv_steps(
    requirements: Optional[Path] = None, env: Mapping[str, str] = os.environ, python: Optional[str] = None
) -> list[list[str]]:
    vdir = venv_dir(env)
    req = requirements or REPO_ROOT / "requirements.txt"
    return [
        [python or sys.executable, "-m", "venv", str(vdir)],
        [str(vdir / "bin" / "python"), "-m", "pip", "install", "-r", str(req)],
    ]


def venv_install_text(steps: Optional[Sequence[Sequence[str]]] = None) -> str:
    return "\n".join(" ".join(_quote(a) for a in step) for step in (steps or venv_steps()))


def _quote(arg: str) -> str:
    return f"'{arg}'" if " " in arg else arg


def can_use_apt(info: Mapping[str, str], which: Callable[[str], Optional[str]] = shutil.which) -> bool:
    return is_apt_family(info) and bool(which("pkexec")) and bool(which("apt-get"))


def install_hint(module: str, info: Optional[Mapping[str, str]] = None) -> str:
    """One-line hint for a single optional module, used in error messages."""
    dep = next((d for d in DEPS if d.module == module), None)
    if dep is None:
        return f"Install '{module}'."
    if is_apt_family(info if info is not None else read_os_release()):
        return f"Install it with: sudo apt install {dep.apt}"
    return f"Install it with pip into a virtual environment: pip install {dep.pip}"


def describe(missing: Sequence[Dep]) -> str:
    """Plain-text explanation, used by the terminal / zenity fallback."""
    info = read_os_release()
    lines = [f"{APP_TITLE} is missing some Python packages:"]
    lines += [f"  - {d.label}{'' if d.required else ' (optional)'}" for d in missing]
    lines.append("")
    if is_apt_family(info):
        lines += ["Install them with:", f"  {apt_install_text(apt_packages(missing))}", "", "or into a private virtual environment:"]
    else:
        lines += ["Install them into a private virtual environment:"]
    lines += [f"  {line}" for line in venv_install_text().splitlines()]
    lines += ["", "(Plain 'pip install --user' is refused on systems with an externally managed Python, PEP 668.)"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- entry point


def text_fallback(missing: Sequence[Dep]) -> int:
    """No Qt available: tell the user as well as we can and fail."""
    text = describe(missing)
    sys.stderr.write(text + "\n")
    for tool, args in (("zenity", ["--error", "--no-markup", "--title", APP_TITLE, "--text"]), ("kdialog", ["--error"])):
        exe = shutil.which(tool)
        if exe:
            try:
                import subprocess

                subprocess.run([exe, *args, text], check=False, timeout=600)
            except (OSError, ValueError):
                pass
            break
    return EXIT_MISSING


def startup_check(argv: Sequence[str] = ()) -> Optional[int]:
    """Returns ``OK`` (None) to go on, ``RELAUNCH`` after an install, or an exit code."""
    if os.environ.get(SKIP_ENV):
        return OK
    missing = find_missing()
    if not missing:
        return OK

    reexec_into_venv_if_useful(missing)  # does not return when a private venv can take over

    required_missing = any(d.required for d in missing)
    if "--smoke-test" in argv and not required_missing:
        sys.stderr.write(f"warning: optional packages missing: {', '.join(d.label for d in missing)}\n")
        return OK

    try:
        from . import deps_dialog
    except ImportError:  # not even PyQt6 widgets
        return text_fallback(missing)

    if not required_missing and deps_dialog.optional_ignored():
        return OK

    result = deps_dialog.run(missing)
    if result == deps_dialog.CONTINUE:
        # The dialog needed its own QApplication; QtWebEngine wants to be set up before one exists,
        # so start over in a fresh process instead of creating a second application here.
        os.environ[SKIP_ENV] = "1"
        return RELAUNCH
    if result == deps_dialog.INSTALLED:
        return RELAUNCH
    return EXIT_MISSING
