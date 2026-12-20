"""PDF 文本抽取、页级分类与位图渲染。

解决：把上传的 PDF 按页分类（文本/扫描/图纸）并抽取文本或渲染位图，供入库或 OCR/VLM 服务使用。
边界：只做抽取、分类与渲染，不解析图片内容、不做表格结构还原（由 OCR/VLM 服务承担）。

后端：优先 PyMuPDF（fitz，坐标/渲染/页级分类齐全），缺失时降级 pdfplumber（仅文本抽取与基础分类）。
页级分类判据（对齐《方案汇报》实测结论）：
- 文本页：字符数>500 且文本块≥5；
- 扫描页：字符数≈0 且嵌入图像≥1；
- 图纸页：字符数≤5 且矢量对象>5000 且无嵌入图像（仅 fitz 可判定）。
"""

from __future__ import annotations

from pathlib import Path

PAGE_TEXT = "text"
PAGE_SCAN = "scan"
PAGE_DRAWING = "drawing"

try:  # PyMuPDF 2.x 推荐 import pymupdf，1.x 用 import fitz
    import pymupdf as _fitz
except Exception:  # noqa: BLE001
    try:
        import fitz as _fitz  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        _fitz = None

try:
    import pdfplumber as _pdfplumber
except Exception:  # noqa: BLE001
    _pdfplumber = None


def _ensure_backend():
    if _fitz is None and _pdfplumber is None:
        raise ImportError("缺少 PDF 引擎：请安装 pymupdf 或 pdfplumber")
    return _fitz if _fitz is not None else _pdfplumber


def open_pdf(path: str | Path):
    backend = _ensure_backend()
    return backend.open(str(path))


def classify_page(page) -> str:
    if _fitz is not None:
        return _classify_fitz(page)
    return _classify_pdfplumber(page)


def _classify_fitz(page) -> str:
    text = page.get_text("text")
    char_count = len(text.strip())
    blocks = page.get_text("blocks")
    n_text_blocks = sum(1 for b in blocks if b[6] == 0)
    n_images = len(page.get_images(full=True))
    try:
        n_drawings = len(page.get_drawings())
    except Exception:
        n_drawings = 0

    if char_count > 500 and n_text_blocks >= 5:
        return PAGE_TEXT
    if char_count < 50 and n_images >= 1:
        return PAGE_SCAN
    if char_count <= 5 and n_drawings > 5000 and n_images == 0:
        return PAGE_DRAWING
    return PAGE_TEXT


def _classify_pdfplumber(page) -> str:
    text = page.extract_text() or ""
    char_count = len(text.strip())
    n_images = len(page.images or [])
    if char_count < 50 and n_images >= 1:
        return PAGE_SCAN
    return PAGE_TEXT


def _band_sort_blocks(page) -> str:
    blocks = [b for b in page.get_text("blocks") if b[6] == 0]
    if not blocks:
        return page.get_text("text")
    bands: dict[int, list] = {}
    band_height = 12.0
    for b in blocks:
        band = int(b[1] // band_height)
        bands.setdefault(band, []).append(b)
    out: list[str] = []
    for band in sorted(bands):
        for b in sorted(bands[band], key=lambda x: x[0]):
            txt = b[4].strip()
            if txt:
                out.append(txt)
    return "\n".join(out)


def extract_page_text(page) -> str:
    if _fitz is not None:
        return _band_sort_blocks(page)
    return page.extract_text() or ""


def render_page(page, dpi: int = 300) -> bytes:
    if _fitz is not None:
        zoom = dpi / 72.0
        mat = _fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        return pix.tobytes("png")
    return b""


def pages(doc):
    """统一返回页面列表（fitz Document 可迭代 / pdfplumber PDF 用 .pages）。"""
    if _fitz is not None:
        return list(doc)
    return list(doc.pages)
