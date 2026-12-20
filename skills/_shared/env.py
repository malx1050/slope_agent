"""技能脚本侧 .env 装载。

解决：技能以独立进程运行时（如 `python skills/rule_match/run.py ...`）也能读到项目根 .env 配置。
边界：只做「补缺省」注入，已存在的环境变量优先，不覆盖。
"""
from __future__ import annotations

import os
from pathlib import Path


def load_env() -> None:
    root = Path(__file__).resolve().parent.parent.parent  # skills/_shared/env.py -> 项目根
    env_path = root / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key and key not in os.environ:
            os.environ[key] = value
