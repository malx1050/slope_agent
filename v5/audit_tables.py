"""v5 表格全局验收：后续每次全量都会自动运行。"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "logs" / "v5-all"


def audit() -> dict:
    stats = {
        "tables": 0,
        "continuation_titles": 0,
        "separator_in_md": 0,
        "empty_header": 0,
        "merged_continuations": 0,
        "header_mismatch_merge": 0,
        "split_merged": 0,
        "empty_table": 0,
    }
    for path in sorted(OUT.glob("*/tree.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        def walk(node):
            for it in node.get("items") or []:
                if it.get("paradigm_id") == "content.table":
                    table_list = [it]
                else:
                    table_list = list(it.get("tables") or [])
                for tbl in table_list:
                    stats["tables"] += 1
                    f = tbl.get("fields") or {}
                    md = tbl.get("markdown") or ""
                    title = tbl.get("title") or ""
                    if "（续）" in title or "(续)" in title:
                        stats["continuation_titles"] += 1
                    if ":---" in md:
                        stats["separator_in_md"] += 1
                    if not md.strip():
                        stats["empty_table"] += 1
                    lines = [line for line in md.splitlines() if line.strip().startswith("|")]
                    if lines:
                        cells = [c.strip() for c in lines[0].split("|")[1:-1]]
                        if any(not c for c in cells):
                            stats["empty_header"] += 1
                    stats["merged_continuations"] += int(f.get("merged_continuations") or 0)
                    if f.get("merged_with_header_mismatch"):
                        stats["header_mismatch_merge"] += 1
                    if f.get("split_due_to_merged_cells"):
                        stats["split_merged"] += 1
            for child in node.get("children") or []:
                walk(child)
        walk(data.get("outline") or {})
    (OUT / "table_audit.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    return stats


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False))
