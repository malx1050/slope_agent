"""草稿与范式接口（P2）。"""

from __future__ import annotations

import json

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

from db import drafts as draft_store
from db import paradigms
from db.workspace import chunk_code, derive_standard_level, derive_standard_no

bp = Blueprint("drafts", __name__)


@bp.get("/paradigms")
def list_paradigms():
    sess = current_app.session_factory()
    try:
        return jsonify({"paradigms": paradigms.list_paradigms(sess)})
    finally:
        sess.close()


@bp.get("/drafts")
def list_drafts():
    sess = current_app.session_factory()
    try:
        file_id = request.args.get("file_id", type=int)
        target = request.args.get("target")
        status = request.args.get("status")
        rows = draft_store.list_drafts(sess, file_id=file_id, target=target, status=status)
        return jsonify({"drafts": rows})
    finally:
        sess.close()


@bp.get("/workspace/files/<int:file_id>/drafts")
def file_drafts(file_id: int):
    sess = current_app.session_factory()
    try:
        rows = draft_store.list_drafts(sess, file_id=file_id)
        counts = {"draft": 0, "approved": 0, "rejected": 0, "superseded": 0}
        by_target = {"file": 0, "rule": 0, "slope": 0, "structure": 0}
        for row in rows:
            counts[row["status"]] = counts.get(row["status"], 0) + 1
            by_target[row["target"]] = by_target.get(row["target"], 0) + 1
        return jsonify({"drafts": rows, "counts": counts, "by_target": by_target})
    finally:
        sess.close()


@bp.patch("/drafts/<int:draft_id>")
def patch_draft(draft_id: int):
    payload = request.get_json(silent=True) or {}
    sess = current_app.session_factory()
    try:
        row = draft_store.update_draft(
            sess,
            draft_id,
            payload=payload.get("payload"),
            status=payload.get("status"),
            note=payload.get("note"),
        )
        if row is None:
            return jsonify({"detail": "草稿不存在"}), 404
        return jsonify(row)
    finally:
        sess.close()


@bp.post("/drafts/<int:draft_id>/approve")
def approve(draft_id: int):
    sess = current_app.session_factory()
    try:
        row = draft_store.approve_draft(sess, draft_id)
        if row is None:
            return jsonify({"detail": "草稿不存在"}), 404
        return jsonify(row)
    finally:
        sess.close()


@bp.post("/drafts/<int:draft_id>/reject")
def reject(draft_id: int):
    payload = request.get_json(silent=True) or {}
    sess = current_app.session_factory()
    try:
        row = draft_store.reject_draft(sess, draft_id, note=payload.get("note"))
        if row is None:
            return jsonify({"detail": "草稿不存在"}), 404
        return jsonify(row)
    finally:
        sess.close()


@bp.post("/drafts/publish")
def publish():
    """只接受已通过（approved）的草稿，支持勾选批量。"""
    payload = request.get_json(silent=True) or {}
    ids = payload.get("ids") or []
    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        return jsonify({"detail": "ids 需为整数列表"}), 400
    if not ids:
        return jsonify({"detail": "没有选择条目"}), 400
    sess = current_app.session_factory()
    try:
        return jsonify({"ok": True, **draft_store.publish_drafts(sess, ids)})
    finally:
        sess.close()


@bp.post("/workspace/files/<int:file_id>/approve-all")
def approve_all(file_id: int):
    payload = request.get_json(silent=True) or {}
    publish_after = bool(payload.get("publish"))
    sess = current_app.session_factory()
    try:
        ids = draft_store.approve_all(sess, file_id)
        published = None
        if publish_after and ids:
            published = draft_store.publish_drafts(sess, ids)
        return jsonify({"ok": True, "approved": len(ids), "published": published})
    finally:
        sess.close()


@bp.post("/workspace/files/<int:file_id>/publish")
def publish_file(file_id: int):
    sess = current_app.session_factory()
    try:
        return jsonify({"ok": True, **draft_store.publish_file(sess, file_id)})
    finally:
        sess.close()


@bp.post("/rules/extract-drafts")
def extract_rule_drafts():
    """自动抽取规则 → 草稿（不入库）。"""
    payload = request.get_json(silent=True) or {}
    file_id = payload.get("file_id")
    if not file_id:
        return jsonify({"detail": "缺少 file_id"}), 400
    sess = current_app.session_factory()
    try:
        meta = sess.execute(
            text("SELECT id, file_name, library, summary FROM file_meta WHERE id = :id"),
            {"id": int(file_id)},
        ).mappings().first()
        if meta is None:
            return jsonify({"detail": "资料不存在"}), 404
        chunks = sess.execute(
            text(
                "SELECT id, chunk_idx, page, chunk_text FROM doc_chunk "
                "WHERE file_meta_id = :f ORDER BY chunk_idx LIMIT 8"
            ),
            {"f": int(file_id)},
        ).mappings().all()
        if not chunks:
            return jsonify({"detail": "这份资料还没有片段"}), 400
        cfg = current_app.settings
        from core.rules import extract, extract_heuristic

        texts = [c["chunk_text"] for c in chunks]
        fallback = False
        try:
            rules = extract(texts, cfg.summarize_base_url, cfg.summarize_model, cfg.summarize_api_key)
        except RuntimeError:
            rules = []
        if not rules:
            rules = extract_heuristic(texts)
            fallback = True
        if not rules:
            return jsonify({"detail": "没有抽到规则（模型与规则式兜底均为空）"}), 502
        level = derive_standard_level(meta["file_name"] or "")
        std_no = derive_standard_no(meta["file_name"] or "")
        count = 0
        for idx, rule in enumerate(rules or []):
            body = (rule.get("condition") or "") + (
                f"（{rule['text']}）" if rule.get("text") else ""
            )
            hit = None
            key = (rule.get("condition") or "")[:24]
            for c in chunks:
                if key and key in (c["chunk_text"] or ""):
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
            draft_store.create_draft(
                sess,
                file_id=int(file_id),
                paradigm_id="rule.judge",
                target="rule",
                title=body[:60],
                payload={
                    "rule_text": body,
                    "clause_no": rule.get("clause_no"),
                    "risk_level": rule.get("level"),
                    "hazard_type": rule.get("hazard_type"),
                    "condition_json": json.dumps(
                        {"params": rule.get("params") or {}}, ensure_ascii=False
                    ),
                    "source_spec": meta["file_name"],
                    "standard_level": level,
                    "standard_no": std_no,
                    "ordinal": idx + 1,
                    "applicable_object": rule.get("hazard_type") or "通用",
                    "conclusion": rule.get("level") or "",
                    "rule_type": "judge",
                    "file_meta_id": int(file_id),
                },
                chunk_refs=refs,
                confidence=0.6,
                note="自动抽取（规则式兜底，待审核）" if fallback else "自动抽取（待审核）",
            )
            count += 1
        return jsonify({"ok": True, "drafts": count})
    finally:
        sess.close()


