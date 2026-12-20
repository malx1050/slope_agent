"""段落梗概生成：给已有资料补或重写梗概。

解决：入库时模型不可用或超预算的文档，事后可以一次性重新生成梗概。
边界：只调用整理模型并返回文本，不写库；失败返回 None 由调用方处理。
"""

from __future__ import annotations

import json
import re

PROMPT = (
    "下面是文档里的若干段落。请为每一段写一句不超过 60 字的中文梗概，"
    "概括这一段在讲什么，不要照抄原句，不要编造。\n"
    '只输出 JSON 数组，格式：[{"i":0,"summary":"..."}]，不要输出其他内容。\n\n'
)


def _clean_json(text: str) -> str:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    start, end = text.find("["), text.rfind("]")
    return text[start : end + 1] if start >= 0 and end > start else text


def summarize_batch(
    texts: list[str],
    base_url: str,
    model: str,
    api_key: str = "",
    batch_size: int = 3,
    timeout: int = 120,
) -> list[str | None] | None:
    """返回与 texts 等长的列表；单批失败只让该批为 None，不整体失败。"""
    import time

    import httpx

    if not texts or not base_url or not model:
        return None

    host = httpx.URL(base_url).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    out: list[str | None] = []

    def run_batch(client, batch):
        body = "\n\n".join(
            f"[{idx}] {' '.join(t.split())[:500]}" for idx, t in enumerate(batch)
        )
        resp = client.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers=headers,
            json={
                "model": model,
                "messages": [{"role": "user", "content": PROMPT + body}],
                "temperature": 0.1,
                "max_tokens": 600,
            },
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"].get("content") or ""
        rows = json.loads(_clean_json(content))
        return {int(r.get("i", -1)): str(r.get("summary") or "").strip() for r in rows}

    with httpx.Client(timeout=timeout, trust_env=trust_env) as client:
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            result = None
            for attempt in range(4):  # 失败重试，仍失败则该批留空
                try:
                    result = run_batch(client, batch)
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(2.0 * (attempt + 1))
            for idx in range(len(batch)):
                out.append((result or {}).get(idx) or None)
            time.sleep(1.0)  # 限速，避免触发云端速率限制
    return out if any(s for s in out) else None
