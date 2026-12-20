#!/usr/bin/env python3
"""pdf_outline：全文 OCR → 大模型纠错排版 → 提纲 → 按概要分片入库。

详细约定见同目录 SKILL.md：文档主体会作为提示词的一部分发送给模型。
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SKILLS = _HERE.parent
_ROOT = _SKILLS.parent
sys.path.insert(0, str(_SKILLS))
sys.path.insert(0, str(_ROOT))

from _shared import db, progress  # noqa: E402
from _shared.ocr import ocr_image_bytes  # noqa: E402
from _shared.runner import MissingArgs, main  # noqa: E402

from utils.clean import clean_pages  # noqa: E402
from utils.pdf import open_pdf, pages, render_page  # noqa: E402
from utils.text import count_tokens  # noqa: E402

OCR_DPI = int(os.environ.get("OCR_DPI", "150"))
BATCH_CHARS = int(os.environ.get("OUTLINE_BATCH_CHARS", "2200"))
MAX_BLOCKS = int(os.environ.get("OUTLINE_MAX_BLOCKS", "60"))

NORMALISE_PROMPT = """你是中文文档整理助手。下面是这份文档的 OCR 正文（可能有错字、断行、页眉页脚）。
请严格按以下要求处理，然后**只输出整理后的正文**：

1. 修正 OCR 错字与乱码，不要编造原文没有的内容；
2. 把被硬换行拆开的句子合并成自然段；
3. 保留全部数字、单位、条款号、表格中的数值；
4. 每一页开头用「【第N页】」单独一行标记，页内不要重复页码；
5. 不要总结、不要翻译、不要加标题；

文档正文：
{body}
"""

OUTLINE_PROMPT = """你是文档结构分析助手。下面是这份文档按顺序编号的段落（每段前有页码）。
请把段落按主题归并成章节，输出 JSON 数组，不要输出其他内容：

[{"title":"章节标题","summary":"这一章在讲什么，不超过 50 字","blocks":[1,2,3]}]

要求：
- 每个段落编号必须恰好出现在一个章节里，顺序不能乱；
- 章节数量控制在 3 到 12 个之间；
- summary 要概括这一章的信息，不要照抄原句。

