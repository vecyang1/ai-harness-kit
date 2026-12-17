"""Ensure kit root is on sys.path for pytest runs."""

from __future__ import annotations

import sys
from pathlib import Path

KIT_ROOT = str(Path(__file__).resolve().parent.parent)
if KIT_ROOT not in sys.path:
    sys.path.insert(0, KIT_ROOT)
