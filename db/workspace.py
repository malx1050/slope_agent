"""资料工作台：文件清单与统计（草稿计数来自 draft_item）。

解决：资料页需要“一个文件一行、带片段/草稿/入库计数”的数据，避免前端拼多次请求。
边界：只读查询与文件统计；草稿读写见 db/drafts.py。
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session as OrmSession


def derive_standard_level(name: str) -> str | None:
    n = name or ""
    if re.search(r"GB\s*/?\s*T?|国家标准|国标", n):
        return "国标"
    if re.search(r"JTG|JT\s*/?\s*T|JTS|行业标准", n):
        return "行标"
    if re.search(r"T\s*/\s*(CAGHP|CECS|CHTS)|团体标准", n):
        return "团标"
    if re.search(r"DB\s?\d", n):
        return "地方"
    return None


def derive_standard_no(name: str) -> str | None:
    n = name or ""
    m = re.search(r"(GB\s*/?\s*T?\s*\d[\d.\-]*|JTG\s*/?\s*T?\s*[\d.\-]+|JT\s*/?\s*T\s*[\d.\-]+|T\s*/\s*[A-Z]+\s*[\d.\-]+|DB\s?\d+[\d./T\-]*)", n)
    return m.group(1).replace(" ", "") if m else None


def chunk_code(file_id: int | None, chunk_idx: int | None) -> str:
    """片段编号：F04-C012。"""
    if file_id is None or chunk_idx is None:
        return ""
    return f"F{int(file_id):02d}-C{int(chunk_idx):03d}"


def file_rows(sess: OrmSession, library: str | None = None) -> list[dict]:
    sql = (
        "SELECT f.id, f.file_name, f.library, f.doc_type, f.project_id, f.summary, "
        "f.doc_role, f.standard_level, f.standard_no, f.pages, f.image_pages, f.image_count, "
        "f.formula_chunks, f.extract_status, f.extract_drafts, f.extract_note, f.status, f.upload_time, "
        "(SELECT COUNT(*) FROM doc_chunk c WHERE c.file_meta_id = f.id) AS chunks, "
        "(SELECT COALESCE(SUM(LENGTH(c.chunk_text)), 0) FROM doc_chunk c WHERE c.file_meta_id = f.id) AS chars, "
        "(SELECT COUNT(*) FROM slope s WHERE s.file_meta_id = f.id AND s.status = 'active') AS slopes, "
        "(SELECT COUNT(*) FROM rule_lib r WHERE r.file_meta_id = f.id AND r.status = 'active') AS rules, "
        "(SELECT COUNT(*) FROM draft_item d WHERE d.file_id = f.id AND d.published_id IS NULL AND d.status IN ('draft','approved')) AS drafts, "
        "(SELECT COUNT(*) FROM draft_item d WHERE d.file_id = f.id AND d.status = 'approved') AS approved, "
        "(SELECT COUNT(*) FROM draft_item d WHERE d.file_id = f.id AND d.status = 'rejected') AS rejected, "
        "(SELECT ct.tag_code FROM chunk_tag ct JOIN doc_chunk c ON c.id = ct.chunk_id "
        " WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1) AS role, "
        "(SELECT MAX(COALESCE(c.page_end, c.page)) FROM doc_chunk c WHERE c.file_meta_id = f.id) AS max_page "
        "FROM file_meta f"
    )
    args: dict = {}
    if library in ("rule", "doc"):
        sql += " WHERE f.library = :lib"
        args["lib"] = library
    sql += " ORDER BY f.library, f.id"
    rows = sess.execute(text(sql), args).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["chars"] = int(d.get("chars") or 0)
        d["role"] = "标准规范" if d.get("library") == "rule" else (d.get("role") or "其他")
        d["standard_level"] = d.get("standard_level") or derive_standard_level(d.get("file_name") or "")
        d["standard_no"] = d.get("standard_no") or derive_standard_no(d.get("file_name") or "")
        d["pages"] = d.get("pages") or d.get("max_page")
        if d.get("upload_time") is not None:
            d["upload_time"] = str(d["upload_time"])
        out.append(d)
    return out


def file_detail(sess: OrmSession, file_id: int) -> dict | None:
    for row in file_rows(sess, None):
        if row["id"] == file_id:
            return row
    return None
