"""全量 v5 处理：所有文件 → 版面解析 → IMAAS 大纲 → 树（items/images/content）→ 事务校验。"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.user_settings import UserSettings  # noqa: E402
from v5.layout import parse_pdf  # noqa: E402
from v5.matcher import match_nodes  # noqa: E402
from v5.model_pick import pick_imass  # noqa: E402
from v5.outline import build_outline  # noqa: E402

DB = ROOT / "data/sqlite/slope.db"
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
        # 1) legacy text table heuristic
        for i, line in enumerate(lines):
            if re.match(r"^表\s*\d", line):
                t = _parse_ocr_table(lines, i)
                if t:
                    out.append({"page": page, **t})
        out.extend(_fcel_tables(text, page))
        out.extend(_loc_tables(text, page))
        # 2) GFM tables directly emitted by OCR
        i = 0
        while i + 1 < len(lines):
            head, sep = lines[i], lines[i + 1]
            if "|" in head and "|" in sep and re.match(r"^\|?\s*:?-{2,}", sep):
                rows = []
                j = i + 2
                while j < len(lines) and "|" in lines[j]:
                    rows.append(lines[j])
                    j += 1
                if rows:
                    def _p(line):
                        line = line.strip()
                        return line if line.startswith("|") else "| " + line + " |"
                    title = lines[i - 1] if i > 0 and "|" not in lines[i - 1] else f"表 p{page}-{len(out) + 1}"
                    out.append({"page": page, "title": title[:120], "markdown": "\n".join([_p(head), _p(sep)] + [_p(r) for r in rows])})
                    i = j
                    continue
            i += 1
    return out



def _fcel_tables(text, page):
    if "<fcel>" not in (text or "") and "<nl>" not in (text or ""):
        return []
    norm = (text or "").replace("<nl>", "\n").replace("<fcel>", "|").replace("<ecel>", "|").replace("<lcel>", "|").replace("<ucel>", "|")
    norm = re.sub(r"<[^>]+>", "", norm)
    rows = []
    for line in norm.splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if any(cells):
            rows.append(cells)
    if len(rows) < 2:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    md = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    for r in rows[1:]:
        md.append("| " + " | ".join(r) + " |")
    return [{"page": page, "title": f"表 p{page}-{len(rows)}行", "markdown": "\n".join(md)}]


def _loc_tables(text, page):
    """Parse OCR <|LOC_x|> boxes into tables by row/column coordinates."""
    lines = []
    for raw in (text or "").splitlines():
        raw = raw.strip()
        if "<|LOC_" not in raw:
            continue
        vals = [int(x) for x in re.findall(r"LOC_(\d+)", raw)]
        if len(vals) < 8:
            continue
        label = re.sub(r"<\|LOC_\d+\|>", "", raw).strip()
        if not label:
            continue
        x0, y0, x1, y1 = vals[0], vals[1], vals[2], vals[5]
        lines.append({"text": label, "x0": x0, "x1": x1, "y0": y0, "y1": y1})
    if not lines:
        return []
    lines.sort(key=lambda z: (z["y0"], z["x0"]))
    bands = []
    for ln in lines:
        if bands and abs(ln["y0"] - bands[-1][0]["y0"]) <= 8:
            bands[-1].append(ln)
        else:
            bands.append([ln])
    out = []
    i = 0
    while i < len(bands):
        if len(bands[i]) < 2:
            i += 1
            continue
        group = [bands[i]]
        j = i + 1
        while j < len(bands) and len(bands[j]) >= 2:
            # require roughly same x columns
            xs_prev = sorted(round((c["x0"] + c["x1"]) / 2 / 20) for c in group[-1])
            xs_new = sorted(round((c["x0"] + c["x1"]) / 2 / 20) for c in bands[j])
            if len(xs_prev) == len(xs_new) and all(abs(a - b) <= 2 for a, b in zip(xs_prev, xs_new, strict=False)):
                group.append(bands[j])
                j += 1
            else:
                break
        if len(group) >= 2:
            rows = []
            all_cells = [c for row in group for c in row]
            # cluster columns by x-center
            centers = sorted({round((c["x0"] + c["x1"]) / 2) for c in all_cells})
            cols = []
            for x in centers:
                if cols and abs(x - cols[-1]) <= 25:
                    continue
                cols.append(x)
            if len(cols) >= 2:
                for row in group:
                    cells = [""] * len(cols)
                    for c in row:
                        idx = min(range(len(cols)), key=lambda k: abs((c["x0"] + c["x1"]) / 2 - cols[k]))
                        cells[idx] = (cells[idx] + " " + c["text"]).strip()
                    rows.append(cells)
                width = len(cols)
                md = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
                for row in rows[1:]:
                    md.append("| " + " | ".join(row) + " |")
                title = f"表 p{page}-{len(out) + 1}"
                top_y = group[0][0]["y0"]
                before = [c for c in lines if c["y0"] < top_y and c["text"].startswith("表")]
                if before:
                    title = max(before, key=lambda z: z["y0"])["text"][:120]
                out.append({"page": page, "title": title, "markdown": "\n".join(md)})
        i = max(j, i + 1)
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


def main(file_ids=None, progress=None):
    OUT.mkdir(parents=True, exist_ok=True)
    status_file = OUT / "status.json"
    status = json.loads(status_file.read_text(encoding="utf-8")) if status_file.exists() else {}
    llm = pick_imass(UserSettings(str(ROOT / "data/settings.json")))
    db_path = Path(os.environ.get("V5_DB_PATH", str(DB)))
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    files = conn.execute("SELECT * FROM file_meta ORDER BY id").fetchall()
    arg_ids = set(file_ids or [int(x) for x in sys.argv[1:] if x.isdigit()])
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
            if progress:
                progress(5, "v5 正在识别 PDF 页面…")
            def _page_progress(done, total, _progress=progress):
                if _progress:
                    _progress(5 + int(30 * done / max(1, total)), f"v5 正在识别页面 {done}/{total}")
            layout = parse_pdf(f["file_path"], str(out), progress=_page_progress)
            (out / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
            tables = ocr_tables({p["page"]: p["text"] for p in layout["pages"]})
            for _p in layout["pages"]:
                for _t in _p.get("tables") or []:
                    if _t.get("markdown"):
                        tables.append({"page": _p["page"], "title": f"表 p{_p['page']}", "markdown": _t["markdown"]})
            _seen_tables = set()
            _dedup = []
            for _t in tables:
                _key = (_t.get("page"), (_t.get("markdown") or "").strip())
                if _key in _seen_tables:
                    continue
                _seen_tables.add(_key)
                _dedup.append(_t)
            tables = _dedup
            if progress:
                progress(35, "v5 正在生成章节大纲…")
            outline = build_outline(layout, llm)
            if not outline:
                outline = [{"level": 1, "title": f["file_name"], "summary": "文档总览", "page_start": 1, "page_end": layout.get("page_count") or 1}]
            elif len(outline) == 1:
                outline[0]["page_end"] = layout.get("page_count") or outline[0]["page_end"]
            # 模型按大纲节点重新抽取（低覆盖章节的补充）
            if progress:
                progress(55, "v5 正在抽取条目…")
            def _match_progress(done, total, _progress=progress):
                if _progress:
                    _progress(55 + int(30 * done / max(1, total)), f"v5 正在抽取条目 {done}/{total}")
            model_results = match_nodes(layout, outline, f["library"], llm, progress=_match_progress)
            model_notes = []
            for res in model_results:
                node_info = res.get("node") or {}
                for it in res.get("items") or []:
                    model_notes.append(dict(it, _node_key=(node_info.get("title"), node_info.get("page_start"))))
            # items from existing collection, remapped to new outline
            notes = []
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
            # file description
            first_text = next(((p["page"], p.get("text") or "") for p in layout["pages"] if (p.get("text") or "").strip()), (1, f["file_name"]))
            root["items"].insert(0, {"paradigm_id": "info.file", "title": f["file_name"], "markdown": first_text[1][:2000], "page": first_text[0], "fields": {"file_name": f["file_name"]}})
            counts = {"model_items": len(model_notes), "content_table": len(tables), "content_image": len(images), "outline_node": len(flat)}
            if progress:
                progress(92, "v5 正在写入结果…")
            from v5.media_link import link_tree
            link_tree({"outline": root})
            tree = {"file": {"id": fid, "name": f["file_name"], "library": f["library"]}, "counts": counts, "outline": root}
            tree_tmp = (out / "tree.json").with_suffix(".tmp")
            tree_tmp.write_text(json.dumps(tree, ensure_ascii=False, indent=2), encoding="utf-8")
            tree_tmp.replace(out / "tree.json")
            try:
                from v5.recalc_rate import recalc
                recalc(fid, out / "tree.json", conn)
                tree = json.loads((out / "tree.json").read_text(encoding="utf-8"))
                counts = tree["counts"]
            except Exception:  # noqa: BLE001
                pass
            ratio = counts.get("effective_text_ratio", 0)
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
        from v5.contract import main as contract_main
        from v5.merge_tables import main as merge_tables_main
        from v5.postprocess import finalize
        from v5.recalc_rate import main as recalc_main

        # 每次全量结束后自动做：契约归一化、表格清理/续表格合并、解析率重算、汇总
        merge_tables_main()
        contract_main()
        recalc_main()
        finalize()
    except Exception as exc:  # noqa: BLE001
        print("[postprocess failed]", str(exc)[:200], flush=True)
    print("[ALL DONE]", flush=True)


if __name__ == "__main__":
    main()
