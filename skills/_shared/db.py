"""技能脚本侧最简库访问（raw sqlite3，不依赖 SQLAlchemy）。

解决：技能以独立进程运行，用标准库 sqlite3 直连同一 SQLite 文件，读写切片、向量、规则与会话。
边界：只做连接与基础读写；向量近邻复用 db/vector.py（纯 stdlib，无 SQLAlchemy）。
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime

from _shared.env import load_env

load_env()


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _try_load_vec(conn: sqlite3.Connection) -> bool:
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return True
    except Exception:
        return False


def connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or os.environ.get("SQLITE_PATH", "data/sqlite/slope.db")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def open_store(conn: sqlite3.Connection):
    """打开向量存储（尝试 vec0，失败降级 blob），返回 (VectorStore, use_vec)。"""
    from db.vector import VectorStore

    use_vec = _try_load_vec(conn)
    vs = VectorStore(conn, use_vec)
    vs.create_table()
    return vs, use_vec


# ===== 文件 =====
def register_file(conn, file_name, file_path, project_id=None, doc_type=None, library="doc") -> int:
    existing = conn.execute("SELECT id FROM file_meta WHERE file_path = ?", (file_path,)).fetchone()
    if existing:
        return existing["id"]
    cur = conn.execute(
        "DELETE FROM outline_node WHERE file_meta_id = (SELECT MAX(id) + 1 FROM file_meta)"
    )
    cur = conn.execute(
        "INSERT INTO file_meta(file_name, file_type, file_path, project_id, doc_type, library, upload_time) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (file_name, "pdf", file_path, project_id, doc_type, library, now_iso()),
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.execute("DELETE FROM outline_node WHERE file_meta_id = ?", (new_id,))
    conn.commit()
    return new_id


# ===== 切片 =====
def record_revision(conn, entity_type, entity_id, snapshot, action="update", message=""):
    """在技能侧记一条版本（与 db/versions.py 同表同结构）。"""
    if action == "create":
        conn.execute(
            "DELETE FROM revision WHERE entity_type = ? AND entity_id = ?",
            (entity_type, entity_id),
        )
        conn.commit()
    last = conn.execute(
        "SELECT MAX(rev) FROM revision WHERE entity_type = ? AND entity_id = ?",
        (entity_type, entity_id),
    ).fetchone()[0]
    rev = int(last or 0) + 1
    conn.execute(
        "INSERT INTO revision(entity_type, entity_id, rev, action, snapshot, message, author, "
        "parent_rev, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            entity_type,
            entity_id,
            rev,
            action,
            json.dumps(snapshot, ensure_ascii=False),
            message,
            "skill",
            rev - 1 if rev > 1 else None,
            now_iso(),
        ),
    )
    conn.commit()


def insert_chunk(
    conn,
    file_meta_id,
    chunk_idx,
    chunk_text,
    project_id=None,
    page=None,
    clause=None,
    page_end=None,
    tokens=None,
    summary=None,
) -> int:
    now = now_iso()
    cur = conn.execute(
        "INSERT INTO doc_chunk(file_meta_id, chunk_idx, chunk_text, project_id, page, page_end, "
        "tokens, summary, clause, version, updated_at, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            file_meta_id,
            chunk_idx,
            chunk_text,
            project_id,
            page,
            page_end if page_end is not None else page,
            tokens,
            summary,
            clause,
            1,
            now,
            now,
        ),
    )
    conn.commit()
    chunk_id = cur.lastrowid
    record_revision(
        conn,
        "chunk",
        chunk_id,
        {
            "chunk_text": chunk_text,
            "page": page,
            "page_end": page_end,
            "tokens": tokens,
            "summary": summary,
            "clause": clause,
            "chunk_idx": chunk_idx,
        },
        action="create",
        message="解析入库",
    )
    return chunk_id


def update_chunk_summary(conn, chunk_id: int, summary: str) -> None:
    conn.execute("UPDATE doc_chunk SET summary = ? WHERE id = ?", (summary, chunk_id))
    conn.commit()


def update_file_outline(conn, file_meta_id: int, path: str) -> None:
    conn.execute("UPDATE file_meta SET outline_path = ? WHERE id = ?", (path, file_meta_id))
    conn.commit()


def update_file_summary(conn, file_meta_id: int, summary: str) -> None:
    conn.execute("UPDATE file_meta SET summary = ? WHERE id = ?", (summary, file_meta_id))
    conn.commit()


def get_chunk(conn, chunk_id):
    return conn.execute("SELECT * FROM doc_chunk WHERE id = ?", (chunk_id,)).fetchone()


def get_file(conn, file_meta_id):
    return conn.execute("SELECT * FROM file_meta WHERE id = ?", (file_meta_id,)).fetchone()


# ===== 规则 =====
def list_rules(conn, status="active"):
    return conn.execute("SELECT * FROM rule_lib WHERE status = ?", (status,)).fetchall()


# ===== 会话 =====
def list_recent_chats(conn, session_id, limit=20):
    return conn.execute(
        "SELECT * FROM chat_history WHERE session_id = ? ORDER BY id DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
