import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SKILLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_SKILLS)
sys.path.insert(0, _SKILLS)
sys.path.insert(0, _ROOT)

from _shared import db, progress
from _shared.runner import MissingArgs, main

from utils.clean import clean_pages, trim_overlap, trim_repeated_edges
from utils.pdf import PAGE_TEXT, classify_page, extract_page_text, open_pdf, pages
from utils.semantic import segment as semantic_segment
from utils.summarize import summarize_batch
from utils.text import count_tokens, summarize_text

OCR_DPI = 150
CHUNK_TOKENS = int(os.environ.get("CHUNK_TOKENS", "300"))
CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP", "60"))


def _ocr_one_page(file_path, pno):
    """对单页做 OCR（子进程内执行）。"""
    from _shared.ocr import ocr_image_bytes

    from utils.pdf import open_pdf as _open
    from utils.pdf import pages as _pages
    from utils.pdf import render_page

    doc = _open(file_path)
    try:
        ps = _pages(doc)
        return ocr_image_bytes(render_page(ps[pno - 1], dpi=OCR_DPI))
    finally:
        doc.close()


def _ocr_worker(args):
    file_path, page_nos = args
    out = []
    for pno in page_nos:
        try:
            txt = _ocr_one_page(file_path, pno)
        except Exception as exc:  # noqa: BLE001
            txt = ""
            print(f"[ocr] page {pno} failed: {exc}", file=sys.stderr)
        out.append((pno, txt))
        print(f"[ocr] page {pno} done", file=sys.stderr)
    return out


def _parallel_ocr(file_path, page_nos, total_pages=None):
    """多进程 OCR，返回 {page: text}；默认串行（OCR 本身吃满 CPU，并行收益有限）。"""
    result = {}
    if not page_nos:
        return result
    total = total_pages or len(page_nos)
    workers = min(int(os.environ.get("OCR_WORKERS", "1")), os.cpu_count() or 1, len(page_nos))
    if workers <= 1:
        for i, pno in enumerate(page_nos, start=1):
            if progress.is_cancelled():
                print("[ocr] cancelled, stop before next page", file=sys.stderr)
                break
            result[pno] = _ocr_one_page(file_path, pno)
            progress.report_fraction(0.25 + 0.55 * i / total, f"正在识别扫描页 {i}/{total}")
            print(f"[ocr] page {pno} done", file=sys.stderr)
        return result
    try:
        from concurrent.futures import ProcessPoolExecutor

        batches = [page_nos[i::workers] for i in range(workers)]
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for part in ex.map(_ocr_worker, [(file_path, b) for b in batches]):
                if progress.is_cancelled():
                    break
                result.update(part)
    except Exception:  # noqa: BLE001 - 并行不可用则串行
        for pno in page_nos:
            if progress.is_cancelled():
                break
            result[pno] = _ocr_one_page(file_path, pno)
    return result


