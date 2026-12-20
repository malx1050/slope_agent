"""解析率 v2：不重复计数的源文本并集。

有效文本 = 以下来源的源文本并集：
1. 产生规则/边坡/表格的源 chunk
2. 有大纲条目（items）的非根大纲节点覆盖的源 chunk
3. 未被上述覆盖的 chunk 中出现的 outline 标题/摘要文本
4. 文件描述对应的首个有效源 chunk
分母 = 全部源 chunk 字符数
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data/sqlite/slope_before_outline.db"
OUT = Path(__file__).resolve().parent.parent / "logs/v5-all"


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
    chunks = [dict(r) for r in conn.execute(
        "SELECT id,page,chunk_text FROM doc_chunk WHERE file_meta_id=? ORDER BY chunk_idx", (file_id,)
    ).fetchall()]
    total = sum(len(c["chunk_text"] or "") for c in chunks)
    by_page: dict[int, list[int]] = {}
    for c in chunks:
        by_page.setdefault(int(c["page"] or 1), []).append(int(c["id"]))
    used: set[int] = set()

    # 1. rule / slope source chunks
    for row in conn.execute(
        "SELECT DISTINCT ec.chunk_id FROM entity_chunk ec JOIN rule_lib r ON r.id=ec.entity_id "
        "WHERE ec.entity_type='rule' AND r.file_meta_id=?", (file_id,)
    ).fetchall():
        used.add(int(row[0]))
    for row in conn.execute(
        "SELECT DISTINCT ss.chunk_id FROM slope_source ss JOIN slope s ON s.id=ss.slope_id WHERE s.file_meta_id=?",
        (file_id,),
    ).fetchall():
        used.add(int(row[0]))

    # 2. table pages + non-root nodes that produced MODEL items
    nodes = list(_walk(root.get("children") or []))
    for n in nodes:
        items = n.get("items") or []
        if any("_node_key" in it for it in items):
            ps = n.get("page_start")
            pe = n.get("page_end") or ps
            if ps is not None:
                for p in range(int(ps), int(pe) + 1):
                    used.update(by_page.get(p, []))
    for n in _walk([root]):
        for it in n.get("items") or []:
            if it.get("paradigm_id") == "content.table" and it.get("page") is not None:
                used.update(by_page.get(int(it["page"]), []))

    # 4. file description: first non-empty chunk
    for c in chunks:
        if (c["chunk_text"] or "").strip():
            used.add(int(c["id"]))
            break

    used_chars = sum(len(c["chunk_text"] or "") for c in chunks if int(c["id"]) in used)

    # 3. outline titles/summaries occurring in unused chunks, counted once
    targets = []
    for n in nodes:
        for value in (n.get("title"), n.get("summary")):
            value = (value or "").strip()
            if len(value) >= 2:
                targets.append(value)
    extra = 0
    for c in chunks:
        if int(c["id"]) in used:
            continue
        body = c["chunk_text"] or ""
        matched = sum(len(t) for t in targets if t and t in body)
        extra += min(len(body), matched)

    effective = used_chars + extra
    ratio = round(effective / max(1, total), 4)
    unparsed = []
    for c in chunks:
        if int(c["id"]) in used:
            continue
        text_value = (c["chunk_text"] or "").strip()
        if text_value:
            unparsed.append({"page": c["page"], "text": text_value})
    tree["unparsed"] = unparsed
    counts = tree.setdefault("counts", {})
    all_items = []
    def _collect(x):
        for ch in x.get("children") or []:
            _collect(ch)
        all_items.extend(x.get("items") or [])
    _collect(root)
    counts["outline_node"] = len(list(_walk(root.get("children") or [])))
    counts["rule_text"] = sum(1 for x in all_items if str(x.get("paradigm_id") or "").startswith("rule."))
    counts["slope_text"] = sum(1 for x in all_items if str(x.get("paradigm_id") or "").startswith("slope."))
    counts["other_rule_text"] = sum(1 for x in all_items if x.get("paradigm_id") == "rule.misc")
    counts["other_info_text"] = sum(1 for x in all_items if x.get("paradigm_id") == "info.misc")
    counts["file_description_text"] = sum(1 for x in all_items if x.get("paradigm_id") == "info.file")
    counts["content_table"] = sum(1 for x in all_items if x.get("paradigm_id") == "content.table")
    counts["content_image"] = sum(1 for x in all_items if x.get("paradigm_id") == "content.image")
    counts.pop("effective_text_ratio_raw", None)
    counts.update({
        "total_text_chars": total,
        "effective_text_chars": effective,
        "effective_text_ratio": ratio,
        "total_chunk_count": len(chunks),
        "effective_chunk_count": len(used),
        "effective_text_formula": "v2-union: rule/slope/table source chunks ∪ non-root nodes with items ∪ outline title/summary in unused chunks ∪ first file-description chunk; 不重复计数",
        "unparsed_chunk_count": len(unparsed),
    })
    tmp = tree_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(tree, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(tree_path)
    return {"file_id": file_id, "ratio": ratio, "effective": effective, "total": total}


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    for path in sorted(OUT.glob("*/tree.json")):
        if path.parent.name.isdigit():
            result = recalc(int(path.parent.name), path, conn)
            print(result, flush=True)
    conn.close()


if __name__ == "__main__":
    main()
