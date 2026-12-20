"""幂等建表与规则导入。

解决：以模型定义生成建表（五业务表 + 切片表），初始化向量表，支持规则种子导入。幂等可重复执行。
边界：只做建表与导入，不含运行时读写。
用法：python -m db.init_db [--rules path/to/rules.json]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sqlalchemy import inspect, text

from core.config import get_settings
from db.engine import make_engine, make_session_factory
from db.models import Base
from db.repo import add_rule
from db.vector import open_store

# 旧库补列：create_all 不会给已存在的表加字段
_ADDED_COLUMNS = {
    "doc_chunk": [
        ("node_id", "INTEGER"),
        ("version", "INTEGER DEFAULT 1"),
        ("updated_at", "DATETIME"),
        ("page_end", "INTEGER"),
        ("tokens", "INTEGER"),
        ("summary", "TEXT"),
    ],
    "file_meta": [
        ("summary", "TEXT"),
        ("library", "VARCHAR(16) DEFAULT 'doc'"),
        ("outline_path", "VARCHAR(255)"),
        ("standard_level", "VARCHAR(16)"),
        ("doc_role", "VARCHAR(32)"),
        ("standard_no", "VARCHAR(64)"),
        ("pages", "INTEGER"),
        ("image_pages", "INTEGER"),
        ("image_count", "INTEGER"),
        ("formula_chunks", "INTEGER"),
        ("extract_status", "VARCHAR(16)"),
        ("extract_drafts", "INTEGER"),
        ("extract_note", "VARCHAR(255)"),
        ("extract_at", "DATETIME"),
        ("status", "VARCHAR(16) DEFAULT 'active'"),
    ],
    "rule_lib": [
        ("standard_level", "VARCHAR(16)"),
        ("doc_role", "VARCHAR(32)"),
        ("standard_no", "VARCHAR(64)"),
        ("ordinal", "INTEGER"),
        ("applicable_object", "VARCHAR(128)"),
        ("conclusion", "VARCHAR(255)"),
        ("rule_type", "VARCHAR(16)"),
    ],
    "slope": [
        ("basic_info", "TEXT"),
        ("damage_features", "TEXT"),
        ("cause_mechanism", "TEXT"),
        ("stability", "TEXT"),
        ("risk_type", "VARCHAR(32)"),
        ("risk_level_norm", "VARCHAR(16)"),
    ],
    "session": [
        ("title", "VARCHAR(120)"),
    ],
}


def _migrate(engine) -> list[str]:
    """对已有库补齐新增列，返回实际执行的语句描述。"""
    applied: list[str] = []
    insp = inspect(engine)
    for table, columns in _ADDED_COLUMNS.items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in columns:
            if name in existing:
                continue
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
            applied.append(f"{table}.{name}")
    return applied


def ensure_views(engine) -> dict:
    """多视图层就绪：补列 + 字典/等级映射种子 + SQL 视图 + 规则标注回填。

    幂等，可在每次启动时调用；失败不阻断服务（视图缺失只影响知识库多视图页）。
    """
    from db import views as view_layer

    summary: dict = {"migrate": {}, "backfill": {}}
    applied = _migrate(engine)
    summary["migrate"]["columns"] = applied
    summary["migrate"].update(view_layer.migrate(engine))
    try:
        from db import paradigms as paradigm_layer

        summary["migrate"]["paradigms"] = paradigm_layer.migrate(engine)
    except Exception as exc:  # noqa: BLE001
        summary["migrate"]["paradigms"] = {"error": str(exc)[:200]}
    SessionLocal = make_session_factory(engine)
    with SessionLocal() as sess:
        summary["backfill"] = view_layer.backfill_rules(sess)
        try:
            from db.annotate import annotate_pending

            summary["annotate"] = annotate_pending(sess)
        except Exception as exc:  # noqa: BLE001 - 标注失败不影响启动
            summary["annotate"] = {"error": str(exc)[:200]}
    return summary


def init_db(rules_path: str | None = None) -> dict:
    settings = get_settings()
    engine, _ = make_engine(settings)
    Base.metadata.create_all(engine)
    applied = _migrate(engine)
    from db import views as view_layer

    view_layer.migrate(engine)

    # 向量表走 raw sqlite3（自动尝试 sqlite-vec，失败降级 blob）
    vs, use_vec = open_store(settings.sqlite_path)
    vs.conn.close()

    summary = {
        "tables": sorted(Base.metadata.tables.keys()) + ["doc_chunk_vec"],
        "vec_loaded": use_vec,
        "migrated": applied,
        "rules_imported": 0,
    }

    if rules_path:
        SessionLocal = make_session_factory(engine)
        with SessionLocal() as sess:
            data = json.loads(Path(rules_path).read_text(encoding="utf-8"))
            rows = data if isinstance(data, list) else data.get("rules", [])
            for r in rows:
                add_rule(
                    sess,
                    rule_code=r.get("rule_code", ""),
                    rule_text=r.get("rule_text", ""),
                    source_spec=r.get("source_spec"),
                    clause_no=r.get("clause_no"),
                    condition_json=json.dumps(r["condition"])
                    if isinstance(r.get("condition"), (dict, list))
                    else r.get("condition_json"),
                    risk_level=r.get("risk_level"),
                    status=r.get("status", "active"),
                )
            summary["rules_imported"] = len(rows)

    SessionLocal = make_session_factory(engine)
    with SessionLocal() as sess:
        summary["backfill"] = view_layer.backfill_rules(sess)
        try:
            from db.annotate import annotate_pending

            summary["annotate"] = annotate_pending(sess)
        except Exception as exc:  # noqa: BLE001 - 标注失败不影响启动
            summary["annotate"] = {"error": str(exc)[:200]}
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="幂等建表与规则导入")
    parser.add_argument("--rules", help="规则种子 JSON 路径")
    args = parser.parse_args()
    summary = init_db(args.rules)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
