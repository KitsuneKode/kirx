# `python3 -m unittest tests.test_x` imports this package first: put tests/ on the path, as `discover -s tests` does, so the
# shared test helpers (kmx_tmp) import the same way under both.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kmx_tmp  # noqa: E402,F401
