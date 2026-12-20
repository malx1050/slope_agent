"""文档清洗：去页眉页脚、页码、续表、乱码行，并裁掉段落两端的重复。

解决：PDF/OCR 抽出的文本夹杂定位噪声，直接切块会把噪声写进知识库。
边界：只做文本层面的确定性清洗，语义判断交给切分与模型环节。
"""

from __future__ import annotations

import re
from collections import Counter

_PAGE_NO = re.compile(r"^[\s\-—–－_·]*(?:第\s*)?\d{1,4}(?:\s*页)?[\s\-—–－_·]*$")
_PAGE_SUFFIX = re.compile(r"[\s\-—–－_·]{2,}\d{1,4}[\s\-—–－_·]*$")
_CONT = re.compile(r"^(续上表|续表|接上页|下接|转下页)[:：]?\s*$")
_HEADING = re.compile(r"^(第[一二三四五六七八九十百]+[章节篇]|[一二三四五六七八九十]+、|\d+(\.\d+)*\s|表\s*[A-Za-z0-9.\-]+|附录\s*[A-Za-z]?)")

_CJK = re.compile(r"[\u4e00-\u9fff]")
_WORDY = re.compile(r"[A-Za-z0-9\u4e00-\u9fff，。、；：！？（）《》“”‘’\-—%/·]")


def _noise_ratio(line: str) -> float:
    if not line:
        return 1.0
    bad = sum(1 for ch in line if not _WORDY.match(ch) and not ch.isspace())
    return bad / len(line)


def _norm_key(line: str) -> str:
    return re.sub(r"\s+", "", line).lower()


def detect_repeated_lines(pages: list[tuple[int, str]], threshold: float = 0.3) -> set[str]:
    """在 ≥threshold 比例的页面重复出现的行，判为页眉/页脚。"""
    if len(pages) < 3:
        return set()
    counter: Counter[str] = Counter()
    for _, text in pages:
        seen = {
            _norm_key(ln)
            for ln in (text or "").splitlines()
            if 2 <= len(ln.strip()) <= 40  # 页眉页脚通常很短，长行是正文
        }
        counter.update(seen)
    limit = max(3, int(len(pages) * threshold))
    return {key for key, count in counter.items() if count >= limit}


def clean_pages(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """逐页清理：页码、页眉页脚、续表标记、乱码行、空白归一。"""
    repeated = detect_repeated_lines(pages)
    out: list[tuple[int, str]] = []
    for pno, text in pages:
        lines = []
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            key = _norm_key(line)
            if key in repeated:
                continue
            if _PAGE_NO.match(line) or _CONT.match(line):
                continue
            if _noise_ratio(line) > 0.35:
                continue
            if len(line) <= 2 and not _CJK.search(line):
                continue
            line = _PAGE_SUFFIX.sub("", line)
            line = re.sub(r"[ \t]{2,}", " ", line).strip()
            if line:
                lines.append(line)
        out.append((pno, "\n".join(lines)))
    return out


def trim_overlap(previous: str, current: str, min_len: int = 20) -> str:
    """裁掉 current 开头与 previous 结尾重复的部分（重叠切片的副产物）。"""
    if not previous or not current:
        return current
    prev_tail = previous[-600:]
    cur_head = current[:600]
    # 从长到短找最长公共边界
    for size in range(min(len(prev_tail), len(cur_head)), min_len - 1, -1):
        if prev_tail.endswith(cur_head[:size]):
            return current[size:].lstrip()
    return current


def trim_repeated_edges(text: str) -> str:
    """去掉段首段尾的表格表头残留与重复标点。"""
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # 连续两行完全相同，判为重复
    deduped: list[str] = []
    for line in lines:
        if deduped and _norm_key(line) == _norm_key(deduped[-1]):
            continue
        deduped.append(line)
    body = "\n".join(deduped)
    body = re.sub(r"([，。、；：])\1{2,}", r"\1", body)
    body = re.sub(r"[ \t]{2,}", " ", body)
    return body.strip()


def is_heading(line: str) -> bool:
    return bool(_HEADING.match(line.strip()))
