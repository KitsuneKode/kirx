"""A kitten: "yes" once this kitty has drawn its first picture and switched its shaders on (kittymux_start)."""
import sys
from kittens.tui.handler import result_handler
def main(args): pass
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    rt = sys.modules.get("_kittymux_start_rt")
    return "yes" if rt is None or (rt.pictures and not rt.shaders and rt.timer is None) else "no"
