"""版本接口：查看历史、对比差异、回滚。"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from db import versions
from db.models import Revision

bp = Blueprint("versions", __name__)


@bp.get("/versions")
def list_versions():
    entity_type = (request.args.get("entity_type") or "").strip()
    entity_id = request.args.get("entity_id", type=int)
    if entity_type not in ("chunk", "rule", "file", "node") or not entity_id:
        return jsonify({"detail": "需要 entity_type 与 entity_id"}), 400
    sess = current_app.session_factory()
    try:
        return jsonify(
            {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "versions": versions.history(sess, entity_type, entity_id),
            }
        )
    finally:
        sess.close()


@bp.get("/versions/diff")
def diff_versions():
    from_id = request.args.get("from", type=int)
    to_id = request.args.get("to", type=int)
    if not from_id or not to_id:
        return jsonify({"detail": "需要 from 与 to 两个版本 id"}), 400
    sess = current_app.session_factory()
    try:
        return jsonify(versions.diff(sess, from_id, to_id))
    except KeyError as exc:
        return jsonify({"detail": str(exc)}), 404
    finally:
        sess.close()


@bp.get("/versions/<int:rev_id>")
def get_version(rev_id: int):
    sess = current_app.session_factory()
    try:
        row = sess.get(Revision, rev_id)
        if row is None:
            return jsonify({"detail": "找不到版本"}), 404
        data = versions.serialize(row)
        data["snapshot"] = row.snapshot
        return jsonify(data)
    finally:
        sess.close()


@bp.post("/versions/<int:rev_id>/restore")
def restore_version(rev_id: int):
    sess = current_app.session_factory()
    try:
        row = sess.get(Revision, rev_id)
        if row is None:
            return jsonify({"detail": "找不到版本"}), 404
        entity_type, entity_id = row.entity_type, row.entity_id
        try:
            created = versions.restore(sess, rev_id)
        except KeyError as exc:
            return jsonify({"detail": str(exc)}), 404
        payload = versions.serialize(created)
    finally:
        sess.close()

    if entity_type == "chunk":
        from api.routes_knowledge import _drop_vector

        _drop_vector(entity_id)
    return jsonify({"restored": True, "version": payload})
