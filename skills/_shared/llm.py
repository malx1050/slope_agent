"""技能侧的结构化生成客户端：优先用云端文本模型，本地模型太慢。

解决：规则抽取 / 风险评估要稳定 JSON，用 CLEAN_* 或 SUMMARIZE_* 的云端配置。
边界：只建客户端，不做重试以外的业务处理。
"""

from __future__ import annotations

import os

from _shared.env import load_env

load_env()


def struct_client():
    from core.clients import ChatClient

    base = (os.environ.get("CLEAN_BASE_URL") or os.environ.get("SUMMARIZE_BASE_URL", "")).strip()
    key = (os.environ.get("CLEAN_API_KEY") or os.environ.get("SUMMARIZE_API_KEY", "")).strip()
    model = (os.environ.get("CLEAN_MODEL") or os.environ.get("SUMMARIZE_MODEL") or "qwen-plus").strip()
    return ChatClient(base, key, model, 120, 2)
