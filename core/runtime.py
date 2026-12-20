"""问答会话与运行状态。

解决：把会话落库、执行追踪和健康检查从编排循环里抽出来，保持 agent 只管 ReAct。
边界：只做持久化与状态汇总，不做业务判断。
"""

from __future__ import annotations

import json
from pathlib import Path


def app_version() -> str:
    try:
        return Path("VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def save_message(session_factory, session_id: str, role: str, content: str, trace_id: str) -> None:
    from db import repo

    try:
        sess = session_factory()
        try:
            repo.touch_session(sess, session_id)
            repo.add_chat(sess, session_id, role, content, trace_id=trace_id)
            if role == "user":
                repo.set_title_if_empty(sess, session_id, content)
        finally:
            sess.close()
    except Exception:  # noqa: BLE001 - 落库失败不阻断对话
        pass


def save_trace(session_factory, trace_id, action, target=None, status="ok", cost_ms=None) -> None:
    from db import repo

    try:
        sess = session_factory()
        try:
            repo.add_trace(sess, trace_id, action, target, None, status, cost_ms)
        finally:
            sess.close()
    except Exception:  # noqa: BLE001
        pass


def health(settings, engine, session_factory, registry, load_errors, prompt_chars, vec_loaded, tools_count, model_config) -> dict:
    """装配摘要，接口 /api/health 直接返回。"""
    models = {}
    for role in ("laya", "embed", "gen"):
        base = model_config(role)["base_url"]
        models[role] = _reachable(base)

    return {
        "skills_loaded": len(registry),
        "skills_disabled": [s.name for s in registry.values() if not s.enabled],
        "load_errors": load_errors,
        "prompt_chars": prompt_chars,
        "db_readable": _db_readable(engine),
        "vec_loaded": vec_loaded,
        "models": models,
        "tools": tools_count,
        "version": app_version(),
    }


def _reachable(base_url: str) -> bool:
    import httpx

    try:
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            return client.get(base_url.rstrip("/") + "/models").status_code < 500
    except Exception:  # noqa: BLE001
        return False


def _db_readable(engine) -> bool:
    from sqlalchemy import text

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False


def dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)
