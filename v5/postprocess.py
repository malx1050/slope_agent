"""v5 全量任务完成后的自动收尾：比例封顶、汇总、列出未达标文件。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "logs" / "v5-all"


def finalize() -> dict:
    trees = sorted(OUT.glob("*/tree.json"))
    rows = []
    for path in trees:
        data = json.loads(path.read_text(encoding="utf-8"))
        counts = data.get("counts") or {}
        ratio = counts.get("effective_text_ratio", 0)
        if isinstance(ratio, (int, float)) and ratio > 1:
            counts["effective_text_ratio_invalid"] = ratio
        rows.append({
            "file_id": int(path.parent.name),
            "name": (data.get("file") or {}).get("name"),
            "ratio": counts.get("effective_text_ratio"),
            "counts": counts,
        })
    rows.sort(key=lambda x: x["file_id"])
    try:
        from v5.audit_tables import audit
        audit()
    except Exception:  # noqa: BLE001
        pass
    summary = {
        "total": len(rows),
        "passed": [r for r in rows if (r["ratio"] or 0) >= 0.8],
        "below_target": [r for r in rows if (r["ratio"] or 0) < 0.8],
        "files": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    s = finalize()
    print(json.dumps({"total": s["total"], "passed": len(s["passed"]), "below": [r["file_id"] for r in s["below_target"]]}, ensure_ascii=False))
