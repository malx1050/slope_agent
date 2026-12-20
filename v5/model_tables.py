"""对 OCR 未能结构化出表格的文件，用 IMAAS 按页补抽表格。"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

import httpx

from core.user_settings import UserSettings
from db.extract_auto import pick_imass

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data/sqlite/slope_before_outline.db"
OUT = ROOT / "logs" / "v5-all"
llm = pick_imass(UserSettings(str(ROOT / "data/settings.json")))
BASE = llm.get("base_url") or "http://ai.si.roadsdata.cn/imaas/v1"
KEY = llm.get("api_key") or ""
MODEL = llm.get("model") or "DeepSeek-V4-Flash-0731-w8a8"


def _walk(nodes):
    for n in nodes:
        yield n
        yield from _walk(n.get("children") or [])


def deepest(nodes, page):
    best = None
    bl = -1
    for n in nodes:
        ps = n.get("page_start")
        pe = n.get("page_end") or ps
        if ps is not None and ps <= page <= pe and (n.get("level") or 0) > bl:
            best = n
            bl = n.get("level") or 0
    return best


def parse_json(content):
    text = re.sub(r"^```(?:json)?|```$", "", (content or "").strip(), flags=re.MULTILINE).strip()
    start, end = text.find("["), text.rfind("]")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    try:
        rows = json.loads(text)
        return rows if isinstance(rows, list) else []
    except Exception:  # noqa: BLE001
        return []


def table_pages_for(chunks):
    pages = defaultdict(list)
    for page, text in chunks:
        for line in (text or "").splitlines():
            s = line.strip()
            if s.startswith("表") and any(ch.isdigit() for ch in s):
                pages[int(page or 1)].append(s)
    return pages


def extract_file(fid, conn):
    path = OUT / str(fid) / "tree.json"
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    if (data.get("counts", {}).get("content_table") or 0) > 0:
        return
    chunks = [(r[0], r[1]) for r in conn.execute(
        "SELECT page, chunk_text FROM doc_chunk WHERE file_meta_id=? ORDER BY chunk_idx", (fid,)
    ).fetchall()]
    pages = table_pages_for(chunks)
    if not pages:
        return
    nodes = list(_walk(data.get("outline", {}).get("children") or []))
    by_page = defaultdict(str)
    for page, text in chunks:
        by_page[int(page or 1)] += (text or "") + "\n"
    added = 0
    for page in sorted(pages):
        body = by_page.get(page, "")[:5000]
        if not body.strip():
            continue
        prompt = (
            "下面是一页规范/报告的 OCR 文本。请提取其中表格，输出 JSON 数组，每项 "
            "{\"title\":\"表号+表名\",\"markdown\":\"GFM 管道表格\"}。没有表格输出 []。只输出 JSON。\n\n" + body
        )
        try:
            r = httpx.post(
                BASE + "/chat/completions",
                headers={"Authorization": "Bearer " + KEY},
                json={
                    "model": MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.1,
                    "max_tokens": 8000,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                timeout=180,
            )
            content = r.json()["choices"][0]["message"].get("content") or ""
        except Exception as exc:  # noqa: BLE001
            print("page fail", fid, page, str(exc)[:80], flush=True)
            continue
        for row in parse_json(content):
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or "").strip()
            md = str(row.get("markdown") or "").strip()
            if not title or not md:
                continue
            n = deepest(nodes, page)
            item = {"paradigm_id": "content.table", "title": title, "markdown": md, "page": page, "fields": {"title": title}}
            if n is None:
                data["outline"].setdefault("items", []).append(item)
            else:
                n.setdefault("items", []).append(item)
            added += 1
    if added:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("file", fid, "added tables", added, flush=True)


def main():
    conn = sqlite3.connect(DB)
    for p in sorted(OUT.glob("*/tree.json")):
        if p.parent.name.isdigit():
            extract_file(int(p.parent.name), conn)
    conn.close()


if __name__ == "__main__":
    main()
