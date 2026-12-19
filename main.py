#!/usr/bin/env python3
"""NiimBlue Linux launcher: ``python3 main.py`` (see README for requirements)."""

import sys


def _run() -> int:
    try:
        from niimblue_linux.app import main
    except ImportError as e:  # PyQt6 / PyQt6-WebEngine missing
        sys.stderr.write(
            f"NiimBlue Linux: missing dependency ({e}).\n"
            "Install with:  python3 -m pip install --user -r requirements.txt\n"
        )
        return 3
    return main()


if __name__ == "__main__":
    sys.exit(_run())
