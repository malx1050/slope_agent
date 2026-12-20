"""大图分块 OCR：切块识别 → 去重合并 → pages.json。

用法：
    python skills/drawing_ocr/run.py ocr <file.pdf> [grid] [dpi]
    python skills/drawing_ocr/run.py cli <file.pdf>
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_SKILLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_SKILLS)
sys.path.insert(0, _SKILLS)
sys.path.insert(0, _ROOT)

from _shared import env as _env  # noqa: E402
from _shared import ocr as ocr_mod  # noqa: E402
from _shared import progress  # noqa: E402
from _shared.runner import MissingArgs, main  # noqa: E402
from PIL import Image  # noqa: E402

from utils.pdf import open_pdf, pages, render_page  # noqa: E402

_env.load_env()

WORK = Path("data/work/drawing")


def _tile_bytes(png: bytes, grid: int) -> list[bytes]:
    image = Image.open(io.BytesIO(png)).convert("RGB")
    width, height = image.size
    overlap = 0.08
    step_x, step_y = width / grid, height / grid
    out: list[bytes] = []
    for row in range(grid):
        for col in range(grid):
            left = max(0, int(col * step_x - step_x * overlap))
            top = max(0, int(row * step_y - step_y * overlap))
            right = min(width, int((col + 1) * step_x + step_x * overlap))
            bottom = min(height, int((row + 1) * step_y + step_y * overlap))
            buffer = io.BytesIO()
            image.crop((left, top, right, bottom)).save(buffer, format="PNG")
            out.append(buffer.getvalue())
    return out


def _normalise(line: str) -> str:
    return re.sub(r"\s+", "", line)


def _merge(texts: list[str]) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for text in texts:
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            key = _normalise(line)
            if len(key) < 3 or key in seen:
                continue
            seen.add(key)
            lines.append(line)
    return "\n".join(lines)


def ocr_page(png: bytes, grid: int) -> str:
    if grid <= 1:
        return ocr_mod.ocr_image_bytes(png)
    texts = [ocr_mod.ocr_image_bytes(tile) for tile in _tile_bytes(png, grid)]
    return _merge(texts)


def run(file_path: str, grid: int = 2, dpi: int = 150) -> dict:
    if not os.path.exists(file_path):
        raise FileNotFoundError(file_path)
    doc = open_pdf(file_path)
    try:
        page_list = pages(doc)
        total = len(page_list)
        rows: list[list] = []
        failed = 0
        for index, page in enumerate(page_list, start=1):
            png = render_page(page, dpi=dpi)
            try:
                text = ocr_page(png, grid)
            except Exception:  # noqa: BLE001
                text = ""
            if not text.strip():
                failed += 1
            rows.append([index, text])
            progress.report_fraction(
                0.05 + 0.9 * index / max(1, total),
                f"分块 OCR 第 {index}/{total} 页",
                done=index,
                total=total,
            )
    finally:
        doc.close()

    WORK.mkdir(parents=True, exist_ok=True)
    target = WORK / "pages.json"
    target.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "pages": total,
        "failed_pages": failed,
        "grid": grid,
        "dpi": dpi,
        "path": str(target),
        "next": "python skills/pdf_outline/run.py clean --work data/work/drawing",
    }


def cli(argv) -> dict:
    if not argv:
        raise MissingArgs(["file_path"])
    grid = int(argv[1]) if len(argv) > 1 else 2
    dpi = int(argv[2]) if len(argv) > 2 else 150
    return run(argv[0], grid, dpi)


STEPS = {
    "ocr": cli,
    "cli": cli,
}

if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "cli"
    handler = STEPS.get(step)
    if handler is None:
        print(json.dumps({"status": "failed", "data": {"message": f"未知步骤：{step}"}}, ensure_ascii=False))
        raise SystemExit(1)
    main(handler, sys.argv[2:])
