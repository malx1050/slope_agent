"""pdf_outline 的切页与分片逻辑。"""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills"))

spec = importlib.util.spec_from_file_location("pdf_outline_run", ROOT / "skills/pdf_outline/run.py")
outline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(outline)


def test_split_pages_falls_back_to_original_when_no_markers():
    batch = [(1, "第一页正文"), (2, "第二页正文")]
    assert outline._split_pages("模型只回了一段没有页码的正文", batch) == batch


def test_split_pages_uses_markers_when_present():
    result = outline._split_pages("【第3页】\n丙段\n【第4页】\n丁段", [(1, "甲")])
    assert result == [(3, "丙段"), (4, "丁段")]


def test_pack_blocks_keeps_pages_per_piece():
    blocks = {
        1: {"text": "甲" * 600, "page": 1},
        2: {"text": "乙" * 600, "page": 2},
    }
    pieces = outline._pack_blocks([1, 2], blocks, limit=1000)
    assert [p["pages"] for p in pieces] == [[1], [2]]
    assert pieces[0]["text"].startswith("甲")


def test_pack_blocks_merges_small_blocks():
    blocks = {
        1: {"text": "甲" * 100, "page": 3},
        2: {"text": "乙" * 100, "page": 4},
    }
    pieces = outline._pack_blocks([1, 2], blocks, limit=1000)
    assert len(pieces) == 1
    assert pieces[0]["pages"] == [3, 4]


def test_toc_blocks_are_skipped():
    toc = "目次\n1 总则\n2 术语\n3 公路技术状况评定指标\n4 公路技术状况评定等级"
    assert outline._is_toc(toc) is True
    body = "1.0.1 为客观评定公路技术状况，制定本标准。\n1.0.2 本标准适用于各等级公路。"
    assert outline._is_toc(body) is False


def test_blocks_drop_toc_page():
    pages = [(1, "目次\n1 总则\n2 术语\n3 评定指标\n4 评定等级"), (2, "1.0.1 为客观评定公路技术状况，制定本标准。")]
    blocks = outline._blocks(pages)
    assert len(blocks) == 1
    assert blocks[0]["page"] == 2
