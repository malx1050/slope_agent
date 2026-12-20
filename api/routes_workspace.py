"""资料工作台接口：文件清单、详情、库计数（Flask 蓝图）。"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

from db import workspace

bp = Blueprint("workspace", __name__)


@bp.get("/workspace/files")
def list_files():
    library = request.args.get("library")
    sess = current_app.session_factory()
    try:
        return jsonify({"files": workspace.file_rows(sess, library)})
    finally:
        sess.close()


@bp.get("/workspace/files/<int:file_id>")
def file_detail(file_id: int):
    sess = current_app.session_factory()
    try:
        detail = workspace.file_detail(sess, file_id)
        if detail is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        return jsonify(detail)
    finally:
        sess.close()


@bp.get("/workspace/summary")
def summary():
    """库头部计数：文件、规则、边坡各拆“已入库 / 草稿”。"""
    library = request.args.get("library")
    sess = current_app.session_factory()
    try:
        files_total = sess.execute(
            text("SELECT COUNT(*) FROM file_meta" + (" WHERE library = :lib" if library else "")),
            {"lib": library} if library else {},
        ).scalar() or 0
        files_pub = sess.execute(
            text(
                "SELECT COUNT(*) FROM file_meta WHERE status = 'published'"
                + (" AND library = :lib" if library else "")
            ),
            {"lib": library} if library else {},
        ).scalar() or 0
        rules_pub = sess.execute(text("SELECT COUNT(*) FROM rule_lib WHERE status='active'")).scalar() or 0
        rules_draft = sess.execute(
            text("SELECT COUNT(*) FROM draft_item WHERE target='rule' AND status IN ('draft','approved') AND published_id IS NULL")
        ).scalar() or 0
        slopes_pub = sess.execute(text("SELECT COUNT(*) FROM slope WHERE status='active'")).scalar() or 0
        slopes_draft = sess.execute(
            text("SELECT COUNT(*) FROM draft_item WHERE target='slope' AND status IN ('draft','approved') AND published_id IS NULL")
        ).scalar() or 0
        return jsonify(
            {
                "library": library or "all",
                "files": {"total": files_total, "published": files_pub, "draft": files_total - files_pub},
                "rules": {"published": rules_pub, "draft": rules_draft},
                "slopes": {"published": slopes_pub, "draft": slopes_draft},
            }
        )
    finally:
        sess.close()


@bp.patch("/workspace/files/<int:file_id>")
def update_file(file_id: int):
    payload = request.get_json(silent=True) or {}
    allowed = ["doc_role", "standard_level", "standard_no", "pages", "image_pages", "image_count", "formula_chunks", "summary", "file_name"]
    sets, args = [], {"id": file_id}
    for key in allowed:
        if key in payload:
            sets.append(f"{key} = :{key}")
            args[key] = payload[key]
    if not sets:
        return jsonify({"detail": "没有可更新字段"}), 400
    sess = current_app.session_factory()
    try:
        sess.execute(text(f"UPDATE file_meta SET {', '.join(sets)} WHERE id = :id"), args)
        sess.commit()
        return jsonify(workspace.file_detail(sess, file_id))
    finally:
        sess.close()
