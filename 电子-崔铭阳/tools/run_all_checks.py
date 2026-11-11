"""一键自检入口（等价于 `python -m cmy.cli checks`）。

在 `电子-崔铭阳` 目录下运行：
    python tools/run_all_checks.py
    python tools/run_all_checks.py --browser
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cmy.checks import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
