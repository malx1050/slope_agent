"""知识库接口：目录、详情、编辑、删除与版本（Flask 蓝图）。"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file
from sqlalchemy import select, text

from core.tree_rag import DEFAULT_PROJECT, TYPE_LABELS, build_tree, lexical_search
from db.models import ChunkVersion, DocChunk, FileMeta
from db.workspace import chunk_code

bp = Blueprint("knowledge", __name__)


def _drop_vector(chunk_id: int) -> None:
    """文本改动后让旧向量失效，避免检索命中过期内容。"""
    try:
        from db.vector import open_store

        store, _ = open_store(current_app.settings.sqlite_path)
        try:
            store.delete(chunk_id)
        finally:
            store.conn.close()
    except Exception:  # noqa: BLE001 - 向量删不掉不影响主流程
        pass


CN_DIGITS = "零一二三四五六七八九"


def _cn_number(text: str) -> str:
    """把「第3章 / 第12节」换成中文数字，前端直接显示。"""
    import re as _re

    def repl(match):
        num = int(match.group(1))
        if num <= 10:
            return CN_DIGITS[num] if num < 10 else "十"
        if num < 20:
            return "十" + CN_DIGITS[num % 10]
        if num >= 100:
            return str(num)
        tens, ones = divmod(num, 10)
        return CN_DIGITS[tens] + "十" + (CN_DIGITS[ones] if ones else "")

    return _re.sub(r"第(\d+)([章节条])", lambda m: "第" + repl(m) + m.group(2), text)


def _outline_children(sess, file_id: int) -> list[dict] | None:
    from db.models import OutlineNode

    if not sess.scalar(select(DocChunk.id).where(DocChunk.file_meta_id == file_id).limit(1)):
        return None
    nodes = sess.scalars(
        select(OutlineNode).where(OutlineNode.file_meta_id == file_id).order_by(OutlineNode.id)
    ).all()
    if not nodes:
        return None
    chunks = sess.scalars(
        select(DocChunk).where(DocChunk.file_meta_id == file_id).order_by(DocChunk.chunk_idx)
    ).all()
    by_parent: dict = {}
    for node in nodes:
        by_parent.setdefault(node.parent_id, []).append(node)
    chunk_by_node: dict = {}
    for chunk in chunks:
        chunk_by_node.setdefault(chunk.node_id, []).append(chunk)

    counter = {"index": 0}

    def build(node) -> dict:
        kind = {1: "chapter", 2: "section", 3: "clause"}.get(node.level, "section")
        children = [build(child) for child in by_parent.get(node.id, [])]
        for chunk in chunk_by_node.get(node.id, []):
            counter["index"] += 1
            children.append(
                {
                    "kind": "chunk",
                    "chunk_id": chunk.id,
                    "index": counter["index"],
                    "label": f"片段 {counter['index']}",
                    "page": chunk.page,
                    "page_end": chunk.page_end,
                    "tokens": chunk.tokens,
                    "summary": chunk.summary or "",
                    "text": (chunk.chunk_text or "")[:60],
                }
            )
        return {
            "kind": kind,
            "nid": node.id,
            "label": _cn_number(f"{node.number} {node.title}".strip()),
            "summary": node.summary or "",
            "children": children,
            "chunks": sum(1 for child in children if child["kind"] == "chunk"),
        }

    return [build(node) for node in by_parent.get(None, [])]


@bp.get("/knowledge/tree")
def knowledge_tree():
    project_id = request.args.get("project_id") or None
    library = (request.args.get("library") or "").strip() or None
    published_only = request.args.get("published") == "1"
    sess = current_app.session_factory()
    try:
        tree = build_tree(sess, library=library, project_id=project_id, published_only=published_only)
        for node in tree.get("children") or []:
            if node.get("kind") != "file":
                continue
            children = _outline_children(sess, node.get("file_id") or 0)
            if children:
                node["children"] = children
    finally:
        sess.close()

    # 正在解析的资料带上进度，前端直接画成行内进度条
    parsing = {}
    for task in current_app.task_store.active():
        key = (task.get("project") or "", task.get("file") or "")
        parsing[key] = {
            "progress": task.get("progress", 0),
            "message": task.get("message") or "正在解析",
            "done_pages": task.get("done_pages"),
            "total_pages": task.get("total_pages"),
        }

    if parsing:
        for node in tree.get("children") or []:
            if node.get("kind") != "file":
                continue
            info = parsing.get(("", node.get("label") or ""))
            if info is None:
                info = next(
                    (v for k, v in parsing.items() if k[1] == node.get("label")),
                    None,
                )
            if info:
                node["parsing"] = info

    return jsonify(tree)


@bp.get("/knowledge/parsing")
def knowledge_parsing():
    """轻量接口：只返回正在解析的资源进度，供前端增量更新行内进度条。"""
    tasks = []
    for task in current_app.task_store.active():
        tasks.append(
            {
                "task_id": task.get("task_id"),
                "project": task.get("project") or "",
                "file": task.get("file") or "",
                "status": task.get("status"),
                "progress": task.get("progress", 0),
                "message": task.get("message"),
                "done_pages": task.get("done_pages"),
                "total_pages": task.get("total_pages"),
            }
        )
    return jsonify({"tasks": tasks})




@bp.get("/knowledge/tasks")
def knowledge_tasks():
    return jsonify({"tasks": current_app.task_store.all()})


@bp.post("/knowledge/tasks/<task_id>/cancel")
def cancel_task(task_id: str):
    if not current_app.task_store.cancel(task_id):
        return jsonify({"detail": "任务不存在或已结束"}), 404
    return jsonify({"ok": True, "task": current_app.task_store.get(task_id)})


@bp.delete("/knowledge/tasks/<task_id>")
def delete_task(task_id: str):
    if not current_app.task_store.remove(task_id):
        return jsonify({"detail": "任务不存在"}), 404
    return jsonify({"ok": True})


@bp.post("/knowledge/parsing/cancel")
def cancel_parsing():
    """终止当前所有排队/解析中的任务（不删除已上传文件）。"""
    ids = [t["task_id"] for t in current_app.task_store.active()]
    cancelled = sum(1 for task_id in ids if current_app.task_store.cancel(task_id))
    return jsonify({"cancelled": cancelled, "remaining": len(current_app.task_store.active())})

@bp.get("/knowledge/files/<int:file_id>")
def knowledge_file(file_id: int):
    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        chunks = list(
            sess.scalars(
                select(DocChunk)
                .where(DocChunk.file_meta_id == file_id)
                .order_by(DocChunk.chunk_idx, DocChunk.id)
            )
        )
        return jsonify(
            {
                "id": meta.id,
                "file_name": meta.file_name,
                "project": meta.project_id or DEFAULT_PROJECT,
                "doc_type": TYPE_LABELS.get(meta.doc_type or "", "其他资料"),
                "library": meta.library or "doc",
                "file_type": meta.file_type,
                "summary": meta.summary,
                "upload_time": meta.upload_time.isoformat() if meta.upload_time else None,
                "chunks": [
                    {
                        "id": c.id,
                        "chunk_idx": c.chunk_idx,
                        "code": chunk_code(c.file_meta_id, c.chunk_idx),
                        "text": c.chunk_text,
                        "summary": c.summary,
                        "page": c.page,
                        "page_end": c.page_end,
                        "tokens": c.tokens,
                        "clause": c.clause,
                        "version": c.version or 1,
                        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                    }
                    for c in chunks
                ],
            }
        )
    finally:
        sess.close()


@bp.get("/knowledge/files/<int:file_id>/outline")
def get_outline(file_id: int):
    """返回这份资料的结构化提纲（章节 → 概要 → 出处页码 → 片段）。"""
    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        path = (meta.outline_path or "").strip()
        if not path:
            return jsonify({"detail": "这份资料还没有提纲"}), 404
        file_path = Path(path)
        if not file_path.is_absolute():
            file_path = Path(current_app.root_path) / path
        if not file_path.exists():
            return jsonify({"detail": "提纲文件已丢失"}), 404
        return jsonify(json.loads(file_path.read_text(encoding="utf-8")))
    finally:
        sess.close()


@bp.post("/knowledge/files/<int:file_id>/summarize")
def resummarize_file(file_id: int):
    """给已有资料重新生成段落梗概（模型不可用时不动原数据）。"""
    from utils.summarize import summarize_batch

    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        chunks = list(
            sess.scalars(
                select(DocChunk)
                .where(DocChunk.file_meta_id == file_id)
                .order_by(DocChunk.chunk_idx)
            )
        )
        if not chunks:
            return jsonify({"detail": "这份资料还没有段落"}), 400
        texts = [c.chunk_text for c in chunks]
    finally:
        sess.close()

    cfg = current_app.settings
    summaries = summarize_batch(
        texts, cfg.summarize_base_url, cfg.summarize_model, cfg.summarize_api_key
    )
    if summaries is None:
        return jsonify({"detail": "整理模型不可用，未修改任何梗概"}), 502

    sess = current_app.session_factory()
    try:
        updated = 0
        for chunk, summary in zip(chunks, summaries, strict=True):
            row = sess.get(DocChunk, chunk.id)
            if row is not None and summary:
                row.summary = summary
                updated += 1
        meta = sess.get(FileMeta, file_id)
        if meta is not None and summaries:
            first, last = chunks[0], chunks[-1]
            cover = (
                f"第 {first.page}–{last.page_end or last.page} 页"
                if first.page != (last.page_end or last.page)
                else f"第 {first.page} 页"
            )
            meta.summary = f"{summaries[0]}（共 {len(chunks)} 段，覆盖{cover}）"
        sess.commit()
    finally:
        sess.close()
    return jsonify({"file_id": file_id, "chunks": updated})


@bp.get("/knowledge/files/<int:file_id>/pdf")
def knowledge_file_pdf(file_id: int):
    """直接返回上传的原 PDF，供前端内嵌预览。"""
    from flask import send_file

    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None or not meta.file_path:
            return jsonify({"detail": "找不到这份资料"}), 404
        path = Path(meta.file_path)
    finally:
        sess.close()

    if not path.is_file():
        return jsonify({"detail": "原文件已不在磁盘上"}), 404
    as_download = request.args.get("download") == "1"
    return send_file(
        path,
        mimetype="application/pdf",
        as_attachment=as_download,
        download_name=path.name,
    )




@bp.get("/knowledge/files/<int:file_id>/chunk-links")
def chunk_links(file_id: int):
    """片段 → 引用它的已入库实体 / 草稿（PDF 查看器过滤用）。"""
    sess = current_app.session_factory()
    try:
        published = {}
        rows = sess.execute(
            text(
                "SELECT ec.chunk_id, ec.entity_type, ec.entity_id, "
                "COALESCE(r.rule_code, sl.code, '') AS title "
                "FROM entity_chunk ec "
                "LEFT JOIN rule_lib r ON ec.entity_type='rule' AND r.id = ec.entity_id "
                "LEFT JOIN slope sl ON ec.entity_type='slope' AND sl.id = ec.entity_id "
                "WHERE ec.chunk_id IN (SELECT id FROM doc_chunk WHERE file_meta_id = :f) "
                "AND ((ec.entity_type='rule' AND r.status='active') "
                "     OR (ec.entity_type='slope' AND sl.status='active'))"
            ),
            {"f": file_id},
        ).mappings().all()
        for r in rows:
            published.setdefault(str(r["chunk_id"]), []).append(
                {"type": r["entity_type"], "id": r["entity_id"], "title": r["title"]}
            )
        drafts = {}
        drows = sess.execute(
            text("SELECT chunk_refs, title, target FROM draft_item WHERE file_id = :f AND status != 'superseded'"),
            {"f": file_id},
        ).mappings().all()
        for r in drows:
            try:
                refs = json.loads(r["chunk_refs"] or "[]")
            except (TypeError, ValueError):
                refs = []
            for ref in refs:
                cid = str(ref.get("chunk_id") or "")
                if cid:
                    drafts.setdefault(cid, []).append(
                        {"type": r["target"], "title": r["title"] or ""}
                    )
        return jsonify({"published": published, "drafts": drafts})
    finally:
        sess.close()


@bp.get("/knowledge/chunks/<int:chunk_id>")
def knowledge_chunk(chunk_id: int):
    sess = current_app.session_factory()
    try:
        row = sess.get(DocChunk, chunk_id)
        if row is None:
            return jsonify({"detail": "找不到资料片段"}), 404
        meta = sess.get(FileMeta, row.file_meta_id)
        return jsonify(
            {
                "chunk_id": row.id,
                "chunk_idx": row.chunk_idx,
                "code": chunk_code(row.file_meta_id, row.chunk_idx),
                "text": row.chunk_text,
                "summary": row.summary,
                "page": row.page,
                "page_end": row.page_end,
                "tokens": row.tokens,
                "clause": row.clause,
                "version": row.version or 1,
                "file_id": row.file_meta_id,
                "file_name": meta.file_name if meta else None,
            }
        )
    finally:
        sess.close()


@bp.put("/knowledge/chunks/<int:chunk_id>")
def update_chunk(chunk_id: int):
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    if not text:
        return jsonify({"detail": "内容不能为空"}), 400

    sess = current_app.session_factory()
    try:
        row = sess.get(DocChunk, chunk_id)
        if row is None:
            return jsonify({"detail": "找不到资料片段"}), 404

        from db import versions

        # 老数据没有历史时，先把当前状态记成初始版本，保证能回滚
        if not versions.history(sess, "chunk", row.id, limit=1):
            versions.record(sess, "chunk", row.id, versions.snapshot_of(row), "create", "初始版本")

        # 先留旧版本，再更新正文
        sess.add(
            ChunkVersion(
                chunk_id=row.id,
                version=row.version or 1,
                chunk_text=row.chunk_text,
                note=body.get("note") or "编辑前快照",
            )
        )
        row.chunk_text = text
        row.version = (row.version or 1) + 1
        sess.commit()
        versions.record(
            sess,
            "chunk",
            row.id,
            versions.snapshot_of(row),
            "update",
            body.get("note") or "人工修改正文",
        )
        result = {"chunk_id": row.id, "version": row.version, "text": row.chunk_text}
    finally:
        sess.close()

    _drop_vector(chunk_id)
    return jsonify(result)


@bp.delete("/knowledge/chunks/<int:chunk_id>")
def delete_chunk(chunk_id: int):
    sess = current_app.session_factory()
    try:
        row = sess.get(DocChunk, chunk_id)
        if row is None:
            return jsonify({"detail": "找不到资料片段"}), 404
        from db import versions

        versions.record(sess, "chunk", row.id, versions.snapshot_of(row), "delete", "删除片段")
        sess.query(ChunkVersion).filter(ChunkVersion.chunk_id == chunk_id).delete()
        sess.delete(row)
        sess.commit()
    finally:
        sess.close()

    _drop_vector(chunk_id)
    return jsonify({"deleted": chunk_id})


@bp.delete("/knowledge/files/<int:file_id>")
def delete_file(file_id: int):
    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        # 先取消仍在跑的任务，避免删完后被后台写回
        cancelled = current_app.task_store.cancel_by_file(
            meta.project_id or "", meta.file_name or ""
        )
        chunk_ids = [
            c.id for c in sess.scalars(select(DocChunk).where(DocChunk.file_meta_id == file_id))
        ]
        path = meta.file_path
        from db import versions

        versions.record(sess, "file", meta.id, versions.snapshot_of(meta), "delete", "删除资料")
        for cid in chunk_ids:
            sess.query(ChunkVersion).filter(ChunkVersion.chunk_id == cid).delete()
        sess.query(DocChunk).filter(DocChunk.file_meta_id == file_id).delete()
        sess.delete(meta)
        sess.commit()
    finally:
        sess.close()

    for cid in chunk_ids:
        _drop_vector(cid)

    # 磁盘文件只删上传目录里的副本，避免误删外部路径
    try:
        p = Path(path)
        if p.is_file() and p.resolve().is_relative_to(Path(current_app.settings.upload_dir).resolve()):
            p.unlink()
    except Exception:  # noqa: BLE001
        pass

    return jsonify(
        {"deleted": file_id, "chunks": len(chunk_ids), "cancelled_tasks": cancelled}
    )


@bp.get("/knowledge/chunks/<int:chunk_id>/versions")
def chunk_versions(chunk_id: int):
    sess = current_app.session_factory()
    try:
        row = sess.get(DocChunk, chunk_id)
        if row is None:
            return jsonify({"detail": "找不到资料片段"}), 404
        history = list(
            sess.scalars(
                select(ChunkVersion)
                .where(ChunkVersion.chunk_id == chunk_id)
                .order_by(ChunkVersion.version.desc())
            )
        )
        return jsonify(
            {
                "chunk_id": chunk_id,
                "current": {"version": row.version or 1, "text": row.chunk_text},
                "history": [
                    {
                        "version": h.version,
                        "text": h.chunk_text,
                        "note": h.note,
                        "created_at": h.created_at.isoformat() if h.created_at else None,
                    }
                    for h in history
                ],
            }
        )
    finally:
        sess.close()


@bp.post("/knowledge/chunks/<int:chunk_id>/restore")
def restore_chunk(chunk_id: int):
    body = request.get_json(silent=True) or {}
    version = body.get("version")
    if version is None:
        return jsonify({"detail": "缺少 version"}), 400

    sess = current_app.session_factory()
    try:
        row = sess.get(DocChunk, chunk_id)
        if row is None:
            return jsonify({"detail": "找不到资料片段"}), 404
        target = sess.scalars(
            select(ChunkVersion).where(
                ChunkVersion.chunk_id == chunk_id, ChunkVersion.version == int(version)
            )
        ).first()
        if target is None:
            return jsonify({"detail": "找不到这个历史版本"}), 404

        sess.add(
            ChunkVersion(
                chunk_id=row.id,
                version=row.version or 1,
                chunk_text=row.chunk_text,
                note=f"回滚到 v{version} 前的快照",
            )
        )
        row.chunk_text = target.chunk_text
        row.version = (row.version or 1) + 1
        sess.commit()
        result = {"chunk_id": row.id, "version": row.version, "text": row.chunk_text}
    finally:
        sess.close()

    _drop_vector(chunk_id)
    return jsonify(result)


@bp.post("/knowledge/files/<int:file_id>/extract-rules")
def extract_rules(file_id: int):
    """把规则库文档的段落抽成结构化规则条目。"""
    from sqlalchemy import select

    from core.rules import extract
    from db import repo
    from db.models import RuleLib

    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        if (meta.library or "doc") != "rule":
            return jsonify({"detail": "只有规则库里的资料才做规则抽取"}), 400
        chunks = list(
            sess.scalars(
                select(DocChunk)
                .where(DocChunk.file_meta_id == file_id)
                .order_by(DocChunk.chunk_idx)
                .limit(6)
            )
        )
        texts = [c.chunk_text for c in chunks]
    finally:
        sess.close()

    cfg = current_app.settings
    try:
        rules = extract(texts, cfg.summarize_base_url, cfg.summarize_model, cfg.summarize_api_key)
    except RuntimeError as exc:
        return jsonify({"detail": str(exc)[:200]}), 502
    if not rules:
        return jsonify({"file_id": file_id, "extracted": 0, "message": "这段内容里没有可抽取的判定规则"})

    sess = current_app.session_factory()
    try:
        for rule in rules:
            repo.add_rule(
                sess,
                rule_code=f"{meta.id}-{rule['rule_code']}",
                rule_text=rule["condition"] + (f"（{rule['text']}）" if rule["text"] else ""),
                source_spec=meta.file_name,
                clause_no=rule["clause_no"],
                condition_json=json.dumps(
                    {
                        "hazard_type": rule.get("hazard_type") or None,
                        "params": rule.get("params") or {},
                    },
                    ensure_ascii=False,
                ),
                risk_level=rule["level"],
                file_meta_id=meta.id,
            )
        total = len(sess.scalars(select(RuleLib)).all())
    finally:
        sess.close()
    return jsonify({"file_id": file_id, "extracted": len(rules), "total_rules": total})


@bp.get("/rules")
def list_rules():
    from sqlalchemy import select

    from db.models import RuleLib

    sess = current_app.session_factory()
    try:
        rows = list(sess.scalars(select(RuleLib).order_by(RuleLib.id.desc())).all())
        return jsonify(
            {
                "total": len(rows),
                "rules": [
                    {
                        "id": r.id,
                        "code": r.rule_code,
                        "clause": r.clause_no,
                        "level": r.risk_level,
                        "text": r.rule_text,
                        "source": r.source_spec,
                    }
                    for r in rows
                ],
            }
        )
    finally:
        sess.close()


@bp.post("/rules/import")
def import_rules():
    """批量导入规则：JSON 数组、CSV 或每行「条件 | 等级 | 条款号 | 参数 | 出处」。"""
    from db import repo
    from db.models import RuleLib
    from utils.rules_io import parse_rules

    text = ""
    upload = request.files.get("file")
    if upload is not None:
        raw = upload.read()
        for encoding in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            return jsonify({"detail": "文件编码不支持，请另存为 UTF-8"}), 400
    else:
        payload = request.get_json(silent=True) or {}
        text = str(payload.get("text") or "")

    rules, errors = parse_rules(text)
    if not rules and not errors:
        return jsonify({"detail": "没有解析到规则"}), 400

    sess = current_app.session_factory()
    try:
        from db import versions

        existing = {row.rule_code for row in sess.scalars(select(RuleLib)).all()}
        imported = skipped = 0
        for rule in rules:
            code = rule["rule_code"]
            if code in existing:
                skipped += 1
                continue
            existing.add(code)
            rule_row = repo.add_rule(
                sess,
                rule_code=code,
                rule_text=rule["rule_text"],
                source_spec=rule["source_spec"],
                clause_no=rule["clause_no"],
                condition_json=json.dumps(
                    {"hazard_type": rule["hazard_type"], "params": rule["params"]},
                    ensure_ascii=False,
                ),
                risk_level=rule["level"],
            )
            imported += 1
            sess.flush()
            versions.record(
                sess,
                "rule",
                rule_row.id,
                versions.snapshot_of(rule_row),
                "create",
                f"批量导入（{rule['source_spec'] or '手动导入'}）",
            )
        sess.commit()
        total = len(existing)
    finally:
        sess.close()

    return jsonify(
        {
            "imported": imported,
            "skipped": skipped,
            "errors": errors[:20],
            "total_rules": total,
        }
    )


@bp.delete("/rules/<int:rule_id>")
def delete_rule(rule_id: int):
    from db.models import RuleLib

    sess = current_app.session_factory()
    try:
        from db import versions

        row = sess.get(RuleLib, rule_id)
        if row is None:
            return jsonify({"detail": "找不到这条规则"}), 404
        versions.record(sess, "rule", row.id, versions.snapshot_of(row), "delete", "删除规则")
        sess.delete(row)
        sess.commit()
        remaining = len(sess.scalars(select(RuleLib)).all())
    finally:
        sess.close()
    return jsonify({"deleted": rule_id, "total_rules": remaining})


@bp.get("/knowledge/search")
def knowledge_search():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"query": "", "mode": "lexical-tree", "results": []})
    top_k = request.args.get("top_k", default=8, type=int) or 8
    project_id = request.args.get("project_id") or None
    library = (request.args.get("library") or "").strip() or None
    sess = current_app.session_factory()
    try:
        return jsonify(
            {
                "query": q,
                "mode": "lexical-tree",
                "results": lexical_search(sess, q, top_k, project_id, library),
            }
        )
    finally:
        sess.close()

# ---------------------------------------------------------------- 大纲节点增删改移

def _cn(number: int, unit: str) -> str:
    return f"第{number}{unit}"


def _node_json(node, chunk_count: int = 0) -> dict:
    return {
        "id": node.id,
        "file_id": node.file_meta_id,
        "parent_id": node.parent_id,
        "level": node.level,
        "number": node.number,
        "title": node.title,
        "summary": node.summary or "",
        "sort": node.sort,
        "chunks": chunk_count,
    }


def _node_children(sess, node_id: int) -> list:
    from db.models import OutlineNode

    return list(
        sess.scalars(
            select(OutlineNode).where(OutlineNode.parent_id == node_id).order_by(OutlineNode.sort, OutlineNode.id)
        )
    )


def _node_chunks(sess, node_id: int) -> list:
    return list(sess.scalars(select(DocChunk).where(DocChunk.node_id == node_id)))


def _subtree_ids(sess, node_id: int) -> list[int]:
    ids = [node_id]
    stack = [node_id]
    while stack:
        current = stack.pop()
        for child in _node_children(sess, current):
            ids.append(child.id)
            stack.append(child.id)
    return ids


def _vec_store():
    from db.vector import open_store

    return open_store(current_app.settings.sqlite_path)


@bp.post("/knowledge/files/<int:file_id>/nodes")
def create_node(file_id: int):
    from db import versions
    from db.models import FileMeta, OutlineNode

    body = request.get_json(silent=True) or {}
    parent_id = body.get("parent_id")
    sess = current_app.session_factory()
    try:
        if sess.get(FileMeta, file_id) is None:
            return jsonify({"detail": "资料不存在"}), 404
        parent = sess.get(OutlineNode, parent_id) if parent_id else None
        if parent is not None and parent.file_meta_id != file_id:
            return jsonify({"detail": "父节点不属于该资料"}), 400
        level = (parent.level + 1) if parent is not None else 1
        if level > 3:
            return jsonify({"detail": "最多到「条」这一级"}), 400
        siblings = [
            child
            for child in (
                _node_children(sess, parent.id)
                if parent is not None
                else list(
                    sess.scalars(
                        select(OutlineNode).where(
                            OutlineNode.file_meta_id == file_id, OutlineNode.parent_id.is_(None)
                        )
                    )
                )
            )
        ]
        unit = {1: "章", 2: "节", 3: "条"}[level]
        node = OutlineNode(
            file_meta_id=file_id,
            parent_id=parent.id if parent is not None else None,
            level=level,
            number=(body.get("number") or _cn(len(siblings) + 1, unit)).strip(),
            title=(body.get("title") or "新建节点").strip()[:200],
            summary=(body.get("summary") or "").strip(),
            sort=(max([child.sort for child in siblings], default=0) + 1),
        )
        sess.add(node)
        sess.flush()
        versions.record(
            sess,
            "node",
            node.id,
            versions.snapshot_of(node),
            action="create",
            message=f"新建{unit}：{node.title}",
        )
        return jsonify(_node_json(node))
    finally:
        sess.close()


@bp.patch("/knowledge/nodes/<int:node_id>")
def update_node(node_id: int):
    from db import versions
    from db.models import OutlineNode

    body = request.get_json(silent=True) or {}
    sess = current_app.session_factory()
    try:
        node = sess.get(OutlineNode, node_id)
        if node is None:
            return jsonify({"detail": "节点不存在"}), 404
        for field in ("title", "number", "summary"):
            if field in body and body[field] is not None:
                setattr(node, field, str(body[field]).strip()[: (200 if field != "summary" else 2000)])
        sess.flush()
        versions.record(
            sess, "node", node.id, versions.snapshot_of(node), action="update", message="修改节点信息"
        )
        return jsonify(_node_json(node))
    finally:
        sess.close()


@bp.delete("/knowledge/nodes/<int:node_id>")
def delete_node(node_id: int):
    from db import versions
    from db.models import OutlineNode

    mode = (request.args.get("mode") or "cascade").lower()
    sess = current_app.session_factory()
    try:
        node = sess.get(OutlineNode, node_id)
        if node is None:
            return jsonify({"detail": "节点不存在"}), 404
        parent_id = node.parent_id
        ids = _subtree_ids(sess, node.id)
        removed_chunks = 0
        store, _ = _vec_store()
        try:
            if mode == "cascade":
                for current in ids:
                    for chunk in _node_chunks(sess, current):
                        data = versions.snapshot_of(chunk)
                        try:
                            store.delete(chunk.id)
                        except Exception:  # noqa: BLE001
                            pass
                        sess.delete(chunk)
                        removed_chunks += 1
                        versions.record(
                            sess, "chunk", chunk.id, data, action="delete", message="随节点删除"
                        )
            else:
                # promote：本节点片段挂到父节点，子节点一并提升
                for chunk in _node_chunks(sess, node.id):
                    chunk.node_id = parent_id
                for child in _node_children(sess, node.id):
                    child.parent_id = parent_id
                    child.level = max(1, child.level - 1)
            for current in reversed(ids):
                target = sess.get(OutlineNode, current)
                if target is not None:
                    versions.record(
                        sess,
                        "node",
                        target.id,
                        versions.snapshot_of(target),
                        action="delete",
                        message="删除节点",
                    )
                    sess.delete(target)
            sess.commit()
        finally:
            store.conn.close()
        return jsonify({"deleted": ids, "chunks": removed_chunks, "mode": mode})
    finally:
        sess.close()


@bp.post("/knowledge/nodes/<int:node_id>/move")
def move_node(node_id: int):
    from db import versions
    from db.models import OutlineNode

    body = request.get_json(silent=True) or {}
    parent_id = body.get("parent_id")
    sort = body.get("sort")
    sess = current_app.session_factory()
    try:
        node = sess.get(OutlineNode, node_id)
        if node is None:
            return jsonify({"detail": "节点不存在"}), 404
        new_parent = sess.get(OutlineNode, parent_id) if parent_id else None
        if new_parent is not None:
            if new_parent.file_meta_id != node.file_meta_id:
                return jsonify({"detail": "不能跨资料移动"}), 400
            if new_parent.id in _subtree_ids(sess, node.id):
                return jsonify({"detail": "不能移动到自己的子节点下"}), 400
        node.parent_id = new_parent.id if new_parent is not None else None
        node.level = (new_parent.level + 1) if new_parent is not None else 1
        if sort is not None:
            node.sort = int(sort)
        sess.flush()
        versions.record(sess, "node", node.id, versions.snapshot_of(node), action="update", message="移动节点")
        return jsonify(_node_json(node))
    finally:
        sess.close()


@bp.post("/knowledge/nodes/<int:node_id>/chunks")
def create_node_chunk(node_id: int):
    from datetime import UTC, datetime

    from db import versions
    from db.models import FileMeta, OutlineNode

    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    if not text:
        return jsonify({"detail": "片段内容不能为空"}), 400
    sess = current_app.session_factory()
    try:
        node = sess.get(OutlineNode, node_id)
        if node is None:
            return jsonify({"detail": "节点不存在"}), 404
        file_meta = sess.get(FileMeta, node.file_meta_id)
        last = sess.scalar(
            select(DocChunk.chunk_idx).where(DocChunk.file_meta_id == node.file_meta_id).order_by(DocChunk.chunk_idx.desc())
        )
        chunk = DocChunk(
            file_meta_id=node.file_meta_id,
            chunk_idx=int(last or 0) + 1,
            chunk_text=text,
            project_id=(file_meta.project_id if file_meta else None),
            page=body.get("page") or 1,
            page_end=body.get("page_end") or body.get("page") or 1,
            tokens=max(1, len(text) // 2),
            summary=text[:60],
            node_id=node.id,
            version=1,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        sess.add(chunk)
        sess.flush()
        versions.record(sess, "chunk", chunk.id, versions.snapshot_of(chunk), action="create", message="新增片段")

        import sys

        skills_dir = str(Path(__file__).resolve().parent.parent / "skills")
        if skills_dir not in sys.path:
            sys.path.insert(0, skills_dir)
        try:
            from _shared import embed as _embed

            vecs = _embed.embed_texts([text])
            if vecs:
                store, _ = _vec_store()
                try:
                    store.upsert(chunk.id, vecs[0])
                finally:
                    store.conn.close()
        except Exception:  # noqa: BLE001 - 向量失败不影响入库
            pass
        return jsonify({"chunk_id": chunk.id, "node_id": node.id})
    finally:
        sess.close()


@bp.get("/v5/files/<int:file_id>")
def v5_file_tree(file_id: int):
    import json as _json

    path = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "tree.json"
    if not path.exists():
        return jsonify({"detail": "该文件还没有 v5 解析结果"}), 404
    data = _json.loads(path.read_text(encoding="utf-8"))
    return jsonify(data)


@bp.get("/v5-media/<int:file_id>/<path:name>")
def v5_media(file_id: int, name: str):
    path = (Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "media" / name).resolve()
    root = (Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "media").resolve()
    if root not in path.parents or not path.is_file():
        return jsonify({"detail": "找不到图片"}), 404
    return send_file(path)


@bp.get("/v5/files")
def v5_files():
    import json as _json

    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    sess = current_app.session_factory()
    try:
        valid_ids = {int(r[0]) for r in sess.execute(text("SELECT id FROM file_meta")).all()}
    finally:
        sess.close()
    items = []
    for path in sorted(root.glob("*/tree.json")):
        if not path.parent.name.isdigit() or int(path.parent.name) not in valid_ids:
            continue
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        f = data.get("file") or {}
        f["counts"] = data.get("counts") or {}
        items.append(f)
    return jsonify({"files": items})


@bp.post("/v5/files/<int:file_id>")
def save_v5_file_tree(file_id: int):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or "outline" not in payload:
        return jsonify({"detail": "需要完整的 tree JSON"}), 400
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id)
    path = root / "tree.json"
    if not path.parent.exists():
        return jsonify({"detail": "找不到该文件的 v5 结果"}), 404
    if path.exists():
        backup = root / "tree.before_manual_edit.json"
        backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    # 文件属性同步回 file_meta；counts 不允许手改，保存后按条目自动重算
    file_info = payload.get("file") or {}
    sess = current_app.session_factory()
    try:
        allowed = ("doc_type", "standard_level", "standard_no", "doc_role", "status", "project_id", "summary")
        sets = [f"{k}=:{k}" for k in allowed if k in file_info and file_info.get(k) is not None]
        if sets:
            sess.execute(text("UPDATE file_meta SET " + ", ".join(sets) + " WHERE id=:id"), {"id": file_id, **{k: file_info.get(k) for k in allowed}})
            sess.commit()
    finally:
        sess.close()
    try:
        import sqlite3 as _sqlite

        from v5.recalc_rate import recalc
        c = _sqlite.connect(Path(__file__).resolve().parent.parent / "data" / "sqlite" / "slope_before_outline.db")
        recalc(file_id, path, c)
        c.close()
    except Exception:  # noqa: BLE001
        pass
    return jsonify({"ok": True, "backup": str(backup) if path.exists() else ""})


@bp.post("/v5/files/<int:file_id>/publish")
def publish_v5_file(file_id: int):
    from db import drafts as draft_store

    path = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "tree.json"
    if not path.exists():
        return jsonify({"detail": "找不到 v5 结果"}), 404
    data = json.loads(path.read_text(encoding="utf-8"))
    sess = current_app.session_factory()
    stats = {"published": 0, "rules": 0, "slopes": 0, "other_rule": 0, "info": 0, "skipped": 0, "errors": []}
    try:
        file_info = data.get("file") or {}
        file_name = file_info.get("name") or ""
        walk = []
        def _walk(n):
            walk.extend(n.get("items") or [])
            for ch in n.get("children") or []:
                _walk(ch)
        _walk(data.get("outline") or {})
        for it in walk:
            pid = str(it.get("paradigm_id") or "")
            fields = dict(it.get("fields") or {})
            md = it.get("markdown") or ""
            draft_id = None
            try:
                if pid.startswith("rule.") and pid != "rule.misc":
                    payload = {
                        "rule_text": fields.get("rule_text") or md, "clause_no": fields.get("clause_no") or "",
                        "hazard_type": fields.get("hazard_type") or "", "applicable_object": fields.get("applicable_object") or "",
                        "conclusion": fields.get("conclusion") or "", "standard_level": fields.get("standard_level") or file_info.get("standard_level") or "行标",
                        "standard_no": fields.get("standard_no") or file_info.get("standard_no") or "",
                        "source_spec": fields.get("source_spec") or file_name, "rule_type": {"rule.grade": "grade", "rule.treat": "treat"}.get(pid, "judge"),
                        "condition_json": fields.get("condition_json") if isinstance(fields.get("condition_json"), str) else json.dumps(fields.get("condition_json") or {}),
                        "file_meta_id": file_id, "status": "active",
                    }
                    draft_id = draft_store.create_draft(sess, file_id=file_id, paradigm_id=pid, target="rule", title=it.get("title") or payload["rule_text"][:80], payload=payload)
                elif pid == "rule.misc":
                    payload = {"title": it.get("title") or "其他规则文本", "text_type": fields.get("text_type") or "其他", "applicable_object": fields.get("applicable_object") or "", "source_spec": fields.get("source_spec") or file_name, "conclusion": fields.get("conclusion") or "", "content": fields.get("content") or md, "file_id": file_id, "status": "active"}
                    draft_id = draft_store.create_draft(sess, file_id=file_id, paradigm_id=pid, target="other_rule", title=payload["title"], payload=payload)
                elif pid.startswith("slope."):
                    payload = dict(fields)
                    payload.update({"code": fields.get("code") or it.get("title") or "", "hazard_type": fields.get("hazard_type") or "", "basic_info": fields.get("basic_info") or md, "file_meta_id": file_id, "status": "active"})
                    draft_id = draft_store.create_draft(sess, file_id=file_id, paradigm_id=pid, target="slope", title=it.get("title") or payload["code"], payload=payload)
                elif pid in ("info.misc", "info.file"):
                    payload = {"title": fields.get("title") or it.get("title") or "其他资讯", "info_type": fields.get("info_type") or "其他", "source_org": fields.get("source_org") or "", "info_date": fields.get("info_date") or "", "summary": fields.get("summary") or "", "content": fields.get("content") or md, "file_id": file_id, "status": "active"}
                    draft_id = draft_store.create_draft(sess, file_id=file_id, paradigm_id=pid, target="info", title=payload["title"], payload=payload)
                else:
                    stats["skipped"] += 1
                    continue
                result = draft_store.commit_drafts(sess, [draft_id])
                stats["published"] += int(result.get("published") or 0)
                stats["rules"] += int(result.get("rules") or 0)
                stats["slopes"] += int(result.get("slopes") or 0)
                stats["other_rule"] += int(result.get("other_rule") or 0)
                stats["info"] += int(result.get("info") or 0)
                stats["errors"].extend(result.get("errors") or [])
                it["status"] = "published"
            except Exception as exc:  # noqa: BLE001
                sess.rollback()
                stats["errors"].append({"title": it.get("title"), "error": str(exc)[:160]})
        sess.execute(text("UPDATE file_meta SET status='published' WHERE id=:id"), {"id": file_id})
        sess.commit()
    finally:
        sess.close()
    file_info = data.setdefault("file", {})
    file_info["status"] = "published"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return jsonify({"ok": True, **stats})
