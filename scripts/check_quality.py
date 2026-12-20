"""检查每份资料的分段文本质量：CJK 占比、乱码特征、页码覆盖。

用法：
    python scripts/check_quality.py
"""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import get_settings  # noqa: E402

CJK = re.compile(r"[\u4e00-\u9fff]")
# 典型乱码：拉丁字母被映射成 CJK 兼容区、或 PUA/替换符
GARBLE = re.compile(r"[\ue000-\uf8ff\ufffd]|[\u3400-\u4dbf]")


def cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    return len(CJK.findall(text)) / len(text)


def garble_ratio(text: str) -> float:
    if not text:
        return 0.0
    return len(GARBLE.findall(text)) / len(text)


def main() -> int:
    settings = get_settings()
    conn = sqlite3.connect(settings.sqlite_path)
    rows = conn.execute(
        "SELECT f.id, f.file_name, c.chunk_text, c.page, c.page_end, c.summary "
        "FROM file_meta f JOIN doc_chunk c ON c.file_meta_id = f.id ORDER BY f.id, c.chunk_idx"
    ).fetchall()

    by_file: dict[int, dict] = {}
    for file_id, name, text, page, page_end, summary in rows:
        item = by_file.setdefault(file_id, {"name": name, "chunks": [], "text": []})
        item["chunks"].append((page, page_end, summary or ""))
        item["text"].append(text or "")

    print(f"{'ID':>3} | {'文件':<34} | 段数 | CJK占比 | 乱码占比 | 判定")
    for file_id, item in by_file.items():
        text = "\n".join(item["text"])
        cjk = cjk_ratio(text)
        garble = garble_ratio(text)
        verdict = "可用" if cjk >= 0.30 and garble < 0.02 else "需重做"
        pages = {c[0] for c in item["chunks"]}
        print(
            f"{file_id:>3} | {item['name'][:34]:<34} | {len(item['chunks']):>3} | "
            f"{cjk:6.1%} | {garble:7.2%} | {verdict}（覆盖 {len(pages)} 个起始页）"
        )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
