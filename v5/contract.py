"""tree.json 契约归一化：文件属性、条目标识、items/images/tables 字段。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "logs" / "v5-all"
DB = ROOT / "data" / "sqlite" / "slope.db"


def _walk(nodes, path=""):
    for n in nodes:
        yield n, path
        yield from _walk(n.get("children") or [], f"{path}/{n.get('title') or ''}")


def normalize(file_id: int, tree_path: Path, conn: sqlite3.Connection) -> dict:
    data = json.loads(tree_path.read_text(encoding="utf-8"))
    fm = conn.execute("SELECT * FROM file_meta WHERE id=?", (file_id,)).fetchone()
    file_info = data.setdefault("file", {})
    if fm is not None:
        for key in ("doc_type", "standard_level", "standard_no", "doc_role", "status", "project_id", "pages", "image_pages", "image_count", "formula_chunks", "summary", "upload_time"):
            if key in fm.keys() and (file_info.get(key) in (None, "")):
                file_info[key] = fm[key]
    if not file_info.get("name") and fm is not None:
        file_info["name"] = fm["file_name"]
    # 分类属性补全
    name = file_info.get("name") or ""
    if not file_info.get("doc_type"):
        file_info["doc_type"] = "rule" if file_info.get("library") == "rule" else "case"
    if not file_info.get("standard_level"):
        if "JTG" in name or "JT/T" in name or "JTG/T" in name:
            file_info["standard_level"] = "行标"
        elif "GB" in name:
            file_info["standard_level"] = "国标"
        elif name.startswith("T/") or "T/" in name:
            file_info["standard_level"] = "团标"
    if not file_info.get("standard_no") and fm is not None:
        file_info["standard_no"] = fm["standard_no"] or ""
    if not file_info.get("doc_role"):
        file_info["doc_role"] = file_info.get("doc_type") or ""
    if not file_info.get("pages") and fm is not None:
        file_info["pages"] = fm["pages"]

    layout_path = tree_path.parent / "layout.json"
    page_text = []
    if layout_path.exists():
        try:
            layout = json.loads(layout_path.read_text(encoding="utf-8"))
            page_text = [((pg.get("text") or "").replace(" ", ""), int(pg.get("page") or 0)) for pg in layout.get("pages") or []]
        except Exception:
            page_text = []
    def locate_page(title, text):
        needle = (title or text or "").replace(" ", "")[:18]
        if needle:
            for txt, pg in page_text:
                if needle in txt:
                    return pg
        return None

    assigned = 0
    for node, path in list(_walk([data.get("outline") or {}])):
        seen = set()
        kept = []
        node_title = (node.get("title") or "").strip()
        for idx, it in enumerate(node.get("items") or []):
            key = (it.get("paradigm_id"), it.get("title") or "", it.get("markdown") or "")
            if key in seen:
                continue
            seen.add(key)
            if it.get("page") is None:
                it["page"] = locate_page(it.get("title") or "", it.get("markdown") or "") or node.get("page_start") or node.get("page_end") or 1
            if not it.get("id"):
                raw = "|".join([
                    str(file_id), path, str(idx), str(it.get("paradigm_id") or ""),
                    str(it.get("page") or ""), str(it.get("title") or ""),
                    (it.get("markdown") or "")[:120],
                ])
                it["id"] = "it-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
                assigned += 1
            it["title"] = it.get("title") or ""
            it["markdown"] = it.get("markdown") or ""
            fields = it.setdefault("fields", {}) or {}
            if not str(it.get("markdown") or "").strip():
                for key in ("rule_text", "content", "basic_info", "description", "summary"):
                    if str(fields.get(key) or "").strip():
                        it["markdown"] = fields.get(key)
                        break
            if not str(it.get("title") or "").strip() and it.get("markdown"):
                it["title"] = str(it["markdown"]).splitlines()[0][:80]
            it["fields"] = fields
            if str(it.get("paradigm_id") or "").startswith("rule."):
                raw_title = (it.get("title") or "").strip()
                body_text = fields.get("rule_text") or it.get("markdown") or ""
                if (not raw_title or raw_title.lower().endswith((".pdf", ".doc", ".docx")) or len(raw_title) > 45):
                    h = re.search(r"(\d+(?:\.\d+)*)\s+([^\s，。；、]{2,24})", body_text)
                    if h:
                        raw_title = f"{h.group(1)} {h.group(2)}"
                    elif node_title and not node_title.lower().endswith(".pdf"):
                        raw_title = node_title
                m = re.match(r"^(\d+(?:\.\d+)*)\s+(.*)$", raw_title)
                num, rest = (m.group(1), m.group(2)) if m else ("", raw_title)
                if node_title and rest.startswith(node_title):
                    it["title"] = f"{num} {node_title}".strip()
                else:
                    seg = rest.split()[0] if rest.split() else ""
                    if num and seg and len(seg) <= 30:
                        it["title"] = f"{num} {seg}"
                    elif num and node_title:
                        it["title"] = f"{num} {node_title}"
                    elif raw_title and len(raw_title) <= 40:
                        it["title"] = raw_title
                    elif node_title:
                        it["title"] = node_title
                    else:
                        it["title"] = raw_title[:40]
            it.setdefault("images", [])
            it.setdefault("tables", [])
            it.setdefault("paradigm_id", "")
            kept.append(it)
        node["items"] = kept
        node.setdefault("images", [])
        node.setdefault("images", [])
        node.setdefault("children", [])
        node.setdefault("content", [])
    data.setdefault("unparsed", [])
    data.setdefault("counts", {})
    try:
        from v5.media_link import link_tree
        link_tree(data)
    except Exception:
        pass
    tmp = tree_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(tree_path)
    return {"file_id": file_id, "assigned_ids": assigned, "file": file_info.get("name")}


def main() -> list[dict]:
    conn = sqlite3.connect(Path(os.environ.get('V5_DB_PATH', str(DB))))
    conn.row_factory = sqlite3.Row
    out = []
    for path in sorted(OUT.glob("*/tree.json")):
        if path.parent.name.isdigit():
            out.append(normalize(int(path.parent.name), path, conn))
    conn.close()
    (OUT / "contract_report.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
