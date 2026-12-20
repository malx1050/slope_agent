"""给缺失向量的片段补建检索向量。

用法：
    python scripts/reindex.py            # 只补缺失的
    python scripts/reindex.py --all      # 全部重算

解决：编码服务当时没起来、或旧数据入库时跳过了向量，导致 rag_retrieve 一条都检不到。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills"))

from _shared import embed  # noqa: E402

from core.config import get_settings  # noqa: E402
from db.vector import VectorStore  # noqa: E402


def main() -> int:
    rebuild = "--all" in sys.argv
    settings = get_settings()
    conn = sqlite3.connect(settings.sqlite_path)
    conn.enable_load_extension(True)
    try:
        import sqlite_vec

        sqlite_vec.load(conn)
    except Exception as exc:  # noqa: BLE001
        print(f"sqlite-vec 不可用：{exc}")
    conn.enable_load_extension(False)

    store = VectorStore(conn, True)
    store.create_table()

    if rebuild:
        conn.execute("DELETE FROM doc_chunk_vec")
        conn.commit()
        rows = conn.execute("SELECT id, chunk_text FROM doc_chunk ORDER BY id").fetchall()
    else:
        rows = conn.execute(
            "SELECT id, chunk_text FROM doc_chunk WHERE id NOT IN (SELECT rowid FROM doc_chunk_vec)"
        ).fetchall()

    print(f"待补向量：{len(rows)} 条")
    done = 0
    for start in range(0, len(rows), 16):
        batch = rows[start : start + 16]
        vecs = embed.embed_texts([row[1] for row in batch])
        if len(vecs) != len(batch):
            print(f"第 {start + 1} 批编码失败，停止（已补 {done} 条）")
            break
        for (chunk_id, _text), vec in zip(batch, vecs, strict=True):
            store.upsert(chunk_id, vec)
        done += len(batch)
        print(f"  已补 {done}/{len(rows)}")
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM doc_chunk_vec").fetchone()[0]
    print(f"完成：本次 {done} 条，向量表共 {total} 条")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
