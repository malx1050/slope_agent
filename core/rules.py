"""结构化规则抽取：把规范段落转成规则条目（条件 + 等级 + 出处）。

解决：规则库需要可用于判定的结构化条目，而不是一堆原文段落。
边界：只做抽取与校验，不执行判定；模型不可用或输出不合法时返回空列表。
"""

from __future__ import annotations

import json
import re

PROMPT = """你是公路边坡规范整理助手。下面是一份规范里的若干段落。
请抽取其中**可以直接用于判定**的规则，每条包含：
- clause_no：条款号（没有就写"未标注"）
- hazard_type：适用的灾害类型，如 崩塌 / 滑坡 / 边坡 / 泥石流（不确定就写""）
- condition：判定条件的自然语言描述
- params：可执行条件的对象，键为参数名，值为 {"min":..,"max":..} 或 {"eq":..} 或 {"in":[..]}；
  数值区间按左闭右开理解（min 含、max 不含）。没有数值条件就写 {}
- level：结论等级（如 稳定 / 欠稳定 / 不稳定 / 一级 / 二级，没有就写""）
- text：规则原文出处（≤80 字）

只输出 JSON 数组，例如：
[{"clause_no":"5.2.3","hazard_type":"滑坡","condition":"暴雨工况且 K<1.05","params":{"k":{"max":1.05}},"level":"不稳定","text":"..."}]
没有可抽取的规则就输出 []。

段落：
{body}
"""


def _clean_json(text: str) -> str:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    start, end = text.find("["), text.rfind("]")
    return text[start : end + 1] if start >= 0 and end > start else text


def extract(texts: list[str], base_url: str, model: str, api_key: str = "", timeout: int = 240) -> list[dict]:
    import httpx

    if not texts or not base_url or not model:
        return []
    body = "\n\n".join(" ".join(t.split())[:1200] for t in texts[:6])
    host = httpx.URL(base_url).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=timeout, trust_env=trust_env) as client:
            resp = client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": PROMPT.replace("{body}", body)}],
                    "temperature": 0.1,
                    "max_tokens": 1200,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"].get("content") or ""
        rows = json.loads(_clean_json(content))
    except Exception as exc:  # noqa: BLE001 - 调用或解析失败要能和「没抽到规则」区分
        raise RuntimeError(f"规则抽取失败：{exc}") from exc

    out = []
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        if not isinstance(row, dict):
            continue
        condition = str(row.get("condition") or "").strip()
        if not condition:
            continue
        hazard_type = str(row.get("hazard_type") or "").strip()
        raw_params = row.get("params")
        params = (
            {str(k).strip().lower(): v for k, v in raw_params.items()}
            if isinstance(raw_params, dict)
            else {}
        )
        out.append(
            {
                "rule_code": f"AI-{index + 1}",
                "clause_no": str(row.get("clause_no") or "未标注")[:60],
                "hazard_type": hazard_type,
                "condition": condition[:300],
                "params": params,
                "level": str(row.get("level") or "")[:32],
                "text": str(row.get("text") or "")[:200],
            }
        )
    return out


_MODAL = re.compile(r"(应|宜|不得|不应|不宜|必须|严禁|不小于|不大于|大于|小于)")
_LEVEL = re.compile(
    r"(危险性(?:较)?大|危险性中等|危险性中|危险性(?:较)?小|不稳定|欠稳定|稳定|一级|二级|三级|轻度|中度|重度)"
)


def extract_heuristic(texts: list[str], limit: int = 40) -> list[dict]:
    """离线兜底：从含“应/宜/不得/不小于”等模态词的句子生成规则草稿。

    模型不可用或返回空时使用；每条规则天然引用所在片段。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for text in texts or []:
        body = " ".join((text or "").split())
        for sent in re.split(r"[。；\n]", body):
            s = sent.strip()
            if not (8 <= len(s) <= 160) or s in seen:
                continue
            if not _MODAL.search(s):
                continue
            seen.add(s)
            level_match = _LEVEL.search(s)
            clause_match = re.search(r"(\d+(?:\.\d+){1,3})", body)
            out.append(
                {
                    "rule_code": f"HEUR-{len(out) + 1}",
                    "clause_no": clause_match.group(1) if clause_match else "未标注",
                    "hazard_type": "",
                    "condition": s[:300],
                    "params": {},
                    "level": level_match.group(1) if level_match else "",
                    "text": "",
                }
            )
            if len(out) >= limit:
                return out
    return out
