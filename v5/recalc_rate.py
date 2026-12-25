"""v5 解析率：只使用 v5 layout 页面文本，不再读取旧 doc_chunk/rule_lib/slope。"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
DB = Path(__file__).resolve().parent.parent / "data" / "sqlite" / "slope.db"


def _walk(nodes):
    for n in nodes:
        yield n
        yield from _walk(n.get("children") or [])


def recalc(file_id: int, tree_path: Path, conn: sqlite3.Connection) -> dict:
    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    fm = conn.execute("SELECT * FROM file_meta WHERE id=?", (file_id,)).fetchone()
    if fm is not None:
        file_info = tree.setdefault("file", {})
        for key in ("doc_type", "standard_level", "standard_no", "doc_role", "status", "project_id", "pages", "image_pages", "image_count", "formula_chunks", "summary", "upload_time"):
            if key in fm.keys():
                file_info[key] = fm[key]
    root = tree.get("outline") or {}
    layout_path = tree_path.parent / "layout.json"
    pages = []
    if layout_path.exists():
        try:
            layout = json.loads(layout_path.read_text(encoding="utf-8"))
            pages = layout.get("pages") or []
        except Exception:
            pages = []
    page_text = {int(p.get("page") or 0): (p.get("text") or "") for p in pages}
    total = sum(len(t) for t in page_text.values())
    used_pages = set()
    for n in _walk([root]):
        if any(it.get("_node_key") for it in n.get("items") or []):
            ps = n.get("page_start")
            pe = n.get("page_end") or ps
            if ps is not None:
                used_pages.update(range(int(ps), int(pe) + 1))
    # table pages and first file description page
    for n in _walk([root]):
        for it in n.get("items") or []:
            if it.get("tables"):
                for t in it.get("tables") or []:
                    if t.get("page"):
                        used_pages.add(int(t["page"]))
    first_page = next((p for p in page_text if page_text[p].strip()), 1)
    used_pages.add(first_page)
    effective = sum(len(page_text.get(p, "")) for p in used_pages)
    ratio = round(effective / max(1, total), 4)
    tree["unparsed"] = tree.get("unparsed") or []
    counts = tree.setdefault("counts", {})
    all_items = []
    for n in _walk([root]):
        all_items.extend(n.get("items") or [])
    counts["outline_node"] = len(list(_walk(root.get("children") or [])))
    counts["rule_text"] = sum(1 for x in all_items if str(x.get("paradigm_id") or "").startswith("rule.") and x.get("paradigm_id") != "rule.misc")
    counts["slope_text"] = sum(1 for x in all_items if str(x.get("paradigm_id") or "").startswith("slope."))
    counts["other_rule_text"] = sum(1 for x in all_items if x.get("paradigm_id") == "rule.misc")
    counts["other_info_text"] = sum(1 for x in all_items if x.get("paradigm_id") == "info.misc")
    counts["file_description_text"] = sum(1 for x in all_items if x.get("paradigm_id") == "info.file")
    counts["content_table"] = sum(len(x.get("tables") or []) for x in all_items) + sum(1 for x in all_items if x.get("paradigm_id") == "content.table")
    counts["content_image"] = sum(len(x.get("images") or []) for x in all_items) + sum(1 for x in all_items if x.get("paradigm_id") == "content.image")
    counts.update({
        "total_text_chars": total,
        "effective_text_chars": effective,
        "effective_text_ratio": ratio,
        "total_chunk_count": len(page_text),
        "effective_chunk_count": len(used_pages),
        "effective_text_formula": "v5: layout pages covered by model nodes/tables + first page; no old doc_chunk/rule_lib/slope",
        "unparsed_chunk_count": len(tree.get("unparsed") or []),
    })
    tmp = tree_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(tree, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(tree_path)
    return {"file_id": file_id, "ratio": ratio, "effective": effective, "total": total}


def main() -> None:
    conn = sqlite3.connect(Path(os.environ.get("V5_DB_PATH", str(DB))))
    conn.row_factory = sqlite3.Row
    for path in sorted(OUT.glob("*/tree.json")):
        if path.parent.name.isdigit():
            print(recalc(int(path.parent.name), path, conn), flush=True)
    conn.close()


if __name__ == "__main__":
    main()
