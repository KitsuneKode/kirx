#!/usr/bin/env bash
# Work outlives kitty: kitty killed, its window closed, Rex restarted, Rex gone, a reboot, and opening again each time (tests/kept_rig.py).
# Needs rex, kitty, Xvfb, xdotool and the native client; else SKIP. KEPT_CONTROL=1 turns the switch off and must fail.
cd "$(dirname "${BASH_SOURCE[0]}")" && exec python3 kept_rig.py
