"""规则结构化：条款 → 可判定的规则行。

用法：
    python skills/rule_structuring/run.py cli [library]
    python skills/rule_structuring/run.py collect|extract|write ...
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_SKILLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_SKILLS)
sys.path.insert(0, _SKILLS)
sys.path.insert(0, _ROOT)

from _shared import db  # noqa: E402
from _shared.runner import main  # noqa: E402

WORK = Path("data/work/rules")
PROMPT = """你是公路地质灾害规范整理员。下面给出若干条规范条款，请抽出可以用于判定的规则。

只输出 JSON 数组，每项字段：
- rule_code: 简短英文代码，如 slope_grade_high
- clause_no: 条款号，如 5.2.3
- rule_text: 条款原文里表达判定的那一句（不超过 120 字）
- hazard_type: 适用灾害类型，取值 滑坡/崩塌/泥石流/地面塌陷/边坡/通用
- condition: 判定条件对象，如 {"slope_height": {"min": 30}, "rock_weathering": true}
- risk_level: 若条款给出等级就填（如 一级/二级/三级），没有就留空
- source_spec: 规范名称

条款里没有明确条件或等级的，不要硬造，直接跳过。只输出 JSON，不要解释。
"""


def _client():
    from _shared.llm import struct_client

    return struct_client()


def collect(library: str = "rule") -> dict:
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT c.id, c.page, c.clause, c.chunk_text, c.summary, f.file_name "
            "FROM doc_chunk c JOIN file_meta f ON f.id = c.file_meta_id "
            "WHERE coalesce(f.library, 'doc') = ? ORDER BY c.file_meta_id, c.chunk_idx",
            (library,),
        ).fetchall()
    finally:
        conn.close()
    payload = [
        {
            "id": row["id"],
            "page": row["page"],
            "clause": row["clause"],
            "text": (row["chunk_text"] or "")[:900],
            "spec": row["file_name"],
        }
        for row in rows
    ]
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "chunks.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"chunks": len(payload), "path": str(WORK / "chunks.json")}


def _parse_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1:
        return []
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return []


def extract(batch: int = 6, limit: int | None = None) -> dict:
    chunks = json.loads((WORK / "chunks.json").read_text(encoding="utf-8"))
    if limit:
        chunks = chunks[:limit]
    client = _client()
    rules: list[dict] = []
    failed = 0
    for start in range(0, len(chunks), batch):
        group = chunks[start : start + batch]
        lines = [
            f"[{index}] 规范：{item['spec']}｜条款：{item.get('clause') or '未标注'}\n{item['text']}"
            for index, item in enumerate(group)
        ]
        messages = [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": "\n\n".join(lines)},
        ]
        try:
            text = client.chat(messages, max_tokens=2000)
        except Exception:  # noqa: BLE001
            failed += 1
            continue
        parsed = _parse_json(text)
        if not parsed:
            failed += 1
            continue
        for item in parsed:
            if not isinstance(item, dict) or not item.get("rule_code"):
                continue
            item.setdefault("source_spec", group[0]["spec"])
            rules.append(item)
    (WORK / "rules.json").write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"rules": len(rules), "failed_batches": failed, "path": str(WORK / "rules.json")}


def write() -> dict:
    rules = json.loads((WORK / "rules.json").read_text(encoding="utf-8"))
    conn = db.connect()
    created = skipped = 0
    try:
        for rule in rules:
            code = str(rule.get("rule_code") or "").strip()
            clause = str(rule.get("clause_no") or "").strip()
            if not code:
                continue
            exists = conn.execute(
                "SELECT id FROM rule_lib WHERE rule_code = ? AND coalesce(clause_no, '') = ?",
                (code, clause),
            ).fetchone()
            if exists:
                skipped += 1
                continue
            condition = rule.get("condition")
            cur = conn.execute(
                "INSERT INTO rule_lib(rule_code, rule_text, source_spec, clause_no, condition_json, "
                "risk_level, status) VALUES (?, ?, ?, ?, ?, ?, 'active')",
                (
                    code[:64],
                    str(rule.get("rule_text") or "")[:2000],
                    str(rule.get("source_spec") or "")[:128],
                    clause[:64] or None,
                    json.dumps(condition, ensure_ascii=False) if condition else None,
                    (str(rule.get("risk_level"))[:32] if rule.get("risk_level") else None),
                ),
            )
            rule_id = cur.lastrowid
            db.record_revision(
                conn,
                "rule",
                rule_id,
                {
                    "rule_code": code,
                    "rule_text": rule.get("rule_text"),
                    "clause_no": clause,
                    "condition_json": json.dumps(condition, ensure_ascii=False) if condition else None,
                    "risk_level": rule.get("risk_level"),
                },
                action="create",
                message="从条款抽取规则",
            )
            created += 1
        conn.commit()
    finally:
        conn.close()
    return {"created": created, "skipped": skipped}


def cli(argv) -> dict:
    library = argv[0] if argv else "rule"
    collected = collect(library)
    extracted = extract()
    written = write()
    return {"collected": collected, "extracted": extracted, "written": written}


STEPS = {
    "collect": lambda argv: collect(argv[0] if argv else "rule"),
    "extract": lambda argv: extract(
        int(argv[0]) if argv else 6, int(argv[1]) if len(argv) > 1 else None
    ),
    "write": lambda argv: write(),
    "cli": cli,
}

if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "cli"
    handler = STEPS.get(step)
    if handler is None:
        print(json.dumps({"status": "failed", "data": {"message": f"未知步骤：{step}"}}, ensure_ascii=False))
        raise SystemExit(1)
    main(handler, sys.argv[2:])
