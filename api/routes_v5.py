"""v5-only knowledge/upload task routes."""
from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file
from sqlalchemy import text

from db.models import FileMeta

bp = Blueprint("knowledge", __name__)


@bp.get("/v5/tasks")
def knowledge_tasks():
    return jsonify({"tasks": current_app.task_store.all()})


@bp.post("/v5/tasks/<task_id>/cancel")
def cancel_task(task_id: str):
    if not current_app.task_store.cancel(task_id):
        return jsonify({"detail": "任务不存在或已结束"}), 404
    return jsonify({"ok": True, "task": current_app.task_store.get(task_id)})


@bp.delete("/v5/tasks/<task_id>")
def delete_task(task_id: str):
    if not current_app.task_store.remove(task_id):
        return jsonify({"detail": "任务不存在"}), 404
    return jsonify({"ok": True})


@bp.get("/v5/files/<int:file_id>")
def v5_file_tree(file_id: int):
    import json as _json

    path = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "tree.json"
    if not path.exists():
        return jsonify({"detail": "该文件还没有 v5 解析结果"}), 404
    data = _json.loads(path.read_text(encoding="utf-8"))
    return jsonify(data)


@bp.get("/v5/files/<int:file_id>/pdf")
def v5_file_pdf(file_id: int):
    """返回 v5 文件原 PDF。"""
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
    return send_file(path, mimetype="application/pdf", as_attachment=request.args.get("download") == "1")


@bp.delete("/v5/files/<int:file_id>")
def v5_delete_file(file_id: int):
    import shutil
    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        sess.delete(meta)
        sess.commit()
    finally:
        sess.close()
    p = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id)
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)
    return jsonify({"ok": True, "file_id": file_id})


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
        c = _sqlite.connect(Path(__file__).resolve().parent.parent / "data" / "sqlite" / "slope.db")
        recalc(file_id, path, c)
        c.close()
    except Exception:  # noqa: BLE001
        pass
    return jsonify({"ok": True, "backup": str(backup) if path.exists() else ""})


@bp.post("/v5/files/<int:file_id>/publish")
def publish_v5_file(file_id: int):
    path = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "tree.json"
    if not path.exists():
        return jsonify({"detail": "找不到 v5 结果"}), 404
    data = json.loads(path.read_text(encoding="utf-8"))
    payload = request.get_json(silent=True) or {}
    selected = {str(x) for x in (payload.get("item_ids") or [])}
    stats = {"published": 0, "rules": 0, "slopes": 0, "other_rule": 0, "info": 0, "skipped": 0}
    def _walk(n):
        for it in n.get("items") or []:
            if selected and str(it.get("id") or "") not in selected:
                continue
            pid = str(it.get("paradigm_id") or "")
            if not pid:
                stats["skipped"] += 1
                continue
            it["status"] = "published"
            it.pop("published_table", None)
            it.pop("published_id", None)
            stats["published"] += 1
            if pid.startswith("slope."):
                stats["slopes"] += 1
            elif pid == "rule.misc":
                stats["other_rule"] += 1
            elif pid.startswith("rule."):
                stats["rules"] += 1
            elif pid.startswith(("info.", "issue.", "measure.", "relation.", "content.")):
                stats["info"] += 1
        for ch in n.get("children") or []:
            _walk(ch)
    _walk(data.get("outline") or {})
    data.setdefault("file", {})["status"] = "published"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    sess = current_app.session_factory()
    try:
        sess.execute(text("UPDATE file_meta SET status='published' WHERE id=:id"), {"id": file_id})
        sess.commit()
    finally:
        sess.close()
    return jsonify({"ok": True, **stats})


@bp.post("/v5/files/<int:file_id>/withdraw")
def withdraw_v5_items(file_id: int):
    payload = request.get_json(silent=True) or {}
    selected = {str(x) for x in (payload.get("item_ids") or [])}
    path = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "tree.json"
    if not path.exists():
        return jsonify({"detail": "找不到 v5 结果"}), 404
    data = json.loads(path.read_text(encoding="utf-8"))
    stats = {"withdrawn": 0}
    def _walk(n):
        for it in n.get("items") or []:
            if it.get("status") != "published":
                continue
            if selected and str(it.get("id") or "") not in selected:
                continue
            it["status"] = "draft"
            it.pop("published_table", None)
            it.pop("published_id", None)
            it.pop("draft_id", None)
            stats["withdrawn"] += 1
        for ch in n.get("children") or []:
            _walk(ch)
    _walk(data.get("outline") or {})
    still_published = False
    def _check(n):
        nonlocal still_published
        if any(it.get("status") == "published" for it in n.get("items") or []):
            still_published = True
        for ch in n.get("children") or []:
            _check(ch)
    _check(data.get("outline") or {})
    data.setdefault("file", {})["status"] = "published" if still_published else "draft"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    sess = current_app.session_factory()
    try:
        sess.execute(text("UPDATE file_meta SET status=:s WHERE id=:id"), {"s": data["file"]["status"], "id": file_id})
        sess.commit()
    finally:
        sess.close()
    return jsonify({"ok": True, **stats})


@bp.get("/v5/schema")
def v5_schema():
    import json as _json

    path = Path(__file__).resolve().parent.parent / "v5" / "paradigm_schema.json"
    if not path.exists():
        return jsonify({})
    return jsonify(_json.loads(path.read_text(encoding="utf-8")))


@bp.get("/v5/files/<int:file_id>/upload-trace")
def upload_trace(file_id: int):
    path = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / "upload_trace.json"
    if not path.exists():
        return jsonify({"file_id": file_id, "events": []})
    return jsonify({"file_id": file_id, "events": json.loads(path.read_text(encoding="utf-8"))})
