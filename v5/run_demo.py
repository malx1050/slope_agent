"""v5 演示：解析一个规则 PDF 和一个档案 PDF，输出大纲树 + 范式匹配结果。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import get_settings  # noqa: E402
from core.user_settings import UserSettings  # noqa: E402
from db.engine import make_engine, make_session_factory  # noqa: E402
from db.extract_auto import pick_imass  # noqa: E402
from v5.layout import parse_pdf  # noqa: E402
from v5.matcher import match_nodes  # noqa: E402
from v5.outline import build_outline  # noqa: E402


def _outline_md(name: str, outline: list[dict]) -> str:
    lines = [f"# {name}", ""]
    for node in outline:
        hashes = "##" if node["level"] == 1 else "###"
        lines.append(f"{hashes} {node['title']}")
        lines.append(f"- 页码：p{node['page_start']}–{node['page_end']}")
        if node.get("summary"):
            lines.append(f"- 摘要：{node['summary']}")
        lines.append("")
    return "\n".join(lines)


def _report_md(name: str, outline: list[dict], results: list[dict]) -> str:
    lines = [f"# 解析结果：{name}", ""]
    lines.append("## 大纲树")
    lines.append("")
    for node in outline:
        hashes = "###" if node["level"] == 1 else "####"
        lines.append(f"{hashes} {node['title']}（p{node['page_start']}–{node['page_end']}）")
        if node.get("summary"):
            lines.append(node["summary"])
        lines.append("")
    lines.append("## 范式匹配")
    total = 0
    for res in results:
        node = res["node"]
        lines.append(f"### {node['title']}（p{node['page_start']}–{node['page_end']}）")
        if res.get("error"):
            lines.append(f"- 模型调用失败：{res['error']}")
            lines.append("")
            continue
        if not res["items"]:
            lines.append("- 未匹配到范式（保留为待归类）")
            lines.append("")
            continue
        for item in res["items"]:
            total += 1
            lines.append(f"#### {item['paradigm_id']} · {item['title']}")
            lines.append("")
            lines.append(item["markdown"])
            lines.append("")
    lines.append(f"共匹配 {total} 条范式条目。")
    return "\n".join(lines)


def main(file_ids: list[int], out_root: str = "logs/v5-demo") -> None:
    settings = get_settings()
    engine, _ = make_engine(settings)
    Session = make_session_factory(engine)
    sess = Session()
    llm = pick_imass(UserSettings("data/settings.json"))
    try:
        for fid in file_ids:
            row = sess.execute(
                __import__("sqlalchemy").text("SELECT id, file_name, file_path, library FROM file_meta WHERE id=:f"),
                {"f": fid},
            ).mappings().first()
            if not row:
                print("missing", fid)
                continue
            library = row["library"]
            slug = f"{library}-{fid}"
            out_dir = Path(out_root) / slug
            out_dir.mkdir(parents=True, exist_ok=True)
            print("layout", fid, row["file_name"], flush=True)
            layout = parse_pdf(row["file_path"], str(out_dir))
            (out_dir / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
            print("outline", fid, flush=True)
            outline = build_outline(layout, llm)
            (out_dir / "outline.json").write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
            (out_dir / "outline.md").write_text(_outline_md(row["file_name"], outline), encoding="utf-8")
            print("match", fid, len(outline), "nodes", flush=True)
            results = match_nodes(layout, outline, library, llm)
            (out_dir / "result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            (out_dir / "report.md").write_text(_report_md(row["file_name"], outline, results), encoding="utf-8")
            total = sum(len(r["items"]) for r in results)
            print("done", fid, "items", total, flush=True)
    finally:
        sess.close()


if __name__ == "__main__":
    ids = [int(x) for x in sys.argv[1:]] or [3, 4]
    main(ids)
