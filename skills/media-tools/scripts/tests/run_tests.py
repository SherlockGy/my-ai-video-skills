# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pillow>=10.4,<13",
#     "numpy>=1.26,<3",
# ]
# ///
"""运行全部测试：uv run {skill目录}/scripts/tests/run_tests.py"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(str(here), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
