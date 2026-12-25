"""v5 model selection (IMAAS first)."""
from __future__ import annotations


def pick_imass(user_settings) -> dict | None:
    """Prefer IMAAS DeepSeek, then IMAAS Qwen, then default generation model."""
    models = []
    try:
        models = list((user_settings.data or {}).get("models") or [])
    except Exception:  # noqa: BLE001
        models = []
    imaas = [m for m in models if "ai.si.roadsdata.cn" in (m.get("base_url") or "")]
    for keyword in ("DeepSeek", "Qwen", "Paddle"):
        for m in imaas:
            if keyword.lower() in (m.get("model") or "").lower():
                return {"base_url": m["base_url"], "model": m["model"], "api_key": m.get("api_key") or ""}
    if imaas:
        m = imaas[0]
        return {"base_url": m["base_url"], "model": m["model"], "api_key": m.get("api_key") or ""}
    try:
        cfg = user_settings.model_config("gen")
        if cfg.get("base_url") and cfg.get("model"):
            return {"base_url": cfg["base_url"], "model": cfg["model"], "api_key": cfg.get("api_key") or ""}
    except Exception:  # noqa: BLE001
        pass
    return None
