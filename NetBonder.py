"""Entry point for NetBonder Pro."""

import os
import sys

# Ensure project root is on sys.path even when launched in Python isolated mode (-I)
_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from netbonder.ui import launch_app  # noqa: E402


if __name__ == "__main__":
    launch_app()
