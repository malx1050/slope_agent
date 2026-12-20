"""边坡风险评估：规则 + 相似案例 → 等级与依据。

用法：
    python skills/risk_assess/run.py cli <slope_no> <hazard_type> [params_json]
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

WORK = Path("data/work/risk")
PROMPT = """你是公路边坡地质灾害评估工程师。根据给出的规则条款和相似工点，对目标工点给出判断。

只输出 JSON：
{
  "level": "等级或结论",
  "judgement": "两三句话的判断",
  "basis": [{"source": "规范/资料名", "clause": "条款号或页码", "text": "原文摘录"}],
  "measures": ["建议措施"],
  "missing": ["缺失的关键参数"]
}

要求：
- 等级必须能对应到给出的条款或案例，不能凭常识编；
- 资料不足就写 level="资料不足"，并在 missing 里列出缺什么；
- 不要输出 JSON 以外的内容。
"""


def _params(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def context(slope_no: str, hazard_type: str, params: dict) -> dict:
    conn = db.connect()
    try:
        rules = conn.execute(
            "SELECT rule_code, rule_text, source_spec, clause_no, condition_json, risk_level "
            "FROM rule_lib WHERE status = 'active' AND (rule_text LIKE ? OR coalesce(condition_json,'') LIKE ?) "
            "LIMIT 20",
            (f"%{hazard_type}%", f"%{hazard_type}%"),
        ).fetchall()
        chunks = conn.execute(
            "SELECT c.id, c.page, c.chunk_text, c.summary, f.file_name FROM doc_chunk c "
            "JOIN file_meta f ON f.id = c.file_meta_id "
            "WHERE coalesce(f.library, 'doc') = 'doc' AND (c.chunk_text LIKE ? OR c.chunk_text LIKE ?) "
            "ORDER BY c.id DESC LIMIT 12",
            (f"%{slope_no}%", f"%{hazard_type}%"),
        ).fetchall()
    finally:
        conn.close()
    payload = {
        "slope_no": slope_no,
        "hazard_type": hazard_type,
        "params": params,
        "rules": [dict(row) for row in rules],
        "cases": [
            {"page": row["page"], "spec": row["file_name"], "text": (row["chunk_text"] or "")[:600]}
            for row in chunks
        ],
    }
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "context.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"rules": len(payload["rules"]), "cases": len(payload["cases"]), "path": str(WORK / "context.json")}


def _parse(text: str) -> dict:
    text = re.sub(r"^```(?:json)?", "", text.strip()).strip()
    text = re.sub(r"```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return {}
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return {}


def assess() -> dict:
    payload = json.loads((WORK / "context.json").read_text(encoding="utf-8"))
    from _shared.llm import struct_client

    client = struct_client()
    messages = [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)[:12000]},
    ]
    text = client.chat(messages, max_tokens=1400)
    (WORK / "raw.txt").write_text(text, encoding="utf-8")
    result = _parse(text)
    (WORK / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result or {"level": "资料不足", "judgement": "模型未给出可解析的结论", "basis": [], "measures": [], "missing": []}


def cli(argv) -> dict:
    slope_no = argv[0] if argv else ""
    hazard_type = argv[1] if len(argv) > 1 else "边坡"
    params = _params(argv[2] if len(argv) > 2 else None)
    if not slope_no:
        from _shared.runner import MissingArgs

        raise MissingArgs(["slope_no"])
    collected = context(slope_no, hazard_type, params)
    result = assess()
    return {"context": collected, "result": result}


STEPS = {
    "context": lambda argv: context(
        argv[0] if argv else "", argv[1] if len(argv) > 1 else "边坡", _params(argv[2] if len(argv) > 2 else None)
    ),
    "assess": lambda argv: assess(),
    "cli": cli,
}

if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "cli"
    handler = STEPS.get(step)
    if handler is None:
        print(json.dumps({"status": "failed", "data": {"message": f"未知步骤：{step}"}}, ensure_ascii=False))
        raise SystemExit(1)
    main(handler, sys.argv[2:])
