"""v5-only retrieval over logs/v5-all trees (keyword/lexical, no old doc_chunk)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "logs" / "v5-all"


def _walk(n):
    yield n
    for ch in n.get("children") or []:
        yield from _walk(ch)


def iter_items(library: str | None = None):
    for path in sorted(OUT.glob("*/tree.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file = data.get("file") or {}
        lib = file.get("library") or "doc"
        if library and lib != library:
            continue
        file_id = int(file.get("id") or path.parent.name)
        file_name = file.get("name") or ""
        for node in _walk(data.get("outline") or {}):
            for it in node.get("items") or []:
                yield {
                    "file_id": file_id,
                    "file_name": file_name,
                    "library": lib,
                    "item_id": it.get("id"),
                    "paradigm_id": it.get("paradigm_id") or "",
                    "title": it.get("title") or "",
                    "markdown": it.get("markdown") or "",
                    "page": it.get("page"),
                    "fields": it.get("fields") or {},
                    "status": it.get("status") or "draft",
                }


def search(query: str, top_k: int = 8, library: str | None = None) -> list[dict]:
    q = (query or "").strip().lower()
    if not q:
        return []
    terms = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{1,}", q)
    terms = [t for t in terms if len(t) >= 2 or t.isdigit()]
    if not terms:
        terms = [q]
    scored = []
    for item in iter_items(library=library):
        fields = item["fields"]
        field_text = json.dumps(fields, ensure_ascii=False)
        title = item["title"].lower()
        markdown = item["markdown"].lower()
        fname = item["file_name"].lower()
        text = " ".join([title, markdown, field_text.lower(), fname])
        score = 0.0
        for t in terms:
            if t in title:
                score += 8
            if t in field_text.lower():
                score += 5
            if t in fname:
                score += 3
            if t in markdown or t in text:
                score += min(4, text.count(t))
        if q in title or q in fname:
            score += 12
        if score <= 0:
            continue
        scored.append((score, item))
    scored.sort(key=lambda x: (-x[0], x[1]["file_id"], x[1]["page"] or 0))
    out = []
    for score, item in scored[:top_k]:
        fields = item["fields"]
        out.append({
            "chunk_id": None,
            "item_id": item["item_id"],
            "file_id": item["file_id"],
            "spec": item["file_name"],
            "doc_type": item["library"],
            "page": item["page"],
            "clause": fields.get("clause_no") or fields.get("code") or "",
            "title": item["title"],
            "text": item["markdown"],
            "paradigm_id": item["paradigm_id"],
            "fields": fields,
            "similarity": round(float(score), 3),
        })
    return out


def tree_summary() -> dict:
    files = []
    for path in sorted(OUT.glob("*/tree.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file = data.get("file") or {}
        file_id = int(file.get("id") or path.parent.name)
        items = []
        for node in _walk(data.get("outline") or {}):
            items.extend(node.get("items") or [])
        files.append({
            "id": f"file:{file_id}",
            "label": file.get("name") or f"file {file_id}",
            "kind": "file",
            "file_id": file_id,
            "library": file.get("library") or "doc",
            "pages": (data.get("counts") or {}).get("total_chunk_count") or 0,
            "chunks": len(items),
            "summary": f"{len(items)} 条",
        })
    return {"id": "root", "label": "v5 知识库", "kind": "root", "children": files}
