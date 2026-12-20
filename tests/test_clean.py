"""清洗与语义切分测试。"""

from utils.clean import clean_pages, trim_overlap, trim_repeated_edges
from utils.semantic import segment, sentences


def test_clean_removes_page_numbers_and_repeated_headers():
    pages = [
        (1, "第 3 章 边坡\n—— 12 ——\n边坡排水应定期检查。"),
        (2, "第 3 章 边坡\n—— 13 ——\n截水沟应保持畅通。"),
        (3, "第 3 章 边坡\n—— 14 ——\n急流槽不得堵塞。"),
    ]
    cleaned = clean_pages(pages)
    joined = "\n".join(t for _, t in cleaned)
    assert "—— 12 ——" not in joined
    assert "第 3 章 边坡" not in joined
    assert "边坡排水应定期检查" in joined


def test_clean_drops_garbage_lines():
    pages = [(1, "正常文字。\n@@@@ #### $$$$\n连续正常的一段话。")]
    cleaned = clean_pages(pages)
    assert "@@@@" not in cleaned[0][1]
    assert "正常文字" in cleaned[0][1]


def test_trim_overlap_removes_duplicated_prefix():
    prev = "边坡排水设施包括边沟、截水沟和排水沟。"
    current = "截水沟和排水沟。急流槽用于集中排水。"
    out = trim_overlap(prev, current, min_len=6)
    assert out.startswith("急流槽")


def test_trim_repeated_edges_collapses_duplicate_lines():
    text = "表 B.3-1 排水设施类型\n表 B.3-1 排水设施类型\n边沟应保持通畅。"
    out = trim_repeated_edges(text)
    assert out.count("表 B.3-1") == 1


def test_sentences_keep_page_numbers():
    units = sentences([(1, "第一句。第二句。"), (2, "第三句。")])
    assert [p for p, _ in units] == [1, 1, 2]


def test_segment_without_embeddings_falls_back():
    long_text = "".join(f"第{i}条 边坡检查内容包括排水设施、防护设施与监测点。" for i in range(30))
    chunks = segment([(1, long_text)], embed_base_url=None, max_chars=200)
    assert len(chunks) >= 2
    assert all(len(c["text"]) <= 400 for c in chunks)
    assert chunks[0]["page_start"] == 1
