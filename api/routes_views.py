"""多视图接口：视图清单 / 视图数据 / 字典 / 标注回填（Flask 蓝图）。

解决：知识库前端只按数据库内容渲染多个视图（条目 / 分类 / 等级 / 矩阵 / 条款 / 质量），
后端统一返回 {columns, filters, render, rows|groups|sheets|cells}，前端不写业务规则。

边界：只做参数透传与序列化，查询逻辑在 db/views.py。
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from db import views as view_layer

bp = Blueprint("views", __name__)


def _params() -> dict:
    p = request.args.to_dict(flat=True)
    # 只透传视图查询认识的键，避免把 _t 之类的缓存参数带进 SQL
    return {k: v for k, v in p.items() if k in (
        "q", "group", "hazard", "family", "norm", "source", "clause", "miss", "file_id", "limit",
    )}


@bp.get("/views")
def list_views():
    library = request.args.get("library")
    sess = current_app.session_factory()
    try:
        return jsonify({"views": view_layer.list_views(sess, library)})
    finally:
        sess.close()


@bp.get("/views/dictionaries")
def dictionaries():
    sess = current_app.session_factory()
    try:
        return jsonify(view_layer.dict_payload(sess))
    finally:
        sess.close()


@bp.get("/views/backfill")
def backfill_status():
    """只读状态：当前标注覆盖率，供质量视图与调试使用。"""
    from sqlalchemy import text

    sess = current_app.session_factory()
    try:
        row = sess.execute(
            text(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN hazard_code IS NOT NULL AND hazard_code <> '未标注' THEN 1 ELSE 0 END) AS hazard, "
                "SUM(CASE WHEN level_norm IS NOT NULL AND level_norm <> '' THEN 1 ELSE 0 END) AS level "
                "FROM rule_lib WHERE status='active'"
            )
        ).mappings().first()
        return jsonify({k: (row[k] or 0) for k in row.keys()})
    finally:
        sess.close()


@bp.get("/views/annotate")
def annotate_status():
    """标注覆盖率：案例库边坡 / 片段标签是否已就绪。"""
    from db.annotate import check_annotations

    sess = current_app.session_factory()
    try:
        return jsonify(check_annotations(sess))
    finally:
        sess.close()


@bp.post("/views/annotate")
def annotate_run():
    """重跑案例库标注（默认只处理还没有边坡的文件；force=true 全量重算）。"""
    from db.annotate import annotate_pending

    payload = request.get_json(silent=True) or {}
    force = bool(payload.get("force"))
    sess = current_app.session_factory()
    try:
        result = annotate_pending(sess, force=force)
        return jsonify({"ok": True, **{k: v for k, v in result.items() if k != "details"},
                        "files": result.get("files", 0)})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "detail": str(exc)[:300]}), 500
    finally:
        sess.close()


@bp.post("/views/backfill")
def backfill_run():
    """重跑自动标注（可重复执行；不会清除人工标签）。"""
    sess = current_app.session_factory()
    try:
        stats = view_layer.backfill_rules(sess)
        return jsonify({"ok": True, **stats})
    except Exception as exc:  # noqa: BLE001 - 回填失败要能看到原因
        return jsonify({"ok": False, "detail": str(exc)[:300]}), 500
    finally:
        sess.close()


@bp.get("/views/preview")
def preview():
    """条目预览：规则 → 原文片段；边坡 → 证据片段，均可跳到 PDF 对应页。"""
    kind = request.args.get("kind")
    item_id = request.args.get("id", type=int)
    if not kind or not item_id:
        return jsonify({"detail": "缺少 kind 或 id"}), 400
    sess = current_app.session_factory()
    try:
        if kind == "rule":
            payload = view_layer.preview_rule(sess, item_id)
        elif kind == "slope":
            payload = view_layer.preview_slope(sess, item_id)
        else:
            return jsonify({"detail": "不支持的预览类型"}), 400
        if payload is None:
            return jsonify({"detail": "条目不存在"}), 404
        return jsonify(payload)
    finally:
        sess.close()


@bp.get("/views/<view_id>")
def view_data(view_id: str):
    sess = current_app.session_factory()
    try:
        payload = view_layer.query_view(sess, view_id, _params())
        if payload is None:
            return jsonify({"detail": "unknown view"}), 404
        return jsonify(payload)
    finally:
        sess.close()