段落：
{body}
"""


def _llm(prompt: str, max_tokens: int = 1600, timeout: int = 240) -> str:
    base = (os.environ.get("CLEAN_BASE_URL") or os.environ.get("SUMMARIZE_BASE_URL", "")).strip()
    model = (os.environ.get("CLEAN_MODEL") or os.environ.get("SUMMARIZE_MODEL", "")).strip()
    key = (os.environ.get("CLEAN_API_KEY") or os.environ.get("SUMMARIZE_API_KEY", "")).strip()
    if not base or not model:
        return ""

    import httpx

    host = httpx.URL(base).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(timeout=timeout, trust_env=trust_env) as client:
            resp = client.post(
                f"{base.rstrip('/')}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.1,
                    "max_tokens": max_tokens,
                },
            )
            resp.raise_for_status()
            return (resp.json()["choices"][0]["message"].get("content") or "").strip()
    except Exception as exc:  # noqa: BLE001
        print(f"[llm] failed: {exc}", file=sys.stderr)
        return ""


def _parse_json_array(text: str):
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, list) else None


def _ocr_pages(file_path: str) -> tuple[list[tuple[int, str]], int]:
    """逐页 OCR；云端时并发 4 路（IO 密集），本地时串行（CPU 密集）。"""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    doc = open_pdf(file_path)
    try:
        all_pages = pages(doc)
        total = len(all_pages)
        images = [render_page(page, dpi=OCR_DPI) for page in all_pages]
        results = [""] * total
        lock = threading.Lock()
        done = 0
        provider = os.environ.get("OCR_PROVIDER", "cloud").strip().lower()

        def work(index: int) -> None:
            nonlocal done
            if progress.is_cancelled():
                return
            text = ""
            try:
                text = ocr_image_bytes(images[index])
            except Exception as exc:  # noqa: BLE001
                print(f"[ocr] page {index + 1} failed: {exc}", file=sys.stderr)
            results[index] = text
            with lock:
                done += 1
                progress.report_fraction(
                    0.05 + 0.55 * done / max(1, total),
                    f"OCR 第 {done}/{total} 页",
                    done=done,
                    total=total,
                )
                print(f"[ocr] p{index + 1} {len(text)} chars", file=sys.stderr)

        if provider == "cloud" and total > 1:
            with ThreadPoolExecutor(max_workers=min(int(os.environ.get('OCR_CONCURRENCY', '2')), total)) as pool:
                list(pool.map(work, range(total)))
        else:
            for index in range(total):
                work(index)

        out: list[tuple[int, str]] = []
        failed = 0
        for index, text in enumerate(results, start=1):
            if not text or not text.strip():
                failed += 1
                try:  # OCR 空则退回文字层，总比没有强
                    text = all_pages[index - 1].get_text("text") or ""
                except Exception:  # noqa: BLE001
                    text = ""
            out.append((index, text))
        return out, failed
    finally:
        doc.close()


def _clean(page_texts: list[tuple[int, str]]) -> list[tuple[int, str]]:
    cleaned = clean_pages(page_texts)
    return [(pno, text) for pno, text in cleaned if text.strip()]


def _batches(page_texts: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
    batches: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    size = 0
    for pno, text in page_texts:
        if current and size + len(text) > BATCH_CHARS:
            batches.append(current)
            current, size = [], 0
        current.append((pno, text))
        size += len(text)
    if current:
        batches.append(current)
    return batches


def _split_pages(text: str, fallback: list[tuple[int, str]]) -> list[tuple[int, str]]:
    parts = re.split(r"【第\s*(\d+)\s*页】", text)
    if len(parts) < 3:
        return [(p, original) for p, original in fallback]
    out: list[tuple[int, str]] = []
    for i in range(1, len(parts), 2):
        try:
            pno = int(parts[i])
        except ValueError:
            continue
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if body:
            out.append((pno, body))
    return out or [(p, original) for p, original in fallback]


def _normalise(page_texts: list[tuple[int, str]]) -> tuple[list[tuple[int, str]], int]:
    """大模型纠错 + 排版；返回（整理后页文本, 成功批次数）。"""
    out: list[tuple[int, str]] = []
    batches = _batches(page_texts)
    ok = 0
    for index, batch in enumerate(batches, start=1):
        if progress.is_cancelled():
            break
        body = "\n\n".join(f"【第{p}页】\n{t}" for p, t in batch)
        print(f"[normalise] batch {index}/{len(batches)} {len(body)} chars", file=sys.stderr)
        fixed = _llm(NORMALISE_PROMPT.replace("{body}", body), max_tokens=4096, timeout=90)
        if not fixed:
            fixed = _llm(NORMALISE_PROMPT.replace("{body}", body[:1200]), max_tokens=2048, timeout=60)
        print(f"[normalise] -> {len(fixed)} chars", file=sys.stderr)
        # 模型有时只回页码标记：输出不到原文四成，视为失败
        if fixed and len(fixed) >= 0.4 * len(body):
            out.extend(_split_pages(fixed, batch))
            ok += 1
        else:
            out.extend([(p, t) for p, t in batch])
        progress.report_fraction(
            0.60 + 0.15 * index / max(1, len(batches)), f"大模型整理 {index}/{len(batches)}"
        )
    return out, ok


_TOC_HEAD = re.compile(r"^(目\s*次|目\s*录|contents)\b", re.I)
_TOC_LINE = re.compile(r"^\s*\d+(\.\d+)*\s+\S")


def _is_toc(text: str) -> bool:
    """目录页：以「目次/目录」开头，或过半行都是「编号 + 标题」。"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    if _TOC_HEAD.match(lines[0]):
        return True
    hits = sum(1 for line in lines if _TOC_LINE.match(line))
    return hits >= max(4, int(len(lines) * 0.5))


