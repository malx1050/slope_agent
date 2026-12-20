"""把「章节大纲 + 片段正文」整理成 文件 → 章 → 节 → 条 → 片段 的树。

解决：入库后只有平铺片段，前端无法按大纲展开；这里从正文里的编号标题推导节/条，
跨标题的片段会被拆开，每片保留所属标题并挂到最末一级节点。
边界：只做结构推导与写库，不改正文；章节标题与概要沿用已有大纲。
"""

from __future__ import annotations

import re

HEAD_NUM = re.compile(r"^\s*(\d+(?:\.\d+){1,3})[ \t]+([^\n]{2,40})$")
HEAD_CN = re.compile(r"^\s*(第[一二三四五六七八九十百]+[章节])\s*([^\n，。；]{0,30})$")
APPENDIX = re.compile(r"^\s*(附\s*录\s*[A-Z])[ \t]*([^\n，。；]{0,30})$")
MAX_CHARS = 1000
CHROME = (
    "首页", "文档", "任务", "文辑", "阅读器", "登录 | 注册", "下载", "打印", "收藏",
    "免费复制与打印",
)
MIN_CHARS = 80


def _clean(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text or "").strip()


def _split_long(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text] if text.strip() else []
    parts, current = [], ""
    for para in text.split("\n"):
        if current and len(current) + len(para) > MAX_CHARS:
            parts.append(current)
            current = para
        else:
            current = f"{current}\n{para}" if current else para
    if current.strip():
        parts.append(current)
    return parts


def split_units(text: str) -> list[tuple[str, str, str, str]]:
    """按标题行切分正文；标题行会保留在该单元的正文开头，避免丢标题。"""
    units: list[dict] = []
    current = {"kind": "body", "number": "", "title": "", "lines": []}

    def flush() -> None:
        body = _clean("\n".join(current["lines"]))
        if body:
            units.append({**current, "body": body})

    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            current["lines"].append("")
            continue
        # 网页壳子（PDF 下载页自带）不进正文
        if stripped in CHROME or re.fullmatch(r"\d+/\d+", stripped) or stripped.startswith("首页 文档"):
            continue
        kind = number = title = None
        match = HEAD_NUM.match(stripped)
        if match:
            number, title = match.group(1), _clean(match.group(2)).rstrip("。；")[:28]
            kind = "section" if number.count(".") == 1 else "clause"
        else:
            match = APPENDIX.match(stripped)
            if match:
                number, title, kind = _clean(match.group(1)), _clean(match.group(2)), "section"
            else:
                match = HEAD_CN.match(stripped)
                if match:
                    number, title, kind = _clean(match.group(1)), _clean(match.group(2)), "chapter"
        if kind:
            flush()
            current = {"kind": kind, "number": number, "title": title, "lines": [stripped]}
            continue
        current["lines"].append(stripped)
    flush()
    return [(u["kind"], u["number"], u["title"], u["body"]) for u in units]


