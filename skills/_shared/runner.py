"""技能脚本侧共用：参数解析、结果包装、异常兜底与退出码映射。

解决：让每个技能统一「命令行参数进、JSON 出」，退出码表达成败（0 成功 / 2 缺参数 / 其余失败，对齐方案 §4.3）。
边界：只负责包装与退出码，业务逻辑在技能 run.py；标准输出只输出一份 JSON，调试走标准错误。
"""

from __future__ import annotations

import json
import sys
import time
import traceback


class MissingArgs(Exception):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(",".join(missing))


def main(handler, argv=None) -> None:
    # 强制 UTF-8 输出，避免 Windows 管道默认 GBK 导致 JSON 乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    argv = list(sys.argv[1:] if argv is None else argv)
    start = time.monotonic()

    def emit(payload: dict, code: int) -> None:
        # 标准输出只留一份 JSON（对齐方案 §7.2）
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(code)

    try:
        data = handler(argv)
    except MissingArgs as e:
        emit(
            {
                "status": "need_input",
                "exit_code": 2,
                "data": {"missing": e.missing},
                "stderr_digest": "",
                "cost_ms": int((time.monotonic() - start) * 1000),
            },
            2,
        )
    except Exception as e:  # noqa: BLE001
        emit(
            {
                "status": "failed",
                "exit_code": 1,
                "data": {"error": type(e).__name__, "message": str(e)},
                "stderr_digest": traceback.format_exc(limit=3)[-400:],
                "cost_ms": int((time.monotonic() - start) * 1000),
            },
            1,
        )
    else:
        if data is None:
            data = {}
        if not isinstance(data, dict):
            data = {"result": data}
        emit(
            {
                "status": "ok",
                "exit_code": 0,
                "data": data,
                "stderr_digest": "",
                "cost_ms": int((time.monotonic() - start) * 1000),
            },
            0,
        )
