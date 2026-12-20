"""v5 版面解析：PDF → 页面文本 + Markdown 表格 + 图片文件（不落分片表）。"""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf

MIN_IMG_AREA = 2500
IMAGE_DPI = 120


def _table_md(rows) -> str:
    rows = [r for r in (rows or []) if r]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [list(r) + [""] * (width - len(r)) for r in rows]
    def cell(v):
        return str(v or "").replace("\n", "<br>").replace("|", "\\|").strip()
    lines = ["| " + " | ".join(cell(c) for c in norm[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in norm[1:]:
        lines.append("| " + " | ".join(cell(c) for c in row) + " |")
    return "\n".join(lines)


def parse_pdf(file_path: str, out_dir: str) -> dict:
    out = Path(out_dir)
    media = out / "media"
    media.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(file_path)
    pages = []
    count = len(doc)
    try:
        for idx, page in enumerate(doc, start=1):
            text = (page.get_text("text") or "").strip()
            tables = []
            try:
                if len(text) >= 60:
                    finder = page.find_tables()
                    for t in finder.tables:
                        md = _table_md(t.extract())
                        if md:
                            tables.append({"markdown": md, "bbox": [round(float(x), 1) for x in t.bbox]})
            except Exception:  # noqa: BLE001
                pass
            images = []
            try:
                infos = page.get_image_info(xrefs=True)
            except Exception:  # noqa: BLE001
                infos = []
            infos = sorted(infos, key=lambda x: -((x.get("bbox") or [0, 0, 0, 0])[2] - (x.get("bbox") or [0, 0, 0, 0])[0]) * ((x.get("bbox") or [0, 0, 0, 0])[3] - (x.get("bbox") or [0, 0, 0, 0])[1]))[:2]
            seq = 0
            for info in infos:
                bbox = info.get("bbox") or []
                if len(bbox) != 4:
                    continue
                area = max(1.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
                if area < MIN_IMG_AREA:
                    continue
                seq += 1
                try:
                    pix = page.get_pixmap(clip=pymupdf.Rect(bbox), dpi=IMAGE_DPI)
                    path = media / f"{idx}_{seq}.png"
                    pix.save(str(path))
                    images.append({"file": str(path).replace("\\", "/"), "bbox": [round(float(x), 1) for x in bbox], "page": idx})
                except Exception:  # noqa: BLE001
                    continue
            pages.append({"page": idx, "text": text, "tables": tables, "images": images})
    finally:
        doc.close()
    return {"file_path": file_path, "pages": pages, "page_count": count}
