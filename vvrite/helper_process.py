"""Python's multiprocessing helper in the packaged app.

Python starts its resource tracker by running ``sys.executable`` again, which in
the packaged app is vvrite itself. ``multiprocessing.freeze_support()`` would
handle that, but PyInstaller's version runs whatever code follows the expected
import. vvrite holds microphone and accessibility permissions, so accept only
the exact command and never execute the argument.
"""

import re
import sys

_TRACKER = re.compile(
    r"from multiprocessing\.resource_tracker import main;main\(([0-9]+)\)")


def run_if_requested(argv) -> None:
    """Run the resource tracker and exit if this process was started for it."""
    if not getattr(sys, "frozen", False) or len(argv) < 3 or argv[-2] != "-c":
        return
    command = _TRACKER.fullmatch(argv[-1])
    if command is None:
        return
    from multiprocessing import resource_tracker

    resource_tracker.main(int(command.group(1)))
    sys.exit()
