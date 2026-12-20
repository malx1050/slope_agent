"""服务入口（Flask）：装配、注册蓝图、挂载页面。

运行：
    python main.py
    # 或
    flask --app main run --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

from pathlib import Path

from flask import Flask, render_template, request

from api.runs import RunManager
from api.task_store import TaskStore
from core.agent import Agent
from core.config import get_settings
from core.user_settings import UserSettings
from db.engine import make_engine, make_session_factory

_BASE = Path(__file__).resolve().parent


def _asset_version() -> str:
    """静态资源版本号：取 CSS/JS 修改时间，改完刷新即生效。"""
    latest = 0.0
    for name in ("web/static/style.css", "web/static/chat.js", "web/static/app.js", "web/static/app.css"):
        p = _BASE / name
        if p.exists():
            latest = max(latest, p.stat().st_mtime)
    return str(int(latest))


def create_app() -> Flask:
    settings = get_settings()

    from db.models import Base as _Base

    engine, vec_loaded = make_engine(settings)
    _Base.metadata.create_all(engine)  # 新表（chat_run/chat_event 等）幂等创建
    with engine.connect():  # 触发 PRAGMA 与 sqlite-vec 装载
        pass
    session_factory = make_session_factory(engine)

    # 多视图层就绪：补列 + 字典/等级映射 + SQL 视图 + 规则自动标注（幂等，失败不阻断启动）
    views_summary: dict = {}
    try:
        from db.init_db import ensure_views

        views_summary = ensure_views(engine)
    except Exception as exc:  # noqa: BLE001 - 视图缺失只影响知识库多视图页
        views_summary = {"error": str(exc)[:200]}

    user_settings = UserSettings(settings.user_settings_path)
    agent = Agent(settings, engine, session_factory, vec_loaded["ok"], user_settings=user_settings)

    app = Flask(
        __name__,
        static_folder=str(_BASE / "web" / "static"),
        template_folder=str(_BASE / "web" / "templates"),
        static_url_path="/static",
    )
    app.json.ensure_ascii = False
    app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 单文件上限 200MB

    # 应用级依赖（Flask 没有 app.state，直接挂属性）
    app.settings = settings
    app.engine = engine
    app.session_factory = session_factory
    app.agent = agent
    app.user_settings = user_settings
    app.task_store = TaskStore(max_workers=max(1, settings.upload_workers))
    app.run_manager = RunManager(session_factory, workers=2)
    app.views_summary = views_summary

    # 上次进程被杀时可能留下「已登记、没片段」的空壳，启动时清掉
    try:
        from sqlalchemy import text as _text

        with engine.begin() as conn:
            orphans = [
                row[0]
                for row in conn.execute(
                    _text(
                        "SELECT id FROM file_meta WHERE id NOT IN "
                        "(SELECT DISTINCT file_meta_id FROM doc_chunk WHERE file_meta_id IS NOT NULL)"
                    )
                )
            ]
            for fid in orphans:
                conn.execute(_text("DELETE FROM outline_node WHERE file_meta_id = :fid"), {"fid": fid})
                conn.execute(_text("DELETE FROM file_meta WHERE id = :fid"), {"fid": fid})
    except Exception:  # noqa: BLE001
        pass

    from api import (
        routes_chat,
        routes_drafts,
        routes_knowledge,
        routes_settings,
        routes_upload,
        routes_versions,
        routes_views,
        routes_workspace,
        runs,
    )

    for bp in (
        routes_chat.bp,
        routes_drafts.bp,
        routes_upload.bp,
        routes_knowledge.bp,
        routes_settings.bp,
        routes_versions.bp,
        routes_views.bp,
        routes_workspace.bp,
        runs.bp,
    ):
        app.register_blueprint(bp, url_prefix="/api")

    @app.get("/api/skills")
    def skills():
        return {"skills": app.agent.skill_list_snapshot()}

    @app.get("/api/skills/<name>")
    def skill_detail(name: str):
        spec = app.agent.registry.get(name)
        if spec is None:
            return {"detail": "技能不存在"}, 404
        return {
            "name": spec.name,
            "desc": spec.desc,
            "body": spec.body,
            "steps": spec.steps,
            "exec": spec.exec,
        }

    @app.post("/api/skills/<name>/run")
    def skill_run(name: str):
        body = request.get_json(silent=True) or {}
        argv = [str(item) for item in (body.get("args") or [])]
        if not argv:
            return {"detail": "args 不能为空，第一项是步骤名"}, 400
        try:
            result = app.agent.executor.run_skill_step(name, argv)
        except Exception as exc:  # noqa: BLE001
            return {"detail": str(exc)}, 400
        return {
            "status": result.status,
            "data": result.data,
            "stderr": (result.stderr or "")[-1500:],
            "cost_ms": result.cost_ms,
        }

    @app.get("/api/health")
    def health():
        return app.agent.health()

    @app.get("/app")
    def react_app():
        resp = app.make_response(render_template("app.html", asset_version=_asset_version()))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        resp = app.make_response(render_template("chat.html", asset_version=_asset_version()))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/classic")
    def classic():
        resp = app.make_response(render_template("chat.html", asset_version=_asset_version()))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(404)
    def not_found(_err):
        return {"detail": "接口不存在"}, 404

    @app.errorhandler(500)
    def server_error(err):
        app.logger.exception("unhandled error: %s", err)
        return {"detail": "服务内部错误"}, 500

    return app


app = create_app()


if __name__ == "__main__":
    # 开发运行；生产建议 waitress-serve --port=8000 main:app
    app.run(host="127.0.0.1", port=8000, threaded=True, use_reloader=False)
