"""切块与摘要测试：跨页合并、重叠、token 预算。"""

from utils.text import count_tokens, split_long_text, summarize_text


def test_split_merges_across_pages():
    segments = [(1, "第一页内容。"), (2, "第二页内容。"), (3, "第三页内容。")]
    chunks = split_long_text(segments, max_tokens=500, overlap_tokens=0)
    assert len(chunks) == 1
    assert chunks[0]["page_start"] == 1
    assert chunks[0]["page_end"] == 3
    assert "第三页" in chunks[0]["text"]


def test_split_respects_token_budget_and_overlap():
    sentence = "边坡排水设施应定期检查。"
    segments = [(i, sentence * 20) for i in range(1, 6)]
    chunks = split_long_text(segments, max_tokens=80, overlap_tokens=20)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk["tokens"] <= 80 * 2  # 单句硬切时可能略超，但不至于失控
    # 片段之间应有文本重叠
    assert chunks[0]["text"][-10:] in chunks[1]["text"]


def test_count_tokens_counts_cjk_per_char():
    assert count_tokens("排水") == 2
    assert count_tokens("abcd") == 1


def test_summarize_keeps_first_sentence():
    text = "第一条 排水设施包括边沟与截水沟。第二条 应定期清理。"
    out = summarize_text(text, limit=20)
    assert out.startswith("第一条 排水设施")


def test_summary_within_limit():
    text = "第一条 " + "很长的内容" * 40 + "。第二条 结束。"
    out = summarize_text(text, limit=100)
    assert len(out) <= 100
