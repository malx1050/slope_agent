"""v5 范式匹配：按大纲节点聚合正文，模型判断节点适用范式并抽取条目。"""

from __future__ import annotations

import json
import re

import httpx

RULE_FIELDS = "rule_text(规则条目), clause_no(条款号), hazard_type(灾害类型), conclusion(结论), standard_level(国标/行标/团标)"
SLOPE_FIELDS = "code(边坡编号), route(道路), station(桩号), hazard_type(灾害类型), basic_info(基本情况), damage_features(破坏特征), cause_mechanism(成因机制), stability(稳定性), risk_level_norm(高/中/低/待评估)"

RULE_IDS = ["rule.judge", "rule.grade", "rule.treat", "rule.misc"]
DOC_IDS = ["slope.landslide", "slope.rockfall", "slope.debris", "slope.flood", "info.misc", "issue.hazard", "measure.treat", "relation.entity"]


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
    with httpx.Client(timeout=240, trust_env=trust) as client:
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


def match_nodes(layout: dict, outline: list[dict], library: str, llm: dict, progress=None) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    allowed = RULE_IDS if library == "rule" else DOC_IDS
    fields = RULE_FIELDS if library == "rule" else SLOPE_FIELDS
    page_map = {p["page"]: (p.get("text") or "") for p in layout.get("pages") or []}
    total_nodes = max(1, len(outline))

    def work(node):
        ps, pe = node.get("page_start"), node.get("page_end")
        text = "\n".join(page_map.get(p, "") for p in range(ps, pe + 1))
        text = " ".join(text.split())[:3500]
        prompt = (
            f"你是公路边坡资料整理助手。下面是大纲节点「{node.get('title')}」（第{ps}-{pe}页）的正文。\n"
            f"请判断这段内容适用哪些范式，并按范式抽取。可用范式：{', '.join(allowed)}。\n"
            f"字段：{fields}。\n"
            "只输出 JSON 数组，每项 {\"paradigm_id\":\"\",\"title\":\"\",\"markdown\":\"\",\"fields\":{}}；"
            "markdown 保留原文表格与 GFM 管表；没有适用条目输出 []。不要解释。\n\n" + text
        )
        try:
            content = _call(llm["base_url"], llm["model"], llm.get("api_key") or "", prompt)
            rows = _clean(content)
        except Exception as exc:  # noqa: BLE001
            return {"node": node, "items": [], "error": str(exc)[:160]}
        items = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            pid = str(row.get("paradigm_id") or "").strip()
            md = str(row.get("markdown") or "").strip()
            if pid not in allowed or not md:
                continue
            items.append({
                "node_title": node.get("title"),
                "page": ps,
                "paradigm_id": pid,
                "title": str(row.get("title") or md.split("\n")[0][:80]),
                "markdown": md,
                "fields": row.get("fields") if isinstance(row.get("fields"), dict) else {},
            })
        return {"node": node, "items": items}

    results: list[dict | None] = [None] * len(outline)
    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(work, node): idx for idx, node in enumerate(outline)}
        for future in as_completed(futures):
            idx = futures[future]
            try:
                results[idx] = future.result()
            except Exception as exc:  # noqa: BLE001
                results[idx] = {"node": outline[idx], "items": [], "error": str(exc)[:160]}
            done += 1
            if progress:
                try:
                    progress(done, total_nodes)
                except Exception:  # noqa: BLE001
                    pass
    return [r for r in results if r is not None]
