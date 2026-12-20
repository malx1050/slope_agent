"""按已有大纲重建「文件 → 章 → 节 → 条 → 片段」树。

用法：
    python scripts/build_outline_tree.py            # 全部有提纲的文件
    python scripts/build_outline_tree.py 3          # 只处理某个文件 id
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills"))

from _shared import outline_tree  # noqa: E402

from core.config import get_settings  # noqa: E402
from db.vector import VectorStore  # noqa: E402


def main() -> int:
    only = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
    settings = get_settings()
    conn = sqlite3.connect(settings.sqlite_path, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    except Exception as exc:  # noqa: BLE001
        print(f"sqlite-vec 不可用：{exc}")
    store = VectorStore(conn, True)

    rows = conn.execute(
        "SELECT id, file_name, outline_path FROM file_meta WHERE outline_path IS NOT NULL"
    ).fetchall()
    for file_id, name, outline_path in rows:
        if only and file_id != only:
            continue
        path = Path(outline_path)
        if not path.exists():
            print(f"跳过 {name}：提纲文件不存在 {outline_path}")
            continue
        outline = json.loads(path.read_text(encoding="utf-8"))
        result = outline_tree.build(conn, store, file_id, outline.get("sections") or [])
        outline["sections"] = result["sections"]
        path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
        level2 = conn.execute(
            "SELECT COUNT(*) FROM outline_node WHERE file_meta_id = ? AND level = 2", (file_id,)
        ).fetchone()[0]
        level3 = conn.execute(
            "SELECT COUNT(*) FROM outline_node WHERE file_meta_id = ? AND level = 3", (file_id,)
        ).fetchone()[0]
        print(
            f"{name}: 章 {result['nodes'] - level2 - level3} / 节 {level2} / 条 {level3} / 片段 {result['chunks']}"
        )
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
