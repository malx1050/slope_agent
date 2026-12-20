"""表格后处理：清理空列/空行；合并“续表”；合并单元格无法安全处理时保持拆分。"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "logs" / "v5-all"
SEP_RE = re.compile(r"^:?-{2,}:?$")
CONT_RE = re.compile(r"[（(]\s*续\s*[）)]|续表|^\s*续")
NUM_RE = re.compile(r"表\s*(\d+(?:[.-]\d+)*)")


def _is_sep_row(row):
    return bool(row) and all((not c) or SEP_RE.match(c) for c in row)


def parse_md(md: str) -> tuple[list[list[str]], bool]:
    rows = []
    for line in (md or "").splitlines():
        line = line.strip()
        if not line.startswith("|") or not line.endswith("|") or len(line) <= 2:
            continue
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if _is_sep_row(cells) or not any(cells):
            continue
        rows.append(cells)
    if not rows:
        return [], False
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    keep = [i for i in range(width) if any(r[i] for r in rows)]
    rows = [[r[i] for i in keep] for r in rows]
    # 空表头列通常是 OCR 把合并单元格拆开了：并入左侧列，而不是保留一个无头列
    header = rows[0]
    merge_into = []
    for i in range(len(header)):
        if i > 0 and not header[i].strip():
            merge_into.append(i)
    if merge_into:
        keep_cols = [i for i in range(len(header)) if i not in merge_into]
        new_rows = []
        for r in rows:
            nr = list(r)
            for i in merge_into:
                nr[i - 1] = (nr[i - 1] + " " + nr[i]).strip()
            new_rows.append([nr[i] for i in keep_cols])
        rows = new_rows
    # OCR 有时把“特征”拆成两个单字列：相邻两个单字表头且其中一列数据全空时合成一列
    i = 1
    while i < len(rows[0]) - 1:
        h0, h1 = rows[0][i].strip(), rows[0][i + 1].strip()
        data = rows[1:]
        one_empty = all((not r[i]) or (not r[i + 1]) for r in data) if data else True
        if len(h0) == 1 and len(h1) == 1 and one_empty:
            rows[0][i] = h0 + h1
            for r in data:
                r[i] = r[i] or r[i + 1]
                del r[i + 1]
            del rows[0][i + 1]
        else:
            i += 1
    if rows and not rows[0][0].strip():
        rows[0][0] = "序号"
    merged = any(any(not c for c in r) for r in rows) or any(not c for c in rows[0])
    return rows, merged


def to_md(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in rows[0]) + " |"]
    for r in rows[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _walk(nodes):
    for n in nodes:
        yield n
        yield from _walk(n.get("children") or [])




def clean_item_markdown(md: str) -> str:
    """表格条目之外的条目：去掉其中的表格残留，避免规则正文里出现一坨竖线表。"""
    out = []
    for line in (md or "").splitlines():
        s = line.strip()
        if len(s) >= 2 and s.startswith("|") and s.endswith("|"):
            continue
        if ":---" in s and s.count("|") >= 2:
            prefix = s.split("|", 1)[0].strip()
            if prefix:
                out.append(prefix)
            continue
        out.append(line)
    return "\n".join(out).strip()


def process_tree(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    root = data.get("outline") or {}
    nodes = list(_walk(root.get("children") or []))
    refs = []
    for n in nodes:
        for it in n.get("items") or []:
            if it.get("paradigm_id") == "content.table":
                refs.append((n, it))
            else:
                it["markdown"] = clean_item_markdown(it.get("markdown") or "")
    by_number = {}
    for _n, _it in refs:
        if not CONT_RE.search(_it.get("title") or ""):
            m = NUM_RE.search(_it.get("title") or "")
            if m:
                by_number.setdefault(m.group(1), _it)
    previous = None
    removed = 0
    for n, it in refs:
        rows, merged = parse_md(it.get("markdown") or "")
        title = it.get("title") or ""
        it["_table_merged_cells"] = merged
        if rows:
            it["markdown"] = to_md(rows)
            it["fields"] = dict(it.get("fields") or {})
            it["fields"]["merged_cells"] = merged
        if CONT_RE.search(title):
            m = NUM_RE.search(title)
            target = by_number.get(m.group(1)) if m else None
            target = target or previous
            if target is not None and rows:
                prev_rows, _ = parse_md(target.get("markdown") or "")
                if prev_rows:
                    if prev_rows[0] == rows[0]:
                        target["markdown"] = to_md(prev_rows + rows[1:])
                    else:
                        width = max(len(prev_rows[0]), len(rows[0]))
                        def pad(r, w):
                            return list(r) + [""] * (w - len(r))
                        header = rows[0] if len(rows[0]) >= len(prev_rows[0]) else prev_rows[0]
                        combined = [header] + [pad(r, width) for r in prev_rows[1:]] + [pad(r, width) for r in rows[1:]]
                        target["markdown"] = to_md(combined)
                        target.setdefault("fields", {})["merged_with_header_mismatch"] = True
                    target.setdefault("fields", {})
                    target["fields"]["merged_continuations"] = target["fields"].get("merged_continuations", 0) + 1
                    n["items"].remove(it)
                    removed += 1
                    continue
            it.setdefault("fields", {})["split_due_to_merged_cells"] = True
        previous = it
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {"file_id": path.parent.name, "removed": removed}


def main() -> None:
    for path in sorted(OUT.glob("*/tree.json")):
        print(process_tree(path), flush=True)


if __name__ == "__main__":
    main()
