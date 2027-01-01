"""Commands run in a CLI process, outside kitty's reloadable helpers."""
import os

VERSION = "0.3.0"
HOME_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
CLI_PATH = os.path.join(HOME_DIR, "bin", "kittymux")
