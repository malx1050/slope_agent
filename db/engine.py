"""数据库连接、PRAGMA 与 sqlite-vec 扩展装载。

解决：统一提供 SQLAlchemy engine 与 session 工厂，连接时开启 WAL、外键、busy_timeout，并尽力装载 sqlite-vec。
边界：只负责连接与 PRAGMA，不含业务规则与读写封装（见 repo.py / vector.py）。
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from core.config import Settings


def _load_vec_extension(dbapi_conn) -> bool:
    """尝试装载 sqlite-vec 扩展，成功返回 True，失败返回 False（调用方降级）。"""
    try:
        import sqlite_vec

        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        return True
    except Exception:
        return False


def make_engine(settings: Settings):
    path = Path(settings.sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{path}",
        echo=False,
        future=True,
        connect_args={"check_same_thread": False},
    )
    vec_loaded = {"ok": False}

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
        vec_loaded["ok"] = _load_vec_extension(dbapi_conn)
        cur.close()

    return engine, vec_loaded


def make_session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
