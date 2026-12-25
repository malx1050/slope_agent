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


@bp.get("/views/preview")
def preview():
    """条目预览：规则 → 原文片段；边坡 → 证据片段，均可跳到 PDF 对应页。"""
    kind = request.args.get("kind")
    raw_id = request.args.get("id", "")
    item_id = int(raw_id) if str(raw_id).isdigit() else None
    if not kind or not str(raw_id):
        return jsonify({"detail": "缺少 kind 或 id"}), 400
    if item_id is None:
        payload = view_layer.preview_v5_item(str(raw_id), kind)
        if payload is None:
            return jsonify({"detail": "条目不存在"}), 404
        return jsonify(payload)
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
