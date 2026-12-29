#!/usr/bin/env python3
"""Convenience launcher for Matrix Agent Hub."""

import sys
from pathlib import Path

CLIENT_DIR = Path(__file__).resolve().parent
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

from matrix_agent.main import main

if __name__ == "__main__":
    raise SystemExit(main())
