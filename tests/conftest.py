import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """One application object for the whole run. It must be a QApplication (not QCoreApplication) as soon as
    any test builds widgets: Qt allows only a single application instance per process."""
    try:
        from PyQt6.QtWidgets import QApplication as App
    except ImportError:  # no widgets available: tests that need them skip themselves
        from PyQt6.QtCore import QCoreApplication as App
    return App.instance() or App(["tests"])