def handle(argv):
    if len(argv) < 2:
        raise MissingArgs(["project_id", "file_path"])
    project_id = argv[0]
    file_path = argv[1]
    doc_type = argv[2] if len(argv) > 2 else None
    # 第 4 个参数是用户上传时的原始文件名；磁盘上是 uuid 命名
    original_name = argv[3] if len(argv) > 3 and argv[3] else os.path.basename(file_path)
    library = argv[4] if len(argv) > 4 and argv[4] in ("rule", "doc") else "doc"

    if not os.path.exists(file_path):
        raise FileNotFoundError(file_path)

    conn = db.connect()
    try:
        file_meta_id = db.register_file(
            conn, original_name, file_path, project_id, doc_type, library
        )
        vs, _use_vec = db.open_store(conn)

        # 幂等：清理该文件旧切片与向量后重新入库
        old = conn.execute("SELECT id FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,)).fetchall()
        for (old_cid,) in old:
            vs.delete(old_cid)
        conn.execute("DELETE FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,))
        conn.commit()

        def _abort():
            """取消时清掉本次已写入的切片与登记，避免残留。"""
            old_ids = conn.execute(
                "SELECT id FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,)
            ).fetchall()
            for cid, in old_ids:
                vs.delete(cid)
            conn.execute("DELETE FROM doc_chunk WHERE file_meta_id = ?", (file_meta_id,))
            conn.execute("DELETE FROM file_meta WHERE id = ?", (file_meta_id,))
            conn.commit()

        def _gone() -> bool:
            if progress.is_cancelled():
                return True
            row = conn.execute(
                "SELECT 1 FROM file_meta WHERE id = ?", (file_meta_id,)
            ).fetchone()
            return row is None

        # 1) 页级分类，文本页直接抽取，其余页收集待 OCR
        doc = open_pdf(file_path)
        ps = pages(doc)
        total_pages = len(ps)
        page_info = []  # (pageno, kind, text_or_None)
        scan_pnos = []
        for i, page in enumerate(ps):
            pno = i + 1
            kind = classify_page(page)
            if kind == PAGE_TEXT:
                page_info.append((pno, kind, extract_page_text(page)))
            else:
                page_info.append((pno, kind, None))
                scan_pnos.append(pno)
            progress.report_fraction(0.25 * pno / total_pages, f"正在读取第 {pno}/{total_pages} 页")
            if _gone():
                _abort()
                return {"cancelled": True, "chunks": 0}
        doc.close()

        # 2) 并行 OCR（OCR 逐页回报，占比最重）
        ocr_text: dict[int, str] = {}
        if scan_pnos:
            ocr_text = _parallel_ocr(file_path, scan_pnos, total_pages)

        # 3) 清洗 → 语义切分 → 去重与两端裁剪
        failed_pages = []
        raw_pages: list[tuple[int, str]] = []
        for idx, (pno, kind, text) in enumerate(page_info, start=1):
            if _gone():
                _abort()
                return {"cancelled": True, "chunks": 0}
            if text is None:
                text = ocr_text.get(pno, "")
            if text and text.strip():
                raw_pages.append((pno, text))
            else:
                failed_pages.append({"page": pno, "type": kind})
            progress.report_fraction(
                0.78 + 0.06 * idx / total_pages, f"正在清洗第 {idx}/{total_pages} 页"
            )

        cleaned = clean_pages(raw_pages)
        progress.report_fraction(0.86, "正在按语义切分")

        pieces = semantic_segment(
            cleaned,
            embed_base_url=os.environ.get("EMBED_BASE_URL"),
            embed_model=os.environ.get("EMBED_MODEL", "bge-m3"),
            min_chars=int(os.environ.get("SEMANTIC_MIN_CHARS", "200")),
            max_chars=int(os.environ.get("SEMANTIC_MAX_CHARS", "800")),
        )

        # 裁掉与上一段重复的开头，以及段内重复行
        prepared: list[dict] = []
        prev_text = ""
        for piece in pieces:
            body = trim_repeated_edges(trim_overlap(prev_text, piece["text"]))
            if len(body) < 30:
                continue
            prepared.append(
                {
                    "text": body,
                    "tokens": count_tokens(body),
                    "page_start": piece["page_start"],
                    "page_end": piece["page_end"],
                }
            )
            prev_text = piece["text"]

        texts: list[str] = []
        metas: list[tuple[int, int]] = []
        chunk_idx = 0
        for index, piece in enumerate(prepared):
            if _gone():
                _abort()
                return {"cancelled": True, "chunks": 0}
            body = piece["text"]
            cid = db.insert_chunk(
                conn,
                file_meta_id,
                chunk_idx,
                body,
                project_id,
                piece["page_start"],
                None,
                page_end=piece["page_end"],
                tokens=piece["tokens"],
                summary=summarize_text(body, limit=100),
            )
            texts.append(body)
            metas.append((cid, piece["page_start"]))
            chunk_idx += 1
            progress.report_fraction(
                0.90 + 0.04 * (index + 1) / max(1, len(prepared)),
                f"正在写入第 {index + 1}/{len(prepared)} 段",
            )

        # 模型梗概：入库之后再补，失败就保留抽取式，不阻塞入库
        summaries: list[str | None] | None = None
        enabled = os.environ.get("SUMMARIZE_ENABLED", "1") not in ("0", "false", "")
        model_name = os.environ.get("SUMMARIZE_MODEL", "")
        max_model_chunks = int(os.environ.get("SUMMARIZE_MAX_CHUNKS", "200"))
        if enabled and model_name and prepared and len(prepared) <= max_model_chunks:
            progress.report_fraction(0.94, f"正在生成梗概（{len(prepared)} 段）")
            summaries = summarize_batch(
                [p["text"] for p in prepared],
                os.environ.get("SUMMARIZE_BASE_URL", ""),
                model_name,
                os.environ.get("SUMMARIZE_API_KEY", ""),
            )
            if summaries:
                for (cid, _p), summary in zip(metas, summaries, strict=False):
                    if summary:
                        db.update_chunk_summary(conn, cid, summary)

        if prepared:
            if summaries and summaries[0]:
                head = summaries[0]
            else:
                head = summarize_text(prepared[0]["text"], limit=110)
            cover = (
                f"第 {prepared[0]['page_start']}–{prepared[-1]['page_end']} 页"
                if prepared[0]["page_start"] != prepared[-1]["page_end"]
                else f"第 {prepared[0]['page_start']} 页"
            )
            db.update_file_summary(
                conn, file_meta_id, f"{head}（共 {len(prepared)} 段，覆盖{cover}）"
            )

        # 4) 编码入库（best-effort）
        vectors_skipped = True
        if texts:
            progress.report_fraction(0.97, "正在建立检索索引")
            from _shared import embed

            vecs = embed.embed_texts(texts)
            if len(vecs) == len(texts):
                for (cid, _p), vec in zip(metas, vecs, strict=True):
                    vs.upsert(cid, vec)
                vectors_skipped = False

        return {
            "file_meta_id": file_meta_id,
            "chunks": chunk_idx,
            "tokens": sum(p["tokens"] for p in prepared) if prepared else 0,
            "summaries": "model" if summaries else "extractive",
            "ocr_pages": len(scan_pnos),
            "failed_pages": failed_pages,
            "vectors_skipped": vectors_skipped,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    main(handle)
