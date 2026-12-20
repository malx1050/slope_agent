"""资料上传接口：创建后台解析任务并提供进度查询（Flask 蓝图）。"""

from __future__ import annotations

import uuid
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from werkzeug.utils import secure_filename

from tools import dispatch

bp = Blueprint("upload", __name__)


def _run_parse(
    agent,
    task_id: str,
    project: str,
    path: str,
    doc_type: str | None,
    original_name: str,
    library: str = "doc",
):
    agent.ctx.set_task(task_id)
    try:
        result = dispatch(
            agent.ctx,
            "pdf_text_parse",
            {
                "project_id": project,
                "file_path": path,
                "doc_type": doc_type,
                "original_name": original_name,
                "library": library,
            },
        )
    finally:
        agent.ctx.set_task(None)
    if not result.get("ok"):
        raise RuntimeError(result.get("summary") or "解析失败")
    data = result["data"] or {}
    # 解析完成：自动标注 + 自动抽取（草稿），不需要人工点按钮
    if data.get("file_meta_id") and getattr(agent, "session_factory", None):
        file_id = int(data["file_meta_id"])
        try:
            sess = agent.session_factory()
            try:
                if library == "doc":
                    from db.annotate import annotate_file

                    annotate_file(sess, file_id)
                from db.extract_auto import run_for_file

                run_for_file(sess, file_id, getattr(agent, "user_settings", None))
            finally:
                sess.close()
        except Exception:  # noqa: BLE001 - 自动抽取失败不影响解析结果
            pass
    return data


@bp.post("/upload-pdf")
def upload_pdf():
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"detail": "请选择要上传的 PDF"}), 400
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"detail": "目前只支持 PDF 文件"}), 400

    project = (request.form.get("project") or "当前项目").strip()
    library = (request.form.get("library") or "").strip()
    if library not in ("rule", "doc"):
        library = "doc"
    doc_type = "rule" if library == "rule" else "case"

    settings = current_app.settings
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)

    safe = secure_filename(file.filename) or "upload.pdf"
    dest = upload_dir / f"{uuid.uuid4().hex}_{safe}"
    file.save(dest)

    task = current_app.task_store.create(file.filename, project, library)
    current_app.task_store.submit(
        task["task_id"],
        _run_parse,
        current_app.agent,
        task["task_id"],
        project,
        str(dest),
        doc_type,
        file.filename,
        library,
    )
    return (
        jsonify(
            {
                "task_id": task["task_id"],
                "status": task["status"],
                "status_url": f"/api/upload-tasks/{task['task_id']}",
            }
        ),
        202,
    )


@bp.get("/upload-tasks/<task_id>")
def upload_task(task_id: str):
    task = current_app.task_store.get(task_id)
    if task is None:
        return jsonify({"detail": "找不到这个处理任务"}), 404
    return jsonify(task)
