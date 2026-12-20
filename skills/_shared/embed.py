"""技能脚本侧文本编码客户端（调用本地 bge 服务）。

解决：把文本编码为向量，供 pdf_text_parse 入库与 rag_retrieve 查询共用。
边界：只做 HTTP 调用，服务不可用时返回空列表（由调用方降级，不抛异常）。
"""

from __future__ import annotations

import os

import httpx
from _shared.env import load_env

load_env()


def embed_texts(texts: list[str], batch_size: int = 8) -> list[list[float]]:
    base = os.environ.get("EMBED_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/")
    model = os.environ.get("EMBED_MODEL", "bge-m3")
    if not texts:
        return []

    # 技能进程不引入 SDK：单次调用用 httpx 即可，但要绕过本地地址的系统代理
    host = httpx.URL(base).host or ""
    trust_env = host not in ("127.0.0.1", "localhost", "::1", "0.0.0.0")

    out: list[list[float]] = []
    try:
        with httpx.Client(timeout=120, trust_env=trust_env) as client:
            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                r = client.post(
                    f"{base}/embeddings",
                    json={"model": model, "input": batch},
                )
                r.raise_for_status()
                out.extend(item["embedding"] for item in r.json()["data"])
        return out
    except Exception:  # noqa: BLE001 - 编码服务不可用，调用方降级
        return []
