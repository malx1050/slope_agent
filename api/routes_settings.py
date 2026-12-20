"""用户设置接口：模型库增删改、任务分配与模型探测（Flask 蓝图）。"""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

bp = Blueprint("settings", __name__)

ROLES = ("laya", "embed", "gen")


def _effective_summary() -> dict:
    """对外只暴露地址与模型名，密钥一律不外传。"""
    out = {}
    for role in ROLES:
        cfg = current_app.agent.model_config(role)
        out[role] = {
            "base_url": cfg.get("base_url", ""),
            "model": cfg.get("model", ""),
            "has_key": bool(cfg.get("api_key")),
        }
    return out


def _payload(extra: dict | None = None) -> dict:
    data = current_app.user_settings.get()
    data["effective"] = _effective_summary()
    if extra:
        data.update(extra)
    return data


@bp.get("/settings")
def get_settings():
    return jsonify(_payload())


@bp.get("/models")
def list_remote_models():
    """列出某个 OpenAI 兼容服务上已有的模型，供填写模型名时选择。"""
    import httpx

    base = (request.args.get("base_url") or "").strip()
    key = (request.args.get("api_key") or "").strip()
    if not base:
        return jsonify({"models": [], "detail": "缺少 base_url"})

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(timeout=5, trust_env=False) as client:
            resp = client.get(base.rstrip("/") + "/models", headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        ids = [m.get("id") for m in payload.get("data", []) if m.get("id")]
        return jsonify({"models": sorted(ids)})
    except Exception as exc:  # noqa: BLE001 - 服务不可达返回空列表而不是 500
        return jsonify({"models": [], "detail": str(exc)[:160]})


@bp.post("/models")
def add_model():
    body = request.get_json(silent=True) or {}
    if not (body.get("model") or "").strip():
        return jsonify({"detail": "请填写模型名"}), 400
    data = current_app.user_settings.add_model(
        body.get("name", ""), body.get("base_url", ""), body.get("model", ""), body.get("api_key", "")
    )
    data["effective"] = _effective_summary()
    return jsonify(data)


@bp.put("/models/<model_id>")
def update_model(model_id: str):
    body = request.get_json(silent=True) or {}
    try:
        data = current_app.user_settings.update_model(model_id, body)
    except KeyError:
        return jsonify({"detail": "找不到这个模型"}), 404
    current_app.agent.reload_models()
    data["effective"] = _effective_summary()
    data["reloaded"] = True
    return jsonify(data)


@bp.delete("/models/<model_id>")
def delete_model(model_id: str):
    try:
        data = current_app.user_settings.delete_model(model_id)
    except KeyError:
        return jsonify({"detail": "找不到这个模型"}), 404
    current_app.agent.reload_models()
    data["effective"] = _effective_summary()
    data["reloaded"] = True
    return jsonify(data)


@bp.get("/settings/workers")
def get_workers():
    return jsonify({"workers": current_app.task_store._executor._max_workers})


@bp.put("/settings/workers")
def set_workers():
    from concurrent.futures import ThreadPoolExecutor

    body = request.get_json(silent=True) or {}
    try:
        workers = int(body.get("workers", 2))
    except (TypeError, ValueError):
        return jsonify({"detail": "workers 必须是整数"}), 400
    workers = max(1, min(6, workers))

    app = current_app._get_current_object()
    app.task_store._executor.shutdown(wait=False)
    app.task_store._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="slope-task")

    env_path = Path(app.root_path) / ".env"
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
        lines = [line for line in lines if not line.startswith("UPLOAD_WORKERS=")]
        lines.append(f"UPLOAD_WORKERS={workers}")
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return jsonify({"workers": workers})


@bp.put("/settings")
def update_settings():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"detail": "请求体必须是 JSON 对象"}), 400

    if "tasks" in body:
        current_app.user_settings.set_tasks(body["tasks"])
        current_app.agent.reload_models()

    data = _payload()
    data["effective"] = _effective_summary()
    if "tasks" in body:
        data["reloaded"] = True
    return jsonify(data)
