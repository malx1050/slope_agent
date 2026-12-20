"""判断一份资料该归入规则库还是案例库。

解决：聊天里直接传文件时，由助手决定归入哪个库，而不是让用户先选。
边界：只给建议与理由，不写库；模型不可用时按关键词兜底。
"""

from __future__ import annotations

import json

RULE_WORDS = (
    "规范", "标准", "规程", "技术要求", "判定", "条款", "附录", "条文",
    "等级划分", "容许值", "限值", "应满足", "不得小于", "不得大于",
)
CASE_WORDS = (
    "报告", "勘察", "设计", "评估", "案例", "工点", "监测", "处置",
    "施工", "工点编号", "结论", "建议",
)


def _score(text: str, words: tuple[str, ...]) -> int:
    return sum(text.count(word) for word in words)


def guess_by_keywords(text: str, filename: str) -> tuple[str, str]:
    sample = f"{filename} {text[:2000]}"
    rule_hits = _score(sample, RULE_WORDS)
    case_hits = _score(sample, CASE_WORDS)
    if rule_hits > case_hits * 1.5:
        return "rule", f"命中规范类词 {rule_hits} 次"
    if case_hits > rule_hits * 1.5:
        return "doc", f"命中报告类词 {case_hits} 次"
    if rule_hits > case_hits:
        return "rule", "规范类词略多"
    if case_hits > rule_hits:
        return "doc", "报告类词略多"
    return "doc", "没有明显特征，按案例处理"


def classify(text: str, filename: str, base_url: str = "", model: str = "", api_key: str = "") -> tuple[str, str]:
    """先给模型判断，失败或不确定时用关键词。"""
    if base_url and model:
        label = _ask_model(text, filename, base_url, model, api_key)
        if label:
            return label
    return guess_by_keywords(text, filename)


def _ask_model(text: str, filename: str, base_url: str, model: str, api_key: str) -> tuple[str, str] | None:
    import httpx

    prompt = (
        "下面是一份公路边坡资料的开头。判断它更适合放进「规则库」（规范、标准、判定依据、条款）"
        "还是「案例库」（勘察报告、设计、评估、工点案例）。"
        '只输出 JSON：{"library":"rule 或 doc","reason":"不超过 20 字"}。\n\n'
        f"文件名：{filename}\n正文：\n{text[:1200]}"
    )
    host = httpx.URL(base_url).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=20, trust_env=trust_env) as client:
            resp = client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0,
                    "max_tokens": 120,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"].get("content") or ""
        start, end = content.find("{"), content.rfind("}")
        data = json.loads(content[start : end + 1]) if start >= 0 else {}
        library = str(data.get("library") or "").strip()
        reason = str(data.get("reason") or "").strip()
        if library in ("rule", "doc"):
            return library, reason or "模型判断"
    except Exception:  # noqa: BLE001 - 模型不可用就走关键词
        return None
    return None
