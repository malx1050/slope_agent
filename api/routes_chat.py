"""问答与会话接口（Flask 蓝图），含 SSE 流式回答与会话管理。"""

from __future__ import annotations

import json
import uuid

from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context

from db import repo

bp = Blueprint("chat", __name__)


def _body() -> tuple[str, str]:
    body = request.get_json(silent=True) or {}
    session_id = (body.get("session_id") or "").strip()
    question = (body.get("question") or "").strip()
    return session_id, question


@bp.post("/session")
def create_session():
    body = request.get_json(silent=True) or {}
    session_id = f"s_{uuid.uuid4().hex[:8]}"
    sess = current_app.session_factory()
    try:
        repo.create_session(sess, session_id, body.get("user_id"))
    finally:
        sess.close()
    return jsonify({"session_id": session_id, "title": "新对话"})


@bp.get("/sessions")
def list_sessions():
    sess = current_app.session_factory()
    try:
        return jsonify({"sessions": repo.list_sessions(sess)})
    finally:
        sess.close()


@bp.get("/sessions/<session_id>/messages")
def session_messages(session_id: str):
    sess = current_app.session_factory()
    try:
        return jsonify({"session_id": session_id, "messages": repo.get_messages(sess, session_id)})
    finally:
        sess.close()


@bp.patch("/sessions/<session_id>")
def rename_session(session_id: str):
    body = request.get_json(silent=True) or {}
    sess = current_app.session_factory()
    try:
        repo.rename_session(sess, session_id, body.get("title") or "")
    finally:
        sess.close()
    return jsonify({"session_id": session_id, "title": body.get("title") or ""})


@bp.delete("/sessions/<session_id>")
def delete_session(session_id: str):
    sess = current_app.session_factory()
    try:
        repo.delete_session(sess, session_id)
    finally:
        sess.close()
    return jsonify({"deleted": session_id})


@bp.post("/chat/upload")
def chat_upload():
    """聊天里直接传文件：由助手判断归入规则库还是案例库，然后排队解析。"""
    from pathlib import Path

    from werkzeug.utils import secure_filename

    from api.routes_upload import _run_parse
    from core.classifier import classify
    from utils.pdf import extract_page_text, open_pdf, pages

    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"detail": "没有收到文件"}), 400
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"detail": "聊天里目前只支持 PDF"}), 400

    upload_dir = Path(current_app.settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / f"{uuid.uuid4().hex}_{secure_filename(file.filename) or 'upload.pdf'}"
    file.save(dest)

    text = ""
    try:
        doc = open_pdf(dest)
        try:
            text = "\n".join(extract_page_text(page) for page in pages(doc)[:2])
        finally:
            doc.close()
    except Exception:  # noqa: BLE001 - 取不到文字就按文件名判断
        text = ""

    cfg = current_app.agent.model_config("gen")
    library, reason = classify(text, file.filename, cfg["base_url"], cfg["model"], cfg["api_key"])

    task = current_app.task_store.create(file.filename, "当前项目", library)
    current_app.task_store.submit(
        task["task_id"],
        _run_parse,
        current_app.agent,
        task["task_id"],
        "当前项目",
        str(dest),
        "rule" if library == "rule" else "case",
        file.filename,
        library,
    )
    return jsonify(
        {
            "task_id": task["task_id"],
            "file_name": file.filename,
            "library": library,
            "reason": reason,
        }
    )


@bp.post("/chat")
def chat():
    session_id, question = _body()
    if not session_id or not question:
        return jsonify({"detail": "session_id 和 question 不能为空"}), 400
    return jsonify(current_app.agent.run(session_id, question))


@bp.post("/chat/stream")
def chat_stream():
    """Server-Sent Events：start / tool / token / answer / error。"""
    session_id, question = _body()
    if not session_id or not question:
        return jsonify({"detail": "session_id 和 question 不能为空"}), 400

    agent = current_app.agent

    def event_stream():
        try:
            for event in agent.run_stream(session_id, question):
                payload = json.dumps(event["data"], ensure_ascii=False)
                yield f"event: {event['event']}\ndata: {payload}\n\n"
        except Exception as exc:  # noqa: BLE001 - 已开始的流只能以 error 事件结束
            current_app.logger.exception("stream failed")
            detail = json.dumps({"detail": str(exc)[:300]}, ensure_ascii=False)
            yield f"event: error\ndata: {detail}\n\n"

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
