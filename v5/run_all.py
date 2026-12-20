"""全量 v5 处理：所有文件 → 版面解析 → IMAAS 大纲 → 树（items/images/content）→ 事务校验。"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.user_settings import UserSettings  # noqa: E402
from db.extract_auto import pick_imass  # noqa: E402
from v5.layout import parse_pdf  # noqa: E402
from v5.matcher import match_nodes  # noqa: E402
from v5.outline import build_outline  # noqa: E402

DB = ROOT / "data/sqlite/slope_before_outline.db"
OUT = ROOT / "logs/v5-all"


def _parse_ocr_table(lines, start):
    if start + 1 >= len(lines):
        return None
    header = lines[start + 1].split()
    if len(header) < 2:
        return None
    rows = []
    i = start + 2
    while i < len(lines):
        line = lines[i].strip()
        if not line or re.match(r"^\d+(\.\d+)+", line) or line.startswith("注") or re.match(r"^表\s*\d", line):
            break
        toks = line.split()
        cells = [toks[0]]
        j = 1
        while j < len(toks):
            if j + 1 < len(toks) and toks[j].endswith(",") and re.match(r"^[<≤≥>]?\d", toks[j + 1]):
                cells.append(toks[j] + " " + toks[j + 1])
                j += 2
            else:
                cells.append(toks[j])
                j += 1
        if len(cells) >= len(header):
            rows.append(cells[: len(header)])
        i += 1
    if not rows:
        return None
    md = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    for row in rows:
        md.append("| " + " | ".join(row) + " |")
    return {"title": lines[start].strip(), "markdown": "\n".join(md)}


def ocr_tables(pages_text):
    out = []
    for page, text in pages_text.items():
        lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if re.match(r"^表\s*\d", line):
                t = _parse_ocr_table(lines, i)
                if t:
                    out.append({"page": page, **t})
    return out


def deepest(nodes, page):
    best = None
    best_level = -1
    for n in nodes:
        ps = n.get("page_start")
        pe = n.get("page_end") or ps
        if ps is not None and ps <= page <= pe and (n.get("level") or 0) > best_level:
            best = n
            best_level = n.get("level") or 0
    return best


def walk(nodes, fn):
    for n in nodes:
        fn(n)
        walk(n.get("children") or [], fn)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    status_file = OUT / "status.json"
    status = json.loads(status_file.read_text(encoding="utf-8")) if status_file.exists() else {}
    llm = pick_imass(UserSettings(str(ROOT / "data/settings.json")))
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    files = conn.execute("SELECT * FROM file_meta ORDER BY id").fetchall()
    arg_ids = {int(x) for x in sys.argv[1:] if x.isdigit()}
    if arg_ids:
        files = [f for f in files if int(f["id"]) in arg_ids]
    for f in files:
        fid = int(f["id"])
        if (OUT / str(fid) / "tree.json").exists():
            print(f"[skip] {fid}", flush=True)
            continue
        status[str(fid)] = {"status": "running", "started": time.time()}
        status_file.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[start] {fid} {f['file_name']}", flush=True)
        try:
            if not f["file_path"] or not Path(f["file_path"]).exists():
                raise FileNotFoundError(f["file_path"])
            out = OUT / str(fid)
            out.mkdir(parents=True, exist_ok=True)
            layout = parse_pdf(f["file_path"], str(out))
            (out / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
            chunks = conn.execute(
                "SELECT page, chunk_text FROM doc_chunk WHERE file_meta_id=? ORDER BY chunk_idx", (fid,)
            ).fetchall()
            pages_text = defaultdict(str)
            for c in chunks:
                pages_text[int(c["page"] or 1)] += (c["chunk_text"] or "") + "\n"
            # 扫描页没有文字层时，使用已有 OCR 文本
            has_chunks = any((c["chunk_text"] or "").strip() for c in chunks)
            for p in layout["pages"]:
                # 有库内文本时全部使用同一口径；没有 chunk 的文件才用 PDF 文本
                if has_chunks:
                    p["text"] = pages_text.get(p["page"], "")
                elif len((p.get("text") or "").strip()) < 40:
                    p["text"] = pages_text.get(p["page"], "")
            tables = ocr_tables({p["page"]: p["text"] for p in layout["pages"]})
            outline = build_outline(layout, llm)
            if not outline:
                outline = [{"level": 1, "title": f["file_name"], "summary": "文档总览", "page_start": 1, "page_end": layout.get("page_count") or 1}]
            elif len(outline) == 1:
                outline[0]["page_end"] = layout.get("page_count") or outline[0]["page_end"]
            # 模型按大纲节点重新抽取（低覆盖章节的补充）
            model_results = match_nodes(layout, outline, f["library"], llm)
            model_notes = []
            for res in model_results:
                node_info = res.get("node") or {}
                for it in res.get("items") or []:
                    model_notes.append(dict(it, _node_key=(node_info.get("title"), node_info.get("page_start"))))
            # items from existing collection, remapped to new outline
            notes = []
            for r in conn.execute("SELECT * FROM rule_lib WHERE file_meta_id=? ORDER BY id", (fid,)).fetchall():
                pg = conn.execute(
                    "SELECT page FROM entity_chunk WHERE entity_type='rule' AND entity_id=? AND page IS NOT NULL LIMIT 1",
                    (r["id"],),
                ).fetchone()
                notes.append({
                    "paradigm_id": {"grade": "rule.grade", "treat": "rule.treat"}.get(r["rule_type"], "rule.judge"),
                    "title": (r["rule_text"] or "")[:80],
                    "markdown": r["rule_text"] or "",
                    "page": pg[0] if pg else None,
                    "fields": {"rule_text": r["rule_text"], "clause_no": r["clause_no"], "hazard_type": r["hazard_type"], "conclusion": r["conclusion"], "standard_level": r["standard_level"], "rule_code": r["rule_code"], "source_spec": r["source_spec"]},
                })
            for s in conn.execute("SELECT * FROM slope WHERE file_meta_id=? ORDER BY id", (fid,)).fetchall():
                pg = conn.execute(
                    "SELECT dc.page FROM slope_source ss LEFT JOIN doc_chunk dc ON dc.id=ss.chunk_id WHERE ss.slope_id=? LIMIT 1",
                    (s["id"],),
                ).fetchone()
                h = s["hazard_type"] or ""
                pid = "slope.debris" if "泥石" in h else "slope.flood" if ("水毁" in h or "洪水" in h) else "slope.rockfall" if ("崩塌" in h or "危岩" in h) else "slope.landslide"
                md = "\n\n".join(x for x in [
                    f"编号：{s['code']}", f"灾害类型：{s['hazard_type']}", f"基本情况：{s['basic_info']}",
                    f"破坏特征：{s['damage_features']}", f"成因机制：{s['cause_mechanism']}", f"稳定性：{s['stability']}",
                ] if x and not x.endswith("：None"))
                notes.append({
                    "paradigm_id": pid, "title": s["code"] or s["name"] or "",
                    "markdown": md, "page": pg[0] if pg else None,
                    "fields": {"code": s["code"], "route": s["route"], "station": s["station"], "hazard_type": s["hazard_type"], "basic_info": s["basic_info"]},
                })
            for r in conn.execute("SELECT * FROM other_rule WHERE file_id=? ORDER BY id", (fid,)).fetchall():
                notes.append({"paradigm_id": "rule.misc", "title": r["title"] or "其他规则文本", "markdown": r["content"] or "", "page": None, "fields": {"title": r["title"]}})
            for r in conn.execute("SELECT * FROM info_item WHERE file_id=? ORDER BY id", (fid,)).fetchall():
                notes.append({"paradigm_id": "info.misc", "title": r["title"] or "其他资讯", "markdown": r["content"] or "", "page": None, "fields": {"title": r["title"]}})
            # items and images into new outline
            for t in tables:
                notes.append({"paradigm_id": "content.table", "title": t["title"], "markdown": t["markdown"], "page": t["page"], "fields": {"title": t["title"]}})
            images = [i for p in layout["pages"] for i in p.get("images") or []]
            for im in images:
                notes.append({"paradigm_id": "content.image", "title": f"图片 p{im['page']}", "markdown": f"![图片]({Path(im['file']).relative_to(out).as_posix()})", "page": im["page"], "fields": {"file": im["file"], "bbox": im["bbox"]}})
            notes.extend(model_notes)
            roots = []
            for o in outline:
                node = {"id": f"n{o['page_start']}-{len(roots)}", "level": o["level"], "title": o["title"], "summary": o["summary"], "page_start": o["page_start"], "page_end": o["page_end"], "content": [], "images": [], "items": [], "children": []}
                roots.append(node)
            # hierarchy by level
            stack = []
            for n in roots:
                while stack and stack[-1]["level"] >= n["level"]:
                    stack.pop()
                if stack:
                    stack[-1]["children"].append(n)
                stack.append(n)
            flat = []
            by_key = {(n["title"], n["page_start"]): n for n in roots}
            def _collect(node, sink):
                sink.append(node)
                for child in node.get("children", []):
                    _collect(child, sink)
            for root_node in roots:
                _collect(root_node, flat)
            by_key = {(n["title"], n["page_start"]): n for n in flat}
            model_pages = set()
            # content by page -> deepest node
            for p in layout["pages"]:
                n = deepest(flat, p["page"])
                if n is not None:
                    n["content"].append({"page": p["page"], "text": (p.get("text") or "")})
                    n["images"].extend([{"file": im["file"], "page": im["page"], "bbox": im["bbox"]} for im in p.get("images") or []])
            # items by page
            root = {"id": f"file-{fid}", "title": f["file_name"], "level": 0, "page_start": 1, "page_end": layout["page_count"], "content": [], "images": [], "items": [], "children": roots}
            for it in notes:
                pg = it.get("page")
                n = by_key.get(it.get("_node_key")) if it.get("_node_key") else None
                if n is not None and it.get("_node_key"):
                    ps, pe = n.get("page_start"), n.get("page_end") or n.get("page_start")
                    if ps is not None:
                        model_pages.update(range(int(ps), int(pe) + 1))
                if n is None and pg:
                    n = deepest(flat, int(pg))
                if n is None:
                    root["items"].append(it)
                else:
                    n["items"].append(it)
                    it["images"] = [im for im in n["images"] if im["page"] == int(pg)]
            # file description
            first_text = next(((p["page"], p.get("text") or "") for p in layout["pages"] if (p.get("text") or "").strip()), (1, f["file_name"]))
            root["items"].insert(0, {"paradigm_id": "info.file", "title": f["file_name"], "markdown": first_text[1][:2000], "page": first_text[0], "fields": {"file_name": f["file_name"]}})
            # effective rate: existing rule/slope/table source + outline titles + file desc
            total_chars = sum(len(c["chunk_text"] or "") for c in chunks) if has_chunks else sum(len(p.get("text") or "") for p in layout["pages"])
            rule_ids = {r[0] for r in conn.execute("SELECT DISTINCT ec.chunk_id FROM entity_chunk ec JOIN rule_lib r ON r.id=ec.entity_id WHERE ec.entity_type='rule' AND r.file_meta_id=?", (fid,)).fetchall()}
            slope_ids = {r[0] for r in conn.execute("SELECT DISTINCT ss.chunk_id FROM slope_source ss JOIN slope s ON s.id=ss.slope_id WHERE s.file_meta_id=?", (fid,)).fetchall()}
            table_pages = {t["page"] for t in tables}
            table_ids = {r[0] for r in conn.execute("SELECT id,page FROM doc_chunk WHERE file_meta_id=?", (fid,)).fetchall() if int(r[1] or 1) in table_pages}
            model_chunk_ids = {r[0] for r in conn.execute("SELECT id,page FROM doc_chunk WHERE file_meta_id=?", (fid,)).fetchall() if int(r[1] or 1) in model_pages}
            eff_ids = rule_ids | slope_ids | table_ids | model_chunk_ids
            eff_chars = 0
            # compute effective chars from DB chunks in sets
            for cid in eff_ids:
                row = conn.execute("SELECT chunk_text FROM doc_chunk WHERE id=?", (cid,)).fetchone()
                eff_chars += len(row[0] or "") if row else 0
            titles = sum(len(n["title"] or "") + len(n.get("summary") or "") for n in flat)
            file_desc_chars = len(first_text[1]) if first_text else 0
            eff_chars += titles + file_desc_chars
            ratio = eff_chars / max(1, total_chars)
            counts = {"model_items": len(model_notes), "rule_text": sum(1 for x in notes if x["paradigm_id"].startswith("rule.")), "slope_text": sum(1 for x in notes if x["paradigm_id"].startswith("slope.")), "other_rule_text": sum(1 for x in notes if x["paradigm_id"] == "rule.misc"), "other_info_text": sum(1 for x in notes if x["paradigm_id"] == "info.misc"), "file_description_text": 1, "content_table": len(tables), "content_image": len(images), "outline_node": len(flat), "total_text_chars": total_chars, "effective_text_chars": eff_chars, "effective_text_ratio": round(ratio, 4)}
            tree = {"file": {"id": fid, "name": f["file_name"], "library": f["library"]}, "counts": counts, "outline": root}
            (out / "tree.json").write_text(json.dumps(tree, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                from v5.recalc_rate import recalc
                recalc(fid, out / "tree.json", conn)
                tree = json.loads((out / "tree.json").read_text(encoding="utf-8"))
                counts = tree["counts"]
            except Exception:  # noqa: BLE001
                pass
            ratio = counts.get("effective_text_ratio", ratio)
            status[str(fid)] = {"status": "done", "ratio": round(ratio, 4), "counts": counts, "finished": time.time()}
            print(f"[done] {fid} {f['file_name']} ratio={ratio:.3f}", flush=True)
        except Exception as exc:  # noqa: BLE001
            status[str(fid)] = {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:300]}", "failed_at": time.time()}
            status_file.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[FAIL] {fid} {type(exc).__name__}: {str(exc)[:200]}", flush=True)
            raise
        status_file.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    conn.close()
    try:
        from v5.merge_tables import main as merge_tables_main
        from v5.postprocess import finalize
        from v5.recalc_rate import main as recalc_main

        # 每次全量结束后自动做：表格清理/续表格合并、解析率重算、汇总
        merge_tables_main()
        recalc_main()
        finalize()
    except Exception as exc:  # noqa: BLE001
        print("[postprocess failed]", str(exc)[:200], flush=True)
    print("[ALL DONE]", flush=True)


if __name__ == "__main__":
    main()
