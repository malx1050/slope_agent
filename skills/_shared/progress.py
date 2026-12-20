"""技能子进程的进度上报。

解决：长任务（逐页解析、OCR）把进度写到文件，服务端读取后展示为行内进度。
边界：只写 JSON 小文件，失败静默；没有任务号时不做任何事。
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def report_fraction(fraction: float, message: str = "", done: int | None = None, total: int | None = None) -> None:
    """按 0~1 的比例上报，便于把读取、OCR、入库分成不同权重。"""
    task_id = os.environ.get("SLOPE_TASK_ID")
    if not task_id:
        return
    out_dir = Path(os.environ.get("SLOPE_PROGRESS_DIR", "data/progress"))
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "fraction": max(0.0, min(1.0, float(fraction))),
            "message": message,
        }
        if done is not None and total is not None:
            payload["done"] = int(done)
            payload["total"] = int(total)
        (out_dir / f"{task_id}.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


def report(done: int, total: int, message: str = "") -> None:
    if total <= 0:
        return
    report_fraction(done / total, message, done=done, total=total)


def _progress_dir() -> Path:
    return Path(os.environ.get("SLOPE_PROGRESS_DIR", "data/progress"))


def is_cancelled() -> bool:
    """主进程删除资料时写下的取消标记；技能在每页之间检查。"""
    task_id = os.environ.get("SLOPE_TASK_ID")
    if not task_id:
        return False
    return (_progress_dir() / f"{task_id}.cancel").exists()