def _blocks(page_texts: list[tuple[int, str]]) -> list[dict]:
    blocks: list[dict] = []
    for pno, text in page_texts:
        for para in re.split(r"\n\s*\n", text):
            para = para.strip()
            if len(para) < 8 or _is_toc(para):
                continue
            if blocks and blocks[-1]["page"] == pno and len(blocks[-1]["text"]) < 300:
                blocks[-1]["text"] += "\n" + para
            else:
                blocks.append({"text": para, "page": pno})
    for index, block in enumerate(blocks, start=1):
        block["idx"] = index
    return blocks[:MAX_BLOCKS]


def _outline(blocks: list[dict], title: str) -> list[dict]:
    if not blocks:
        return [{"title": title, "summary": "", "blocks": []}]
    body = "\n".join(f"[{b['idx']}] (第{b['page']}页) {b['text'][:220]}" for b in blocks)
    data = _parse_json_array(_llm(OUTLINE_PROMPT.replace("{body}", body), max_tokens=2048))
    if not data:
        # 模型不可用：按每 3 页一组，至少保证每节有独立页码与概要
        grouped: dict[int, list[dict]] = {}
        for block in blocks:
            grouped.setdefault((block["page"] - 1) // 3, []).append(block)
        return [
            {
                "title": f"第 {group[0]['page']}–{group[-1]['page']} 页",
                "summary": group[0]["text"][:60],
                "blocks": [b["idx"] for b in group],
            }
            for group in grouped.values()
        ]

    sections: list[dict] = []
    seen: set[int] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        ids = [i for i in item.get("blocks") or [] if isinstance(i, int) and i not in seen]
        if not ids:
            continue
        seen.update(ids)
        sections.append(
            {
                "title": str(item.get("title") or "未命名章节").strip()[:80],
                "summary": str(item.get("summary") or "").strip()[:120],
                "blocks": ids,
            }
        )
    missing = [b["idx"] for b in blocks if b["idx"] not in seen]
    if missing:
        sections.append({"title": "其他内容", "summary": "", "blocks": missing})
    return sections or [{"title": title, "summary": "", "blocks": [b["idx"] for b in blocks]}]


def _split_long(text: str, limit: int = 1000) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for para in text.split("\n"):
        if current and len(current) + len(para) > limit:
            parts.append(current)
            current = para
        else:
            current = f"{current}\n{para}" if current else para
    if current:
        parts.append(current)
    return parts




def _pack_blocks(ids: list[int], blocks: dict, limit: int = 1000) -> list[dict]:
    """把同一节的段落按长度打包成片，每片记录自己覆盖的页码。"""
    pieces: list[dict] = []
    current_text, current_pages, size = "", [], 0
    for idx in ids:
        block = blocks[idx]
        text = block["text"]
        if current_text and size + len(text) > limit:
            pieces.append({"text": current_text, "pages": sorted(set(current_pages))})
            current_text, current_pages, size = "", [], 0
        current_text = f"{current_text}\n{text}" if current_text else text
        current_pages.append(block["page"])
        size += len(text)
    if current_text:
        pieces.append({"text": current_text, "pages": sorted(set(current_pages))})
    return pieces


_CURRENT: dict = {}


def handle(argv):
    try:
        return _handle(argv)
    except Exception:
        if _CURRENT.get("file_id"):
            try:
                conn = db.connect()
                try:
                    _abort(conn, _CURRENT["store"], _CURRENT["file_id"])
                finally:
                    conn.close()
            except Exception:
                pass
            _CURRENT.clear()
        raise


def _handle(argv):
    if len(argv) < 2:
        raise MissingArgs(["project_id", "file_path"])
    project_id, file_path = argv[0], argv[1]
    doc_type = argv[2] if len(argv) > 2 else None
    original_name = argv[3] if len(argv) > 3 and argv[3] else os.path.basename(file_path)
    library = argv[4] if len(argv) > 4 and argv[4] in ("rule", "doc") else "doc"
    if not os.path.exists(file_path):
        raise FileNotFoundError(file_path)

    max_pages = int(os.environ.get("MAX_PAGES", "300"))
    _doc = open_pdf(file_path)
    try:
        _total = len(pages(_doc))
    finally:
        _doc.close()
    if _total > max_pages:
        raise RuntimeError(f"页数 {_total} 超过上限 {max_pages}，请拆分后再上传")

    conn = db.connect()
    try:
        file_meta_id = db.register_file(conn, original_name, file_path, project_id, doc_type, library)
        store, _use_vec = db.open_store(conn)
        _CURRENT.update(file_id=file_meta_id, store=store)
        old = conn.execute("SELECT id FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,)).fetchall()
        for (old_cid,) in old:
            store.delete(old_cid)
        conn.execute("DELETE FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,))
        conn.commit()

        page_texts, ocr_failed = _ocr_pages(file_path)
        if progress.is_cancelled():
            _abort(conn, store, file_meta_id)
            return {"cancelled": True, "chunks": 0}

        if not conn.execute("SELECT 1 FROM file_meta WHERE id = ?", (file_meta_id,)).fetchone():
            raise RuntimeError("资料在处理过程中被删除，停止写入")

        cleaned = _clean(page_texts)
        if os.environ.get("NORMALISE_ENABLED", "0") == "1":
            normalised, ok_batches = _normalise(cleaned)
        else:
            normalised, ok_batches = cleaned, 0
        if progress.is_cancelled():
            _abort(conn, store, file_meta_id)
            return {"cancelled": True, "chunks": 0}

        blocks = _blocks(normalised)
        sections = _outline(blocks, original_name)
        by_idx = {b["idx"]: b for b in blocks}

        chunks_written = 0
        outline_sections = []
        for section in sections:
            ids = [i for i in section["blocks"] if i in by_idx]
            texts = [by_idx[i]["text"] for i in ids]
            pnos = [by_idx[i]["page"] for i in ids]
            if not texts:
                continue
            summary = (section["summary"] or texts[0][:60]).strip()
            chunk_refs = []
            for piece in _pack_blocks(ids, by_idx, limit=1000):
                cid = db.insert_chunk(
                    conn,
                    file_meta_id,
                    chunks_written,
                    piece["text"],
                    project_id,
                    min(piece["pages"]),
                    section["title"][:60],
                    page_end=max(piece["pages"]),
                    tokens=count_tokens(piece["text"]),
                    summary=summary,
                )
                chunks_written += 1
                chunk_refs.append({"id": cid, "pages": piece["pages"]})
            outline_sections.append(
                {
                    "title": section["title"],
                    "summary": summary,
                    "pages": sorted(set(pnos)),
                    "chunks": chunk_refs,
                }
            )
            progress.report_fraction(
                0.80 + 0.15 * len(outline_sections) / max(1, len(sections)),
                f"正在写入第 {len(outline_sections)}/{len(sections)} 章",
            )

        if chunks_written == 0:
            _abort(conn, store, file_meta_id)
            raise RuntimeError("没有整理出任何段落：OCR 与模型都没有产出可用文本")

        outline = {
            "file": original_name,
            "pages": len(page_texts),
            "title": sections[0]["title"] if sections else original_name,
            "generated_at": datetime.now(UTC).isoformat(),
            "ocr_failed_pages": ocr_failed,
            "sections": outline_sections,
        }
        outline_dir = Path("data/outlines")
        outline_dir.mkdir(parents=True, exist_ok=True)
        outline_path = outline_dir / f"{file_meta_id}.json"
        outline_path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
        db.update_file_outline(conn, file_meta_id, str(outline_path).replace("\\", "/"))

        head = outline_sections[0]["summary"] if outline_sections else "已整理"
        db.update_file_summary(
            conn, file_meta_id, f"{head}（{len(outline_sections)} 章 · {chunks_written} 段 · {len(page_texts)} 页）"
        )

        vectors_skipped = False
        if chunks_written:
            progress.report_fraction(0.96, "正在按大纲建树")
            from _shared import outline_tree

            tree = outline_tree.build(conn, store, file_meta_id, outline_sections)
            outline_sections = tree["sections"]
            chunks_written = tree["chunks"]
            outline["sections"] = outline_sections
            outline_path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
            head = outline_sections[0]["summary"] if outline_sections else head
            db.update_file_summary(
                conn,
                file_meta_id,
                f"{head}（{len(outline_sections)} 章 · {chunks_written} 段 · {len(page_texts)} 页）",
            )

        _CURRENT.clear()
        return {
            "file_meta_id": file_meta_id,
            "chunks": chunks_written,
            "sections": len(outline_sections),
            "pages": len(page_texts),
            "ocr_pages": len(page_texts),
            "ocr_failed_pages": ocr_failed,
            "outline_path": str(outline_path).replace("\\", "/"),
            "summaries": "model" if ok_batches else "extractive",
            "vectors_skipped": vectors_skipped if chunks_written else False,
        }
    finally:
        conn.close()


def _abort(conn, store, file_meta_id: int) -> None:
    rows = conn.execute("SELECT id FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,)).fetchall()
    for (cid,) in rows:
        store.delete(cid)
    conn.execute("DELETE FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,))
    conn.execute("DELETE FROM file_meta WHERE id = ?", (file_meta_id,))
    conn.commit()




# ---------------------------------------------------------------- 分步命令

def _work_dir(argv) -> Path:
    work = Path("data/work/outline")
    if "--work" in argv:
        index = argv.index("--work")
        if index + 1 < len(argv):
            work = Path(argv[index + 1])
    work.mkdir(parents=True, exist_ok=True)
    return work


def _dump(work: Path, name: str, payload) -> None:
    (work / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _load(work: Path, name: str):
    return json.loads((work / name).read_text(encoding="utf-8"))


def step_ocr(argv):
    if not argv:
        raise MissingArgs(["file_path"])
    file_path = argv[0]
    work = _work_dir(argv)
    pages_text, failed = _ocr_pages(file_path)
    _dump(work, "pages.json", {"file": file_path, "pages": pages_text, "ocr_failed": failed})
    return {"step": "ocr", "pages": len(pages_text), "ocr_failed": failed, "work": str(work)}


def step_clean(argv):
    work = _work_dir(argv)
    data = _load(work, "pages.json")
    cleaned = _clean([(int(p), t) for p, t in data["pages"]])
    _dump(work, "cleaned.json", {"pages": cleaned})
    return {"step": "clean", "pages": len(cleaned), "work": str(work)}


def step_normalise(argv):
    work = _work_dir(argv)
    data = _load(work, "cleaned.json")
    normalised, ok = _normalise([(int(p), t) for p, t in data["pages"]])
    _dump(work, "normalised.json", {"pages": normalised, "model_batches": ok})
    return {"step": "normalise", "pages": len(normalised), "model_batches": ok, "work": str(work)}


def step_outline(argv):
    work = _work_dir(argv)
    data = _load(work, "normalised.json")
    blocks = _blocks([(int(p), t) for p, t in data["pages"]])
    sections = _outline(blocks, "文档提纲")
    _dump(work, "outline.json", {"blocks": blocks, "sections": sections})
    return {"step": "outline", "sections": len(sections), "blocks": len(blocks), "work": str(work)}


def step_chunk(argv):
    work = _work_dir(argv)
    data = _load(work, "outline.json")
    blocks = {b["idx"]: b for b in data["blocks"]}
    chunks = []
    for section in data["sections"]:
        ids = [i for i in section["blocks"] if i in blocks]
        if not ids:
            continue
        pnos = [blocks[i]["page"] for i in ids]
        body = "\n".join(blocks[i]["text"] for i in ids)
        summary = (section.get("summary") or body[:60]).strip()
        for piece in _split_long(body):
            chunks.append(
                {
                    "title": section["title"],
                    "summary": summary,
                    "text": piece,
                    "pages": sorted(set(pnos)),
                }
            )
    _dump(work, "chunks.json", {"chunks": chunks})
    return {"step": "chunk", "chunks": len(chunks), "work": str(work)}


STEPS = {
    "ocr": step_ocr,
    "clean": step_clean,
    "normalise": step_normalise,
    "outline": step_outline,
    "chunk": step_chunk,
    "ingest": handle,
}


def cli(argv):
    if argv and argv[0] in STEPS:
        return STEPS[argv[0]](argv[1:])
    return handle(argv)


if __name__ == "__main__":
    main(cli)
