"""pytest 根配置：项目根入 sys.path；测试使用独立临时库，避免污染 data/sqlite/slope.db。"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

# 临时库固定放在 .pytest_cache 下，避免在项目根目录堆积临时目录
if not os.environ.get("SQLITE_PATH"):
    tmp_root = Path(ROOT) / ".pytest_cache" / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    _tmp = tempfile.mkdtemp(prefix="slope_test_", dir=tmp_root)
    os.environ["SQLITE_PATH"] = os.path.join(_tmp, "test.db")

from db.init_db import init_db as _init_db  # noqa: E402

_init_db()