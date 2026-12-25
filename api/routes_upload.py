"""资料上传接口：创建后台解析任务并提供进度查询（Flask 蓝图）。"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from werkzeug.utils import secure_filename

bp = Blueprint("upload", __name__)


def _auto_library(file_id: int, library: str, metrics: dict) -> tuple[str, bool]:
    """按 v5 实际抽取结果纠正归属，避免规则库文件全是边坡/资讯。"""
    counts = metrics.get("counts") or {}
    rule_n = int(counts.get("rule_text") or 0)
    slope_n = int(counts.get("slope_text") or 0)
    info_n = int(counts.get("other_info_text") or 0)
    new_lib = library
    if library == "rule" and rule_n == 0 and (slope_n > 0 or info_n > 0):
        new_lib = "doc"
    elif library == "doc" and rule_n > 0 and slope_n == 0 and info_n == 0:
        new_lib = "rule"
    if new_lib == library:
        return library, False
    import os as _os
    import sqlite3 as _sqlite
    from pathlib import Path as _Path
    db = _Path(_os.environ.get("V5_DB_PATH", "data/sqlite/slope.db"))
    c = _sqlite.connect(db)
    try:
        c.execute("UPDATE file_meta SET library=? WHERE id=?", (new_lib, file_id))
        c.commit()
    finally:
        c.close()
    tp = _Path("logs/v5-all") / str(file_id) / "tree.json"
    if tp.exists():
        d = json.loads(tp.read_text(encoding="utf-8"))
        d.setdefault("file", {})["library"] = new_lib
        tmp = tp.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(tp)
    return new_lib, True


def _run_parse(
    agent,
    task_id: str,
    project: str,
    path: str,
    doc_type: str | None,
    original_name: str,
    library: str = "doc",
    task_store=None,
    existing_file_id=None,
):
    agent.ctx.set_task(task_id)
    started = time.time()
    # v5 独立登记：只创建 file_meta
    from db.models import FileMeta

    if existing_file_id:
        file_id = int(existing_file_id)
    else:
        sess = agent.session_factory()
        try:
            fm = FileMeta(file_name=original_name, file_type="pdf", file_path=path, project_id=project,
                          doc_type=doc_type, library=library, status="active")
            sess.add(fm)
            sess.commit()
            file_id = fm.id
        finally:
            sess.close()
    data = {"file_meta_id": file_id}
    # 解析完成：自动标注 + 自动抽取（草稿），不需要人工点按钮
    if data.get("file_meta_id"):
        file_id = int(data["file_meta_id"])
        from v5.upload_trace import record, tree_metrics

        # 埋点 1：登记 + 原文解析完成，记录文本侧输入情况
        record(
            "registered", file_id=file_id, task_id=task_id, file=original_name, library=library,
            pages=data.get("pages"), chunks=data.get("chunks"), path=path,
            elapsed=round(time.time() - started, 2),
        )
        if getattr(agent, "session_factory", None):
            try:
                import os as _os

                from v5.run_all import main as v5_main

                _os.environ["V5_DB_PATH"] = str(getattr(getattr(agent, "settings", None), "sqlite_path", "data/sqlite/slope.db"))
                def _progress(p, message):
                    pct = max(0, min(99, int(p)))
                    if task_store is not None:
                        task_store.update(task_id, progress=pct, message=message, phase="parsing")
                    import json as _json
                    from pathlib import Path as _P
                    pdir = _P("logs/v5-all") / str(file_id)
                    pdir.mkdir(parents=True, exist_ok=True)
                    fp = pdir / "progress.json"
                    tmp = fp.with_suffix(".tmp")
                    tmp.write_text(_json.dumps({"progress": pct, "message": message, "phase": "parsing"}, ensure_ascii=False), encoding="utf-8")
                    tmp.replace(fp)

                v5_main([file_id], progress=_progress)
                metrics = tree_metrics(file_id)
                final_library, moved = _auto_library(file_id, library, metrics)
                warnings = []
                if moved:
                    warnings.append("auto_library_moved")
                if not metrics.get("tree_exists"):
                    warnings.append("tree_missing")
                if float(metrics.get("ratio") or 0) < 0.8:
                    warnings.append("effective_ratio_below_80")
                if int(metrics.get("empty_items") or 0) > 0:
                    warnings.append("empty_items_present")
                if int(metrics.get("total_items") or 0) == 0:
                    warnings.append("no_items")
                # 埋点 2：v5 抽取完成，记录结构化结果质量
                record(
                    "v5_complete", file_id=file_id, task_id=task_id, file=original_name, library=final_library,
                    elapsed=round(time.time() - started, 2), warnings=warnings, **metrics,
                )
            except Exception as exc:  # noqa: BLE001
                record("v5_failed", file_id=file_id, task_id=task_id, file=original_name, library=library,
                       elapsed=round(time.time() - started, 2), error=f"{type(exc).__name__}: {str(exc)[:500]}")
                raise RuntimeError(f"文件已登记，但 v5 解析失败：{type(exc).__name__}: {str(exc)[:300]}") from exc
    return data


@bp.post("/v5/files/<int:file_id>/retry")
def retry_file(file_id: int):
    from db.models import FileMeta
    sess = current_app.session_factory()
    try:
        meta = sess.get(FileMeta, file_id)
        if meta is None:
            return jsonify({"detail": "找不到这份资料"}), 404
        path = meta.file_path
        library = meta.library or "doc"
        original_name = meta.file_name or f"file-{file_id}"
        project = meta.project_id or "当前项目"
        doc_type = meta.doc_type or ("rule" if library == "rule" else "case")
    finally:
        sess.close()
    if not path or not Path(path).exists():
        return jsonify({"detail": "原文件已不在磁盘上"}), 404
    # 重新解析时清掉旧 tree/progress，避免 run_all 跳过
    for name in ("tree.json", "progress.json", "layout.json"):
        p = Path(__file__).resolve().parent.parent / "logs" / "v5-all" / str(file_id) / name
        if p.exists():
            p.unlink()
    task = current_app.task_store.create(original_name, project, library)
    current_app.task_store.submit(
        task["task_id"],
        _run_parse,
        current_app.agent,
        task["task_id"],
        project,
        str(path),
        doc_type,
        original_name,
        library,
        current_app.task_store,
        file_id,
    )
    return jsonify({"task_id": task["task_id"], "status": task["status"], "status_url": f"/api/v5/upload-tasks/{task['task_id']}"}), 202


@bp.post("/v5/upload-pdf")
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
        current_app.task_store,
    )
    return (
        jsonify(
            {
                "task_id": task["task_id"],
                "status": task["status"],
                "status_url": f"/api/v5/upload-tasks/{task['task_id']}",
            }
        ),
        202,
    )


@bp.get("/v5/upload-tasks/<task_id>")
def upload_task(task_id: str):
    task = current_app.task_store.get(task_id)
    if task is None:
        return jsonify({"detail": "找不到这个处理任务"}), 404
    return jsonify(task)
