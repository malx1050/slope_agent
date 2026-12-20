"""向量表与近邻查询。

解决：向量分表存储（原文在 doc_chunk，向量在 doc_chunk_vec），检索先近邻后回表（对齐方案 §8.2）。
边界：只负责向量存取与近邻，不生成向量（编码由本地 bge 服务承担）。
优先用 sqlite-vec（vec0）；任何装载/建表/写入失败都自动降级为「BLOB + 纯 Python 余弦」，保证骨架可运行。
"""

from __future__ import annotations

import sqlite3
import struct

VEC_DIM = 1024  # bge-m3 / bge-large-zh 均为 1024 维


def serialize(vec: list[float]) -> bytes:
    """把浮点向量打包为 little-endian float32 blob（与 sqlite-vec serialize_float32 同格式）。"""
    return struct.pack(f"<{len(vec)}f", *vec)


def deserialize(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


def cosine(a: list[float], b: list[float]) -> float:
    """纯 Python 余弦相似度。"""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class VectorStore:
    """封装 doc_chunk_vec 的建表、写入与近邻查询。"""

    def __init__(self, conn, use_vec: bool, dim: int = VEC_DIM):
        self.conn = conn
        self.use_vec = use_vec
        self.dim = dim

    def create_table(self) -> None:
        if self.use_vec:
            try:
                # vec0：向量列 + cosine 距离；chunk 用隐式 rowid 标识
                self.conn.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS doc_chunk_vec USING vec0("
                    f"embedding float[{self.dim}] distance_metric=cosine)"
                )
                return
            except Exception:
                self.use_vec = False  # vec0 不可用，降级
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS doc_chunk_vec_blob ("
            "chunk_id INTEGER PRIMARY KEY, embedding BLOB)"
        )

    def upsert(self, chunk_id: int, embedding: list[float]) -> None:
        blob = serialize(embedding)
        if self.use_vec:
            try:
                self.conn.execute(
                    "INSERT OR REPLACE INTO doc_chunk_vec(rowid, embedding) VALUES (?, ?)",
                    (chunk_id, blob),
                )
            except Exception:
                self.conn.execute("DELETE FROM doc_chunk_vec WHERE rowid = ?", (chunk_id,))
                self.conn.execute(
                    "INSERT INTO doc_chunk_vec(rowid, embedding) VALUES (?, ?)",
                    (chunk_id, blob),
                )
        else:
            self.conn.execute(
                "INSERT OR REPLACE INTO doc_chunk_vec_blob(chunk_id, embedding) VALUES (?, ?)",
                (chunk_id, blob),
            )
        # 关键：raw sqlite3 默认开启事务，必须 commit，否则连接关闭时回滚
        self.conn.commit()

    def delete(self, chunk_id: int) -> None:
        if self.use_vec:
            self.conn.execute("DELETE FROM doc_chunk_vec WHERE rowid = ?", (chunk_id,))
        else:
            self.conn.execute("DELETE FROM doc_chunk_vec_blob WHERE chunk_id = ?", (chunk_id,))
        self.conn.commit()

    def knn(self, query_vec: list[float], top_k: int) -> list[tuple[int, float]]:
        """返回 [(chunk_id, 相似度)]，按相似度降序。"""
        if self.use_vec:
            # vec0 限制：MATCH 查询只能用 k = ?，不能再附加 LIMIT
            blob = serialize(query_vec)
            rows = self.conn.execute(
                "SELECT rowid AS chunk_id, distance FROM doc_chunk_vec "
                "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                (blob, top_k),
            ).fetchall()
            # cosine 距离 = 1 - 余弦相似度
            return [(int(r[0]), round(1.0 - float(r[1]), 6)) for r in rows]

        rows = self.conn.execute("SELECT chunk_id, embedding FROM doc_chunk_vec_blob").fetchall()
        scored = [(int(r[0]), cosine(query_vec, deserialize(r[1]))) for r in rows]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]


def _try_load_vec(conn: sqlite3.Connection) -> bool:
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except Exception:
        return False


def open_store(db_path: str) -> tuple[VectorStore, bool]:
    """以 raw sqlite3 连接打开向量存储（自动尝试 sqlite-vec，失败降级 blob），返回 (store, use_vec)。"""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    use_vec = _try_load_vec(conn)
    vs = VectorStore(conn, use_vec)
    vs.create_table()
    return vs, use_vec
