"""草稿库：创建、编辑、审核、入库（P2）。

规则：
- 草稿不写正式表；`approved` 才可入库（publish）。
- 入库时写正式表 + entity_chunk（片段引用）+ revision。
- 文件不自动入库，由用户单独发布。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session as OrmSession

from db.workspace import chunk_code, derive_standard_level, derive_standard_no

_RULE_COLUMNS = [
    "rule_code", "rule_text", "source_spec", "clause_no", "condition_json", "risk_level",
    "hazard_type", "hazard_code", "level_family", "level_raw", "level_norm", "level_rank",
    "confidence", "standard_level", "standard_no", "ordinal", "applicable_object", "conclusion",
    "rule_type", "file_meta_id", "status",
]
_SLOPE_COLUMNS = [
    "code", "name", "route", "station", "hazard_type", "risk_level", "level_family",
    "level_norm", "summary", "basic_info", "damage_features", "cause_mechanism",
    "stability", "risk_type", "risk_level_norm", "file_meta_id", "status", "created_at",
]
_OTHER_RULE_COLUMNS = [
    "title", "text_type", "applicable_object", "source_spec", "conclusion",
    "content", "file_id", "status", "created_at",
]
_INFO_COLUMNS = [
    "title", "info_type", "source_org", "info_date", "summary", "content",
    "file_id", "slope_id", "status", "created_at",
]
_FILE_COLUMNS = [
    "file_name", "doc_role", "standard_level", "standard_no", "project_id", "pages",
    "image_pages", "image_count", "formula_chunks", "summary",
]


def _now() -> str:
    return datetime.now(UTC).isoformat(sep=" ")


def _refs(raw) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    out = []
    for item in data:
        if isinstance(item, int):
            out.append({"chunk_id": item})
        elif isinstance(item, dict) and item.get("chunk_id"):
            out.append(item)
    return out


def create_draft(
    sess: OrmSession,
    *,
    file_id: int | None,
    paradigm_id: str,
    target: str,
    payload: dict,
    chunk_refs: list | None = None,
    title: str | None = None,
    confidence: float | None = None,
    batch_id: int | None = None,
    status: str = "draft",
    note: str | None = None,
) -> int:
    cur = sess.execute(
        text(
            "INSERT INTO draft_item (batch_id, file_id, paradigm_id, target, title, payload_json, "
            "chunk_refs, confidence, status, note, created_at, reviewed_at) "
            "VALUES (:batch_id, :file_id, :pid, :target, :title, :payload, :refs, :conf, :status, :note, :now, :reviewed)"
        ),
        {
            "batch_id": batch_id,
            "file_id": file_id,
            "pid": paradigm_id,
            "target": target,
            "title": title,
            "payload": json.dumps(payload, ensure_ascii=False),
            "refs": json.dumps(_refs(chunk_refs), ensure_ascii=False),
            "conf": confidence,
            "status": status,
            "note": note,
            "now": _now(),
            "reviewed": _now() if status in ("approved", "rejected") else None,
        },
    )
    sess.commit()
    return int(cur.lastrowid)


def _row_to_dict(row) -> dict:
    d = dict(row)
    try:
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
    except (TypeError, ValueError):
        d["payload"] = {}
    d["chunk_refs"] = _refs(d.get("chunk_refs"))
    for key in ("created_at", "reviewed_at"):
        if d.get(key) is not None:
            d[key] = str(d[key])
    return d


def get_draft(sess: OrmSession, draft_id: int) -> dict | None:
    row = sess.execute(text("SELECT * FROM draft_item WHERE id = :id"), {"id": draft_id}).mappings().first()
    return _row_to_dict(row) if row else None


def list_drafts(
    sess: OrmSession,
    *,
    file_id: int | None = None,
    target: str | None = None,
    status: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM draft_item WHERE 1=1"
    args: dict = {}
    if file_id is not None:
        sql += " AND file_id = :fid"
        args["fid"] = file_id
    if target:
        sql += " AND target = :target"
        args["target"] = target
    if status:
        sql += " AND status = :status"
        args["status"] = status
    sql += " ORDER BY id"
    rows = sess.execute(text(sql), args).mappings().all()
    return [_row_to_dict(r) for r in rows]


def update_draft(
    sess: OrmSession,
    draft_id: int,
    *,
    payload: dict | None = None,
    status: str | None = None,
    note: str | None = None,
    reviewer: str | None = None,
) -> dict | None:
    cur = get_draft(sess, draft_id)
    if cur is None:
        return None
    sets = ["payload_json = :payload"]
    args = {"id": draft_id, "payload": json.dumps(payload if payload is not None else cur["payload"], ensure_ascii=False)}
    if status is not None:
        sets.append("status = :status")
        args["status"] = status
        sets.append("reviewed_at = :reviewed")
        args["reviewed"] = _now()
    if note is not None:
        sets.append("note = :note")
        args["note"] = note
    if reviewer is not None:
        sets.append("reviewer = :reviewer")
        args["reviewer"] = reviewer
    sess.execute(text(f"UPDATE draft_item SET {', '.join(sets)} WHERE id = :id"), args)
    sess.commit()
    return get_draft(sess, draft_id)


def approve_draft(sess: OrmSession, draft_id: int, note: str | None = None) -> dict | None:
    return update_draft(sess, draft_id, status="approved", note=note)


def reject_draft(sess: OrmSession, draft_id: int, note: str | None = None) -> dict | None:
    return update_draft(sess, draft_id, status="rejected", note=note)


def approved_drafts(sess: OrmSession, file_id: int | None = None) -> list[dict]:
    return list_drafts(sess, file_id=file_id, status="approved")


def _insert_or_update(sess: OrmSession, table: str, columns: list[str], payload: dict, entity_id: int | None) -> int:
    values = {c: payload.get(c) for c in columns if c in payload}
    if entity_id:
        sets = ", ".join(f"{c} = :{c}" for c in values)
        args = dict(values, _id=entity_id)
        if sets:
            sess.execute(text(f"UPDATE {table} SET {sets} WHERE id = :_id"), args)
        return entity_id
    cols = list(values.keys())
    args = {c: values[c] for c in cols}
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})"
    cur = sess.execute(text(sql), args)
    return int(cur.lastrowid)


def _link_chunks(sess: OrmSession, entity_type: str, entity_id: int, refs: list[dict]) -> None:
    for ref in refs:
        sess.execute(
            text(
                "INSERT OR IGNORE INTO entity_chunk (entity_type, entity_id, chunk_id, quote, page, created_at) "
                "VALUES (:et, :eid, :cid, :quote, :page, :now)"
            ),
            {
                "et": entity_type,
                "eid": entity_id,
                "cid": ref["chunk_id"],
                "quote": (ref.get("quote") or "")[:2000] or None,
                "page": ref.get("page"),
                "now": _now(),
            },
        )


def sync_file_status(sess: OrmSession, file_id: int | None) -> None:
    """有任一子项已入库 → 文件 published；否则 draft。"""
    if not file_id:
        return
    total = 0
    for table in ("rule_lib", "slope", "info_item", "other_rule"):
        total += sess.execute(
            text(f"SELECT COUNT(*) FROM {table} WHERE file_id = :f AND status = 'active'")
            if table in ("info_item", "other_rule")
            else text(f"SELECT COUNT(*) FROM {table} WHERE file_meta_id = :f AND status = 'active'"),
            {"f": file_id},
        ).scalar() or 0
    sess.execute(
        text("UPDATE file_meta SET status = :st WHERE id = :id"),
        {"st": "published" if total else "draft", "id": file_id},
    )
    sess.commit()


def publish_drafts(sess: OrmSession, draft_ids: list[int]) -> dict:
    """把已通过的草稿写入正式表。只接受 approved。"""
    stats = {"published": 0, "skipped": 0, "rules": 0, "slopes": 0, "files": 0, "errors": []}
    for draft_id in draft_ids:
        draft = get_draft(sess, draft_id)
        if draft is None:
            stats["errors"].append({"id": draft_id, "error": "不存在"})
            continue
        if draft["status"] != "approved":
            stats["skipped"] += 1
            continue
        payload = draft["payload"]
        target = draft["target"]
        entity_type = "rule" if target == "rule" else "slope" if target == "slope" else target
        entity_id = payload.get("_entity_id")
        try:
            if target == "rule":
                payload.setdefault("status", "active")
                payload.setdefault("file_meta_id", draft["file_id"])
                payload.setdefault(
                    "rule_code",
                    f"R-{payload.get('standard_no') or draft['file_id'] or 'X'}-{draft_id}",
                )
                entity_id = _insert_or_update(sess, "rule_lib", _RULE_COLUMNS, payload, entity_id)
                sess.execute(text("UPDATE rule_lib SET status = 'active' WHERE id = :id"), {"id": entity_id})
                stats["rules"] += 1
            elif target == "slope":
                payload.setdefault("status", "active")
                payload.setdefault("created_at", _now())
                payload.setdefault("file_meta_id", draft["file_id"])
                entity_id = _insert_or_update(sess, "slope", _SLOPE_COLUMNS, payload, entity_id)
                sess.execute(text("UPDATE slope SET status = 'active' WHERE id = :id"), {"id": entity_id})
                for ref in draft["chunk_refs"]:
                    sess.execute(
                        text(
                            "INSERT OR IGNORE INTO slope_source (slope_id, source_type, chunk_id, node_id, "
                            "confidence, note, created_at) VALUES (:sid, 'chunk', :cid, NULL, 0.9, :note, :now)"
                        ),
                        {
                            "sid": entity_id,
                            "cid": ref["chunk_id"],
                            "note": f"p{ref.get('page') or ''}",
                            "now": _now(),
                        },
                    )
                stats["slopes"] += 1
            elif target == "other_rule":
                payload.setdefault("status", "active")
                payload.setdefault("file_id", draft["file_id"])
                payload.setdefault("created_at", _now())
                entity_id = _insert_or_update(sess, "other_rule", _OTHER_RULE_COLUMNS, payload, entity_id)
                stats["other_rule"] = stats.get("other_rule", 0) + 1
            elif target == "info":
                payload.setdefault("status", "active")
                payload.setdefault("file_id", draft["file_id"])
                payload.setdefault("created_at", _now())
                entity_id = _insert_or_update(sess, "info_item", _INFO_COLUMNS, payload, entity_id)
                stats["info"] = stats.get("info", 0) + 1
            elif target == "file":
                file_id = draft["file_id"] or entity_id
                cols = [c for c in _FILE_COLUMNS if c in payload]
                if cols:
                    values = {c: payload.get(c) for c in cols}
                    sets = ", ".join(f"{c} = :{c}" for c in cols)
                    sess.execute(
                        text(f"UPDATE file_meta SET {sets}, status = 'published' WHERE id = :id"),
                        dict(values, id=file_id),
                    )
                else:
                    sess.execute(text("UPDATE file_meta SET status = 'published' WHERE id = :id"), {"id": file_id})
                entity_id = file_id
                stats["files"] += 1
            else:
                stats["skipped"] += 1
                continue
            _link_chunks(sess, entity_type, entity_id, draft["chunk_refs"])
            sess.execute(
                text(
                    "UPDATE draft_item SET published_table = :t, published_id = :pid, status = 'approved' "
                    "WHERE id = :id"
                ),
                {"t": "rule_lib" if target == "rule" else "slope" if target == "slope" else "file_meta",
                 "pid": entity_id, "id": draft_id},
            )
            stats["published"] += 1
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响其它
            sess.rollback()
            stats["errors"].append({"id": draft_id, "error": str(exc)[:200]})
    for fid in {d.get("file_id") for d in (get_draft(sess, i) for i in draft_ids) if d}:
        sync_file_status(sess, fid)
    sess.commit()
    return stats


def publish_file(sess: OrmSession, file_id: int) -> dict:
    """文件入库：有文件草稿则按草稿，否则直接置 published。"""
    drafts = [d for d in list_drafts(sess, file_id=file_id, target="file") if d["status"] == "approved"]
    if drafts:
        return publish_drafts(sess, [d["id"] for d in drafts])
    sess.execute(text("UPDATE file_meta SET status = 'published' WHERE id = :id"), {"id": file_id})
    sess.commit()
    return {"published": 1, "files": 1, "skipped": 0, "rules": 0, "slopes": 0, "errors": []}


def ensure_file_draft(sess: OrmSession, file_id: int) -> dict | None:
    """没有文件草稿时，按 file.* 范式生成一份（仅草稿，不入库）。"""
    rows = list_drafts(sess, file_id=file_id, target="file")
    if rows:
        return rows[0]
    meta = sess.execute(
        text(
            "SELECT id, file_name, library, doc_type, project_id, summary, standard_level, "
            "standard_no, pages, image_pages, image_count, formula_chunks FROM file_meta WHERE id = :id"
        ),
        {"id": file_id},
    ).mappings().first()
    if meta is None:
        return None
    name = meta["file_name"] or ""
    level = meta["standard_level"] or derive_standard_level(name)
    role = "标准规范" if meta["library"] == "rule" else {
        "case": "勘察报告",
        "rule": "标准规范",
    }.get(meta["doc_type"] or "", "其他")
    paradigm_id = "file.standard" if meta["library"] == "rule" else "file.survey"
    draft_id = create_draft(
        sess,
        file_id=file_id,
        paradigm_id=paradigm_id,
        target="file",
        title=name,
        payload={
            "file_name": name,
            "role": role,
            "standard_level": level,
            "standard_no": meta["standard_no"] or derive_standard_no(name),
            "pages": meta["pages"],
            "image_pages": meta["image_pages"],
            "image_count": meta["image_count"],
            "formula_chunks": meta["formula_chunks"],
            "summary": meta["summary"],
        },
        confidence=0.9,
    )
    return get_draft(sess, draft_id)


def approve_all(sess: OrmSession, file_id: int | None = None) -> list[int]:
    """把待审核草稿全部通过，返回 ids。"""
    sql = "SELECT id FROM draft_item WHERE status = 'draft'"
    args = {}
    if file_id:
        sql += " AND file_id = :fid"
        args["fid"] = file_id
    ids = [r[0] for r in sess.execute(text(sql), args).all()]
    for draft_id in ids:
        approve_draft(sess, draft_id)
    return ids


def commit_drafts(sess: OrmSession, draft_ids: list[int]) -> dict:
    """一键入库：通过 + 发布一次完成。"""
    valid = []
    for draft_id in draft_ids:
        d = get_draft(sess, draft_id)
        if d is None or d.get("published_id") or d["status"] == "rejected":
            continue
        if d["status"] != "approved":
            update_draft(sess, draft_id, status="approved")
        valid.append(draft_id)
    return publish_drafts(sess, valid)


def commit_all(sess: OrmSession, file_id: int, target: str) -> dict:
    ids = [
        r[0]
        for r in sess.execute(
            text(
                "SELECT id FROM draft_item WHERE file_id = :f AND target = :t "
                "AND status IN ('draft','approved') AND published_id IS NULL ORDER BY id"
            ),
            {"f": file_id, "t": target},
        ).all()
    ]
    return commit_drafts(sess, ids)


def withdraw_draft(sess: OrmSession, draft_id: int) -> dict | None:
    d = get_draft(sess, draft_id)
    if d is None or not d.get("published_id"):
        return None
    table = d.get("published_table")
    pid = int(d["published_id"])
    if table == "rule_lib":
        sess.execute(text("UPDATE rule_lib SET status = 'draft_legacy' WHERE id = :id"), {"id": pid})
        etype = "rule"
    elif table == "slope":
        sess.execute(text("UPDATE slope SET status = 'draft_legacy' WHERE id = :id"), {"id": pid})
        etype = "slope"
    elif table == "other_rule":
        sess.execute(text("UPDATE other_rule SET status = 'draft_legacy' WHERE id = :id"), {"id": pid})
        etype = "other_rule"
    elif table == "info_item":
        sess.execute(text("UPDATE info_item SET status = 'retired' WHERE id = :id"), {"id": pid})
        etype = "info"
    else:
        return None
    sess.execute(
        text("DELETE FROM entity_chunk WHERE entity_type = :t AND entity_id = :id"),
        {"t": etype, "id": pid},
    )
    sess.execute(
        text(
            "UPDATE draft_item SET status = 'draft', published_table = NULL, "
            "published_id = NULL, reviewed_at = NULL WHERE id = :id"
        ),
        {"id": draft_id},
    )
    sess.commit()
    sync_file_status(sess, d["file_id"])
    return get_draft(sess, draft_id)


def published_items(sess: OrmSession, file_id: int) -> list[dict]:
    out: list[dict] = []
    for r in sess.execute(
        text("SELECT id, rule_code, rule_text FROM rule_lib WHERE file_meta_id = :f AND status='active' ORDER BY id"),
        {"f": file_id},
    ).mappings().all():
        out.append({"type": "规则", "id": r["id"], "title": r["rule_code"], "text": (r["rule_text"] or "")[:80]})
    for r in sess.execute(
        text("SELECT id, code, hazard_type FROM slope WHERE file_meta_id = :f AND status='active' ORDER BY id"),
        {"f": file_id},
    ).mappings().all():
        out.append({"type": "边坡", "id": r["id"], "title": r["code"], "text": r["hazard_type"] or ""})
    for r in sess.execute(
        text("SELECT id, title, info_type FROM info_item WHERE file_id = :f AND status='active' ORDER BY id"),
        {"f": file_id},
    ).mappings().all():
        out.append({"type": "其他资讯", "id": r["id"], "title": r["title"], "text": r["info_type"] or ""})
    for r in sess.execute(
        text("SELECT id, title, text_type FROM other_rule WHERE file_id = :f AND status='active' ORDER BY id"),
        {"f": file_id},
    ).mappings().all():
        out.append({"type": "其他规则文本", "id": r["id"], "title": r["title"], "text": r["text_type"] or ""})
    return out


def info_candidates(sess: OrmSession, file_id: int, limit: int = 40) -> list[dict]:
    """未被规则/边坡/资讯引用的片段，作为其他资讯候选。"""
    used: set[int] = set()
    for d in list_drafts(sess, file_id=file_id):
        for ref in d.get("chunk_refs") or []:
            used.add(int(ref["chunk_id"]))
    for r in sess.execute(
        text("SELECT chunk_id FROM entity_chunk WHERE chunk_id IN (SELECT id FROM doc_chunk WHERE file_meta_id = :f)"),
        {"f": file_id},
    ).all():
        used.add(int(r[0]))
    rows = sess.execute(
        text("SELECT id, chunk_idx, page, chunk_text FROM doc_chunk WHERE file_meta_id = :f ORDER BY chunk_idx"),
        {"f": file_id},
    ).mappings().all()
    out = []
    for r in rows:
        if r["id"] in used:
            continue
        body = (r["chunk_text"] or "").strip()
        if len(body) < 20:
            continue
        if any(mark in body[:40] for mark in ("目录", "图号", "页 ", "ICS ")):
            continue
        out.append(
            {
                "chunk_id": r["id"],
                "code": chunk_code(file_id, r["chunk_idx"]),
                "page": r["page"],
                "text": body[:160],
            }
        )
        if len(out) >= limit:
            break
    return out


def other_rule_candidates(sess: OrmSession, file_id: int, limit: int = 40) -> list[dict]:
    return info_candidates(sess, file_id, limit)


def create_other_rule_draft(sess: OrmSession, file_id: int, chunk_id: int) -> dict | None:
    row = sess.execute(
        text("SELECT id, chunk_idx, page, chunk_text FROM doc_chunk WHERE id = :id AND file_meta_id = :f"),
        {"id": chunk_id, "f": file_id},
    ).mappings().first()
    if row is None:
        return None
    body = (row["chunk_text"] or "").strip()
    title = body.split("\n")[0][:80] or body[:40]
    draft_id = create_draft(
        sess,
        file_id=file_id,
        paradigm_id="rule.misc",
        target="other_rule",
        title=title,
        payload={
            "title": title,
            "text_type": "其他",
            "applicable_object": "",
            "source_spec": "",
            "conclusion": "",
            "content": body,
            "file_id": file_id,
        },
        chunk_refs=[{"chunk_id": chunk_id, "code": chunk_code(file_id, row["chunk_idx"]), "page": row["page"], "quote": body[:160]}],
        confidence=0.6,
        note="人工加入（待审核）",
    )
    return get_draft(sess, draft_id)


def create_info_draft(sess: OrmSession, file_id: int, chunk_id: int) -> dict | None:
    row = sess.execute(
        text("SELECT id, chunk_idx, page, chunk_text FROM doc_chunk WHERE id = :id AND file_meta_id = :f"),
        {"id": chunk_id, "f": file_id},
    ).mappings().first()
    if row is None:
        return None
    body = (row["chunk_text"] or "").strip()
    title = body.split("\n")[0][:80] or body[:40]
    draft_id = create_draft(
        sess,
        file_id=file_id,
        paradigm_id="info.misc",
        target="info",
        title=title,
        payload={
            "title": title,
            "info_type": "其他",
            "source_org": "",
            "info_date": "",
            "summary": body[:200],
            "content": body,
            "file_id": file_id,
        },
        chunk_refs=[{"chunk_id": chunk_id, "code": chunk_code(file_id, row["chunk_idx"]), "page": row["page"], "quote": body[:160]}],
        confidence=0.6,
        note="人工加入（待审核）",
    )
    return get_draft(sess, draft_id)