def build(conn, store, file_meta_id: int, sections: list[dict]) -> dict:
    """按大纲重建节点与片段；返回 {"nodes", "chunks", "sections"}。"""
    from _shared import embed

    rows = conn.execute(
        "SELECT id, chunk_text, page, page_end FROM doc_chunk WHERE file_meta_id = ? ORDER BY chunk_idx",
        (file_meta_id,),
    ).fetchall()
    if not rows:
        return {"nodes": 0, "chunks": 0, "sections": sections}

    by_id = {r[0]: {"text": r[1] or "", "page": r[2] or 1, "page_end": r[3] or r[2] or 1} for r in rows}
    meta = conn.execute("SELECT project_id FROM file_meta WHERE id = ?", (file_meta_id,)).fetchone()
    project_id = meta[0] if meta else None
    order = [r[0] for r in rows]

    for cid in order:
        store.delete(cid)
    conn.execute("DELETE FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,))
    conn.execute("DELETE FROM outline_node WHERE file_meta_id = ?", (file_meta_id,))
    conn.commit()

    def insert_node(level: int, parent, number: str, title: str, summary: str, sort: int) -> int:
        cur = conn.execute(
            "INSERT INTO outline_node(file_meta_id, parent_id, level, number, title, summary, sort) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (file_meta_id, parent, level, number[:32], title[:200], summary, sort),
        )
        return cur.lastrowid

    chunk_idx = 0
    texts_to_embed: list[str] = []
    node_count = 0
    last_chunk = {"id": None, "node": None, "text": ""}

    def add_chunk(text: str, source: dict, node_id: int, summary: str) -> None:
        nonlocal chunk_idx, last_chunk
        text = text.strip()
        if not text:
            return
        # 太短的片段并入上一片（同节点内），避免一条条款一行
        if last_chunk["id"] and last_chunk["node"] == node_id and len(last_chunk["text"]) < MIN_CHARS:
            merged = f"{last_chunk['text']}\n{text}"
            conn.execute(
                "UPDATE doc_chunk SET chunk_text = ?, tokens = ? WHERE id = ?",
                (merged, len(merged) // 2, last_chunk["id"]),
            )
            last_chunk["text"] = merged
            if texts_to_embed:
                texts_to_embed[-1] = merged
            return
        conn.execute(
            "INSERT INTO doc_chunk(file_meta_id, chunk_idx, chunk_text, project_id, page, page_end, "
            "tokens, summary, clause, node_id, version, updated_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, 1, datetime('now'), datetime('now'))",
            (
                file_meta_id,
                chunk_idx,
                text,
                project_id,
                source["page"],
                source["page_end"],
                len(text) // 2,
                summary,
                node_id,
            ),
        )
        last_chunk = {"id": conn.execute("SELECT last_insert_rowid()").fetchone()[0], "node": node_id, "text": text}
        texts_to_embed.append(text)
        chunk_idx += 1

    for chapter_index, section in enumerate(sections):
        summary = section.get("summary") or ""
        chapter_id = insert_node(
            1, None, f"第{chapter_index + 1}章", section.get("title") or "未命名章节", summary, chapter_index
        )
        node_count += 1

        refs = section.get("chunks") or []
        chunk_ids = [ref.get("id") if isinstance(ref, dict) else ref for ref in refs]
        # 没有章节归属时宁可不放正文，也不能把整篇复制到每一章
        chunk_ids = [cid for cid in chunk_ids if cid in by_id]

        section_id = None
        clause_id = None
        section_no = 0
        clause_no = 0

        for cid in chunk_ids:
            source = by_id[cid]
            for kind, number, title, body in split_units(source["text"]):
                if kind == "section":
                    section_no += 1
                    clause_no = 0
                    section_id = insert_node(
                        2, chapter_id, f"第{section_no}节", f"{number} {title}".strip(), summary, chunk_idx
                    )
                    node_count += 1
                    clause_id = None
                    add_chunk(body, source, section_id, summary)
                    continue
                if kind == "chapter":
                    add_chunk(body, source, chapter_id, summary)
                    continue
                if kind == "clause":
                    if section_id is None:
                        section_no += 1
                        section_id = insert_node(2, chapter_id, f"第{section_no}节", "未编号小节", summary, chunk_idx)
                        node_count += 1
                    clause_no += 1
                    clause_id = insert_node(
                        3, section_id, f"第{clause_no}条", f"{number} {title}".strip(), summary, chunk_idx
                    )
                    node_count += 1
                    add_chunk(body, source, clause_id, summary)
                    continue
                add_chunk(body, source, clause_id or section_id or chapter_id, summary)

    conn.commit()

    new_ids = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM doc_chunk WHERE file_meta_id = ? ORDER BY chunk_idx", (file_meta_id,)
        )
    ]
    if new_ids:
        vecs = embed.embed_texts(texts_to_embed)
        if len(vecs) == len(new_ids):
            for cid, vec in zip(new_ids, vecs, strict=True):
                store.upsert(cid, vec)

    refreshed = []
    for chapter_index, section in enumerate(sections):
        node = conn.execute(
            "SELECT id FROM outline_node WHERE file_meta_id = ? AND level = 1 AND sort = ?",
            (file_meta_id, chapter_index),
        ).fetchone()
        if not node:
            refreshed.append(section)
            continue
        sub = conn.execute(
            "WITH RECURSIVE tree(id) AS ("
            " SELECT ? UNION ALL SELECT n.id FROM outline_node n JOIN tree t ON n.parent_id = t.id"
            ") SELECT c.id, c.page, c.page_end FROM doc_chunk c JOIN tree t ON c.node_id = t.id "
            "ORDER BY c.chunk_idx",
            (node[0],),
        ).fetchall()
        pages, refs = [], []
        for cid, page, page_end in sub:
            refs.append({"id": cid, "pages": sorted({p for p in (page, page_end) if p})})
            pages.extend([page, page_end])
        refreshed.append(
            {
                "title": section.get("title"),
                "summary": section.get("summary"),
                "pages": sorted({p for p in pages if p}),
                "chunks": refs,
            }
        )
    return {"nodes": node_count, "chunks": len(new_ids), "sections": refreshed}
