"""健康检查（给启动脚本 / Docker / 现场演练用）。

用法：
    python deploy/scripts/healthcheck.py
    python deploy/scripts/healthcheck.py http://127.0.0.1:9000
退出码 0 = 健康，1 = 不健康。
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cmy.mock.server import healthcheck  # noqa: E402


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
    return healthcheck(url)


if __name__ == "__main__":
    sys.exit(main())
