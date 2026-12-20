"""自动抽取（D）：解析后自动把规则/边坡转成草稿。

- 规则：全部片段分批送 LLM（默认 IMAAS），失败时规则式兜底；去重后写草稿。
- 边坡：把当前文件的边坡转成 slope 草稿（正式行置 draft_legacy）。
- 记录文件抽取状态（running/done/failed + 条数/说明）。
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session as OrmSession

from db import drafts
from db.workspace import chunk_code, derive_standard_level, derive_standard_no

BATCH_SIZE = 15


def _now() -> str:
    return datetime.now(UTC).isoformat(sep=" ")


def pick_imass(user_settings) -> dict | None:
    """优先 IMAAS 的 DeepSeek，其次 IMAAS Qwen，再次用户默认生成模型。"""
    models = []
    try:
        models = list((user_settings.data or {}).get("models") or [])
    except Exception:  # noqa: BLE001
        models = []
    imaas = [m for m in models if "ai.si.roadsdata.cn" in (m.get("base_url") or "")]
    for keyword in ("DeepSeek", "Qwen", "Paddle"):
        for m in imaas:
            if keyword.lower() in (m.get("model") or "").lower():
                return {"base_url": m["base_url"], "model": m["model"], "api_key": m.get("api_key") or ""}
    if imaas:
        m = imaas[0]
        return {"base_url": m["base_url"], "model": m["model"], "api_key": m.get("api_key") or ""}
    try:
        cfg = user_settings.model_config("gen")
        if cfg.get("base_url") and cfg.get("model"):
            return {"base_url": cfg["base_url"], "model": cfg["model"], "api_key": cfg.get("api_key") or ""}
    except Exception:  # noqa: BLE001
        pass
    return None


def _set_status(sess: OrmSession, file_id: int, status: str, drafts_count: int | None = None, note: str | None = None) -> None:
    sess.execute(
        text(
            "UPDATE file_meta SET extract_status = :st, extract_drafts = :cnt, "
            "extract_note = :note, extract_at = :now WHERE id = :id"
        ),
        {"st": status, "cnt": drafts_count, "note": (note or "")[:240] or None, "now": _now(), "id": file_id},
    )
    sess.commit()


def _norm(text_value: str) -> str:
    return re.sub(r"\s+", "", (text_value or "")).lower()


def _hazard(text_value: str) -> str:
    for word in ("滑坡", "崩塌", "泥石流", "水毁", "岩溶塌陷", "采空塌陷", "地面沉降", "地裂缝", "边坡变形"):
        if word in (text_value or ""):
            return word
    return ""


def _applicable(hazard: str, body: str) -> str:
    obj = "边坡"
    for word, label in (("危岩", "危岩体"), ("路基", "路基"), ("桥梁", "桥梁"), ("隧道", "隧道"), ("管线", "管线")):
        if word in (body or ""):
            obj = label
            break
    return f"{hazard or '通用'}·{obj}"


def _conclusion(level: str, body: str) -> str:
    if level:
        return level
    m = re.search(r"(危险性(?:较)?大|危险性中等|危险性中|危险性(?:较)?小|不稳定|欠稳定|稳定)", body or "")
    return m.group(1) if m else ""


def extract_rules_for_file(sess: OrmSession, file_id: int, llm: dict | None) -> dict:
    """全量片段批量抽取规则草稿。"""
    meta = sess.execute(
        text("SELECT id, file_name, library, summary FROM file_meta WHERE id = :id"), {"id": file_id}
    ).mappings().first()
    if meta is None:
        return {"ok": False, "error": "文件不存在"}
    chunks = sess.execute(
        text(
            "SELECT id, chunk_idx, page, chunk_text FROM doc_chunk WHERE file_meta_id = :f ORDER BY chunk_idx"
        ),
        {"f": file_id},
    ).mappings().all()
    if not chunks:
        _set_status(sess, file_id, "failed", 0, "没有片段")
        return {"ok": False, "error": "没有片段"}

    # 旧的自动草稿作废，避免重复
    sess.execute(
        text(
            "UPDATE draft_item SET status = 'superseded' WHERE file_id = :f AND target = 'rule' "
            "AND status = 'draft' AND note LIKE '自动抽取%'"
        ),
        {"f": file_id},
    )
    sess.commit()
    _set_status(sess, file_id, "running", 0, "抽取中")

    from core.rules import extract, extract_heuristic

    level = derive_standard_level(meta["file_name"] or "")
    if not level:
        summary = meta["summary"] or ""
        if "国家标准" in summary:
            level = "国标"
        elif "行业标准" in summary:
            level = "行标"
    std_no = derive_standard_no(meta["file_name"] or "")
    seen: set[str] = set()
    created = 0
    failed_batches = 0
    ordinal = 0
    total = len(chunks)
    llm_disabled = False
    for start in range(0, total, BATCH_SIZE):
        batch = chunks[start : start + BATCH_SIZE]
        texts = [c["chunk_text"] or "" for c in batch]
        rules = []
        if llm and not llm_disabled:
            try:
                rules = extract(texts, llm["base_url"], llm["model"], llm.get("api_key") or "", timeout=45)
                if not rules:
                    failed_batches += 1
            except Exception:  # noqa: BLE001 - 单批失败继续
                rules = []
                failed_batches += 1
            if failed_batches >= 2:
                llm_disabled = True
        if not rules:
            rules = extract_heuristic(texts, limit=20)
        for rule in rules:
            body = (rule.get("condition") or "") + (f"（{rule['text']}）" if rule.get("text") else "")
            key = _norm(body)
            if len(key) < 8 or key in seen:
                continue
            seen.add(key)
            ordinal += 1
            hit = None
            probe = (rule.get("condition") or "")[:24]
            for c in batch:
                if probe and probe in (c["chunk_text"] or ""):
                    hit = c
                    break
            refs = []
            if hit:
                refs.append(
                    {
                        "chunk_id": hit["id"],
                        "code": chunk_code(file_id, hit["chunk_idx"]),
                        "page": hit["page"],
                        "quote": (hit["chunk_text"] or "")[:160],
                    }
                )
            hazard = rule.get("hazard_type") or _hazard(body)
            drafts.create_draft(
                sess,
                file_id=file_id,
                paradigm_id="rule.judge",
                target="rule",
                title=body[:60],
                payload={
                    "rule_text": body,
                    "clause_no": rule.get("clause_no"),
                    "risk_level": rule.get("level"),
                    "hazard_type": hazard,
                    "condition_json": json.dumps({"params": rule.get("params") or {}}, ensure_ascii=False),
                    "source_spec": meta["file_name"],
                    "standard_level": level,
                    "standard_no": std_no,
                    "ordinal": ordinal,
                    "applicable_object": _applicable(hazard, body),
                    "conclusion": _conclusion(rule.get("level") or "", body),
                    "rule_type": "judge",
                    "file_meta_id": file_id,
                },
                chunk_refs=refs,
                confidence=0.7 if llm else 0.5,
                note="自动抽取（待审核）",
            )
            created += 1

    note = f"完成：{created} 条" + (f"，{failed_batches} 批失败已兜底" if failed_batches else "")
    _set_status(sess, file_id, "done", created, note)
    return {"ok": True, "drafts": created, "failed_batches": failed_batches}


def slopes_to_drafts(sess: OrmSession, file_id: int) -> int:
    """把文件当前的边坡（annotate 产物）转成草稿，并把正式行隐藏。"""
    rows = sess.execute(
        text("SELECT * FROM slope WHERE file_meta_id = :f AND status = 'active' ORDER BY id"), {"f": file_id}
    ).mappings().all()
    created = 0
    for row in rows:
        exists = sess.execute(
            text(
                "SELECT id FROM draft_item WHERE file_id = :f AND target='slope' "
                "AND payload_json LIKE :pat LIMIT 1"
            ),
            {"f": file_id, "pat": f'%"_entity_id": {row["id"]}%'},
        ).scalar()
        refs = [
            {"chunk_id": r[0], "page": r[1], "quote": (r[2] or "")[:160]}
            for r in sess.execute(
                text(
                    "SELECT dc.id, dc.page, dc.chunk_text FROM slope_source ss "
                    "JOIN doc_chunk dc ON dc.id = ss.chunk_id WHERE ss.slope_id = :sid LIMIT 8"
                ),
                {"sid": row["id"]},
            ).all()
        ]
        if not exists:
            hazard = row["hazard_type"] or ""
            drafts.create_draft(
                sess,
                file_id=file_id,
                paradigm_id={
                    "滑坡": "slope.landslide",
                    "崩塌": "slope.rockfall",
                    "泥石流": "slope.debris",
                    "水毁": "slope.flood",
                }.get(hazard, "slope.landslide"),
                target="slope",
                title=row["code"],
                payload={
                    "_entity_id": row["id"],
                    "code": row["code"],
                    "name": row["name"],
                    "route": row["route"],
                    "station": row["station"],
                    "hazard_type": hazard,
                    "summary": row["summary"],
                    "basic_info": row["basic_info"],
                    "damage_features": row["damage_features"],
                    "cause_mechanism": row["cause_mechanism"],
                    "stability": row["stability"],
                    "risk_type": row["risk_type"] or hazard,
                    "risk_level_norm": row["risk_level_norm"] or "待评估",
                    "file_meta_id": file_id,
                },
                chunk_refs=refs,
                confidence=0.8,
                note="自动抽取（待审核）",
            )
            created += 1
        sess.execute(text("UPDATE slope SET status = 'draft_legacy' WHERE id = :id"), {"id": row["id"]})
    sess.commit()
    return created


def run_for_file(sess: OrmSession, file_id: int, user_settings) -> dict:
    """解析后入口：按库自动抽取。"""
    meta = sess.execute(
        text("SELECT library FROM file_meta WHERE id = :id"), {"id": file_id}
    ).mappings().first()
    if meta is None:
        return {"ok": False, "error": "文件不存在"}
    result: dict = {"file_id": file_id}
    if meta["library"] == "rule":
        llm = pick_imass(user_settings)
        result.update(extract_rules_for_file(sess, file_id, llm))
        result["llm"] = (llm or {}).get("model")
    else:
        result["slopes"] = slopes_to_drafts(sess, file_id)
        result["info"] = info_to_drafts(sess, file_id)
    return result


_INFO_HINTS = ("通知", "公告", "制度", "管理办法", "办法", "新闻", "资讯", "监测报告")


def info_to_drafts(sess: OrmSession, file_id: int, limit: int = 5) -> int:
    """从“通知/制度/新闻/监测”类章节生成其他资讯草稿。"""
    rows = sess.execute(
        text(
            "SELECT id, chunk_idx, page, chunk_text FROM doc_chunk WHERE file_meta_id = :f "
            "ORDER BY chunk_idx"
        ),
        {"f": file_id},
    ).mappings().all()
    created = 0
    for r in rows:
        body = (r["chunk_text"] or "").strip()
        if len(body) < 30 or len(body) > 1200:
            continue
        if not any(h in body[:60] or h in body for h in _INFO_HINTS):
            continue
        info_type = "其他"
        for word in ("通知", "制度", "新闻", "监测"):
            if word in body[:80]:
                info_type = word
                break
        title = body.split("\n")[0][:80] or body[:40]
        drafts.create_draft(
            sess,
            file_id=file_id,
            paradigm_id="info.misc",
            target="info",
            title=title,
            payload={
                "title": title,
                "info_type": info_type,
                "source_org": "",
                "info_date": "",
                "summary": body[:200],
                "content": body,
                "file_id": file_id,
            },
            chunk_refs=[{"chunk_id": r["id"], "code": chunk_code(file_id, r["chunk_idx"]), "page": r["page"], "quote": body[:160]}],
            confidence=0.5,
            note="自动抽取（待审核）",
        )
        created += 1
        if created >= limit:
            break
    sess.commit()
    return created
