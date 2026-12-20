"""生产启动入口（waitress）：多线程 WSGI，替代 Flask 开发服务器。

运行：
    python scripts/serve.py                 # 默认 127.0.0.1:8000
    python scripts/serve.py 0.0.0.0 8000    # 对外监听
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from waitress import serve  # noqa: E402

from main import app  # noqa: E402

if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    print(f"[serve] waitress listening on http://{host}:{port}", flush=True)
    serve(app, host=host, port=port, threads=8)
