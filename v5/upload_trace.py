"""上传链路埋点：记录登记后与 v5 抽取后两个关键点。"""

from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "logs" / "v5-all"
TRACE = ROOT / "logs" / "upload_trace.jsonl"


def _walk(n):
    yield n
    for ch in n.get("children") or []:
        yield from _walk(ch)


def tree_metrics(file_id: int) -> dict:
    path = OUT / str(file_id) / "tree.json"
    if not path.exists():
        return {"tree_exists": False}
    data = json.loads(path.read_text(encoding="utf-8"))
    counts = data.get("counts") or {}
    items = []
    for node in _walk(data.get("outline") or {}):
        items.extend(node.get("items") or [])
    empty = 0
    rule_empty = 0
    for it in items:
        if not str(it.get("markdown") or "").strip():
            empty += 1
            if str(it.get("paradigm_id") or "").startswith("rule."):
                rule_empty += 1
    llm_info = {}
    llm_path = OUT / str(file_id) / "llm.json"
    if llm_path.exists():
        try:
            llm_info = json.loads(llm_path.read_text(encoding="utf-8"))
        except Exception:
            llm_info = {}
    return {
        "tree_exists": True,
        "llm_model": (llm_info or {}).get("model", ""),
        "llm_fallback": bool((llm_info or {}).get("fallback")),
        "counts": counts,
        "total_items": len(items),
        "empty_items": empty,
        "empty_rule_items": rule_empty,
        "outline_nodes": counts.get("outline_node") or 0,
        "tables": counts.get("content_table") or 0,
        "images": counts.get("content_image") or 0,
        "ratio": counts.get("effective_text_ratio") or 0,
    }


def mark_interrupted() -> None:
    """服务重启后把上次仍在 running 的任务标记为中断。"""
    path = OUT / "status.json"
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    changed = False
    now = time.time()
    for fid, item in list(data.items()):
        if isinstance(item, dict) and item.get("status") == "running":
            data[fid] = {"status": "failed", "error": "服务重启，解析中断，请重新上传", "failed_at": now}
            changed = True
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def record(stage: str, file_id: int | None = None, **payload) -> dict:
    event = {"stage": stage, "ts": time.time(), "file_id": file_id, **payload}
    TRACE.parent.mkdir(parents=True, exist_ok=True)
    with TRACE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    if file_id is not None:
        path = OUT / str(file_id) / "upload_trace.json"
        try:
            current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        except Exception:
            current = []
        current.append(event)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return event
