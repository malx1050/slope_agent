"""文本清洗、归一与分块。

解决：把抽取出的原始文本规整为可切片、可检索的标准形式。
边界：只做文本层面的归一与切分，不涉及语义、检索与判定。
"""

from __future__ import annotations

import math
import re

# 全角字符到半角（标点、数字、字母），用于桩号/条款号等归一
_FULLWIDTH_MAP = {
    ord(f): ord(t)
    for f, t in zip(
        "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ（）　",
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz() ",
        strict=True,
    )
}

_SENTENCE_END = re.compile(r"(?<=[。；;！？!?\n])")


def normalize(text: str) -> str:
    """规整空白与全角字符，返回紧凑单行/多行文本。"""
    if not text:
        return ""
    text = text.translate(_FULLWIDTH_MAP)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def count_tokens(text: str) -> int:
    """近似 token 数：中日韩字符按字计，其余按 4 字符 1 token。

    没有本地分词器时不追求精确，只保证切片大小稳定。
    """
    if not text:
        return 0
    cjk = len(re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]", text))
    other = len(text) - cjk
    return cjk + math.ceil(other / 4)


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text) if s.strip()]


def split_long_text(
    segments: list[tuple[int, str]],
    max_tokens: int = 500,
    overlap_tokens: int = 80,
) -> list[dict]:
    """把按页给出的长文本切成带重叠的语义片段。

    segments: [(页码, 文本)]，按页顺序传入。
    返回: [{"text", "tokens", "page_start", "page_end"}]，跨页内容会合并成一段。
    """
    units: list[tuple[int, str]] = []
    for page, text in segments:
        for sent in _sentences(normalize(text)):
            units.append((page, sent))

    chunks: list[dict] = []
    buf: list[tuple[int, str]] = []
    buf_tokens = 0

    def flush() -> None:
        nonlocal buf, buf_tokens
        if not buf:
            return
        pages = [p for p, _ in buf]
        body = "".join(s for _, s in buf)
        # 还原 PDF 的硬换行：中文之间不留空格，英文之间留一个空格
        body = re.sub(r"\s*\n\s*", " ", body)
        body = re.sub(r"(?<=[\u4e00-\u9fff\u3000-\u303f])\s+(?=[\u4e00-\u9fff\u3000-\u303f])", "", body)
        body = body.strip()
        if body:
            chunks.append(
                {
                    "text": body,
                    "tokens": count_tokens(body),
                    "page_start": min(pages),
                    "page_end": max(pages),
                }
            )
        # 保留尾部若干句作为重叠，避免跨片段丢上下文
        keep: list[tuple[int, str]] = []
        kept = 0
        for page, sent in reversed(buf):
            t = count_tokens(sent)
            if kept + t > overlap_tokens:
                break
            keep.insert(0, (page, sent))
            kept += t
        buf = keep
        buf_tokens = kept

    for page, sent in units:
        tokens = count_tokens(sent)
        if tokens > max_tokens:  # 超长单句硬切
            if buf:
                flush()
            for i in range(0, len(sent), max_tokens):
                piece = sent[i : i + max_tokens]
                chunks.append(
                    {
                        "text": piece,
                        "tokens": count_tokens(piece),
                        "page_start": page,
                        "page_end": page,
                    }
                )
            continue
        if buf_tokens + tokens > max_tokens:
            flush()
        buf.append((page, sent))
        buf_tokens += tokens

    flush()
    return [c for c in chunks if c["text"].strip()]


def summarize_text(text: str, limit: int = 100) -> str:
    """抽取式摘要：优先整句，凑不满再用下一句，超出截断并加省略号。"""
    flat = " ".join(normalize(text or "").split())
    if not flat:
        return ""
    parts = [p.strip() for p in _SENTENCE_END.split(flat) if p.strip()]
    out = ""
    for part in parts:
        if not out:
            if len(part) >= limit:
                return part[: limit - 1] + "…"
            out = part
        elif len(out) + len(part) <= limit:
            out += part
        else:
            break
    return out[: limit - 1] + "…" if len(out) > limit else out