@bp.post("/extract/auto")
def auto_extract():
    """手动补跑自动抽取：指定 file_id，或 all=1 跑全部规则库文件。"""
    payload = request.get_json(silent=True) or {}
    sess = current_app.session_factory()
    try:
        from db.extract_auto import run_for_file

        user_settings = getattr(current_app, "user_settings", None)
        ids = []
        if payload.get("all") == 1:
            ids = [
                r[0]
                for r in sess.execute(
                    text("SELECT id FROM file_meta WHERE library='rule' ORDER BY id")
                ).all()
            ]
        elif payload.get("file_id"):
            ids = [int(payload["file_id"])]
        if not ids:
            return jsonify({"detail": "缺少 file_id 或 all=1"}), 400
        results = [run_for_file(sess, fid, user_settings) for fid in ids]
        return jsonify({"ok": True, "results": results})
    finally:
        sess.close()


@bp.post("/drafts/commit")
def commit_drafts():
    payload = request.get_json(silent=True) or {}
    ids = payload.get("ids") or []
    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        return jsonify({"detail": "ids 需为整数列表"}), 400
    if not ids:
        return jsonify({"detail": "没有选择条目"}), 400
    sess = current_app.session_factory()
    try:
        return jsonify({"ok": True, **draft_store.commit_drafts(sess, ids)})
    finally:
        sess.close()


@bp.post("/workspace/files/<int:file_id>/commit-all")
def commit_all(file_id: int):
    payload = request.get_json(silent=True) or {}
    target = payload.get("target")
    if target not in ("rule", "slope", "info", "other_rule"):
        return jsonify({"detail": "target 需为 rule/slope/info/other_rule"}), 400
    sess = current_app.session_factory()
    try:
        return jsonify({"ok": True, **draft_store.commit_all(sess, file_id, target)})
    finally:
        sess.close()


@bp.post("/drafts/<int:draft_id>/withdraw")
def withdraw(draft_id: int):
    sess = current_app.session_factory()
    try:
        row = draft_store.withdraw_draft(sess, draft_id)
        if row is None:
            return jsonify({"detail": "该草稿没有入库记录"}), 404
        return jsonify(row)
    finally:
        sess.close()


@bp.get("/workspace/files/<int:file_id>/published")
def published(file_id: int):
    sess = current_app.session_factory()
    try:
        return jsonify({"items": draft_store.published_items(sess, file_id)})
    finally:
        sess.close()


@bp.get("/workspace/files/<int:file_id>/info-candidates")
def info_candidates(file_id: int):
    sess = current_app.session_factory()
    try:
        return jsonify({"candidates": draft_store.info_candidates(sess, file_id)})
    finally:
        sess.close()


@bp.post("/info/drafts")
def create_info_draft():
    payload = request.get_json(silent=True) or {}
    file_id = payload.get("file_id")
    chunk_id = payload.get("chunk_id")
    if not file_id or not chunk_id:
        return jsonify({"detail": "缺少 file_id 或 chunk_id"}), 400
    sess = current_app.session_factory()
    try:
        row = draft_store.create_info_draft(sess, int(file_id), int(chunk_id))
        if row is None:
            return jsonify({"detail": "片段不存在"}), 404
        return jsonify(row)
    finally:
        sess.close()


@bp.get("/workspace/files/<int:file_id>/rule-text-candidates")
def rule_text_candidates(file_id: int):
    sess = current_app.session_factory()
    try:
        return jsonify({"candidates": draft_store.other_rule_candidates(sess, file_id)})
    finally:
        sess.close()


@bp.post("/rule-text/drafts")
def create_other_rule_draft():
    payload = request.get_json(silent=True) or {}
    file_id = payload.get("file_id")
    chunk_id = payload.get("chunk_id")
    if not file_id or not chunk_id:
        return jsonify({"detail": "缺少 file_id 或 chunk_id"}), 400
    sess = current_app.session_factory()
    try:
        row = draft_store.create_other_rule_draft(sess, int(file_id), int(chunk_id))
        if row is None:
            return jsonify({"detail": "片段不存在"}), 404
        return jsonify(row)
    finally:
        sess.close()
