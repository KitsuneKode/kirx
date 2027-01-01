import os
import shutil
import subprocess
import sys

from . import HOME_DIR


def banner() -> None:
    """The mascot, 64 px wide, via kitty's graphics protocol — only in a kitty window on a real terminal."""
    icon = os.path.join(HOME_DIR, "assets", "brand", "mascot-64.png")
    if sys.stdout.isatty() and os.environ.get("KITTY_WINDOW_ID") and shutil.which("kitten") and os.path.isfile(icon):
        try:
            subprocess.run(["kitten", "icat", "--align=left", "--transfer-mode=file", icon], timeout=3,
                           stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
