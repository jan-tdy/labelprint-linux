#!/usr/bin/env python3
"""NiimBlue Linux launcher: ``python3 main.py`` (see README for requirements)."""

import os
import sys


def _run() -> int:
    from niimblue_linux import APP_TITLE, deps, util

    if "--version" in sys.argv[1:]:  # needs no Qt
        print(f"{APP_TITLE} {util.get_version(deps.REPO_ROOT)}")
        return 0

    status = deps.startup_check(sys.argv[1:])
    if status == deps.RELAUNCH:
        os.execv(sys.executable, [sys.executable, *sys.argv])
    if status is not None:
        return status

    try:
        from niimblue_linux.app import main
    except ImportError as e:  # the probe said everything is there, but loading it failed
        sys.stderr.write(f"{APP_TITLE} cannot start: {e}\n")
        if ".so" in str(e):
            sys.stderr.write("A system library that Qt needs is missing (for example libEGL, libnss3, libxkbcommon).\n")
        return deps.EXIT_MISSING
    return main()


if __name__ == "__main__":
    sys.exit(_run())
