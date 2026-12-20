"""v5 大纲：用模型从页面文本生成章节目录（JSON）。"""

from __future__ import annotations

import json
import re

import httpx


def _clean(value: str):
    text_value = re.sub(r"^```(?:json)?|```$", "", (value or "").strip(), flags=re.MULTILINE).strip()
    start, end = text_value.find("["), text_value.rfind("]")
    if start >= 0 and end > start:
        text_value = text_value[start : end + 1]
    rows = json.loads(text_value)
    return rows if isinstance(rows, list) else []


def _call(base: str, model: str, key: str, prompt: str, max_tokens: int = 12000) -> str:
    host = httpx.URL(base).host or ""
    trust = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    with httpx.Client(timeout=300, trust_env=trust) as client:
        r = client.post(
            f"{base.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {key}"} if key else {},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
                "reasoning_effort": "low",
                "chat_template_kwargs": {"enable_thinking": False},
                "max_tokens": max_tokens,
            },
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"].get("content") or ""


def build_outline(layout: dict, llm: dict) -> list[dict]:
    pages = layout.get("pages") or []
    body_parts = [f"[p{p['page']}] {' '.join((p.get('text') or '').split())[:110]}" for p in pages]
    body = "\n".join(body_parts)
    template = (
        "你是文档结构分析助手。根据下面按页给出的文件文本，输出章节目录 JSON 数组。\n"
        "每项格式：{\"title\":\"标题\",\"summary\":\"不超过40字的概要\",\"pages\":[出现页码],\"level\":1或2}。\n"
        "只输出一个 JSON 数组，不要 Markdown、不要解释。跳过目录页和页眉页脚。\n"
        "level 1 为章/附录，level 2 为节；每章 summary 必须有内容。\n\n"
    )
    rows = []
    last = ""
    for limit, tokens in ((7000, 12000), (4000, 16000), (2500, 20000)):
        try:
            content = _call(llm["base_url"], llm["model"], llm.get("api_key") or "", template + body[:limit], max_tokens=tokens)
            rows = _clean(content) if content else []
            if rows:
                break
            last = "empty-content" if not content else "non-json"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {str(exc)[:120]}"
    if not rows:
        raise RuntimeError(f"IMAAS 大纲解析失败：{last}")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        pages_raw = row.get("pages") or []
        if isinstance(pages_raw, (int, float)):
            pages_raw = [int(pages_raw)]
        ps = None
        for v in pages_raw:
            try:
                ps = int(v)
                break
            except (TypeError, ValueError):
                continue
        if ps is None or ps < 1:
            continue
        items.append({
            "level": 2 if str(row.get("level")) == "2" else 1,
            "title": title[:200],
            "summary": str(row.get("summary") or "")[:160],
            "page_start": min(ps, layout.get("page_count") or ps),
        })
    # 排序并补页码范围
    items.sort(key=lambda x: x["page_start"])
    max_page = layout.get("page_count") or max((i["page_start"] for i in items), default=1)
    for i, e in enumerate(items):
        nxt = None
        for j in range(i + 1, len(items)):
            if items[j]["level"] <= e["level"]:
                nxt = items[j]["page_start"]
                break
        e["page_end"] = max(e["page_start"], (nxt - 1) if nxt else max_page)
    return items
