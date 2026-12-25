"""资料工作台接口：文件清单、详情、库计数（Flask 蓝图）。"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

bp = Blueprint("workspace", __name__)


def _v5_file_summaries(sess, library: str | None = None) -> list[dict]:
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    out = []
    for row in sess.execute(text("SELECT * FROM file_meta ORDER BY id")).mappings().all():
        if library and row.get("library") != library:
            continue
        fid = int(row["id"])
        p = root / str(fid) / "tree.json"
        tree = None
        if p.exists():
            try:
                tree = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                tree = None
        if tree:
            f = tree.get("file") or {}
            c = tree.get("counts") or {}
            tree_exists = True
            parse_error = ""
            progress = 100
            progress_message = ""
            parse_status = "done"
            items = []
            def walk(n, items=items):
                items.extend(n.get("items") or [])
                for ch in n.get("children") or []:
                    walk(ch)
            walk(tree.get("outline") or {})
            published = [x for x in items if x.get("status") == "published"]
            rules_n = sum(1 for x in published if str(x.get("paradigm_id") or "").startswith("rule.") and x.get("paradigm_id") != "rule.misc")
            slopes_n = sum(1 for x in published if str(x.get("paradigm_id") or "").startswith("slope."))
        else:
            f = dict(row)
            c = {}
            tree_exists = False
            parse_error = ""
            progress = 0
            progress_message = ""
            tr = root / str(fid) / "upload_trace.json"
            if tr.exists():
                try:
                    ev = json.loads(tr.read_text(encoding="utf-8"))
                    failed = [x for x in ev if x.get("stage") == "v5_failed"]
                    parse_error = (failed[-1].get("error") or "") if failed else ""
                except Exception:
                    pass
            pf = root / str(fid) / "progress.json"
            if pf.exists():
                try:
                    pg = json.loads(pf.read_text(encoding="utf-8"))
                    progress = int(pg.get("progress") or 0)
                    progress_message = pg.get("message") or ""
                except Exception:
                    pass
            parse_status = "pending"
            sf = root / "status.json"
            if sf.exists():
                try:
                    st = json.loads(sf.read_text(encoding="utf-8")).get(str(fid)) or {}
                    parse_status = st.get("status") or parse_status
                    if parse_status == "failed" and not parse_error:
                        parse_error = st.get("error") or "解析失败，请重新上传"
                except Exception:
                    pass
            rules_n = 0
            slopes_n = 0
        out.append({
            "id": fid, "file_name": row.get("file_name") or f.get("name") or "",
            "name": f.get("name") or row.get("file_name") or "", "library": row.get("library") or f.get("library") or "doc",
            "role": row.get("doc_role") or row.get("doc_type") or f.get("doc_role") or "",
            "status": row.get("status") or f.get("status") or "active",
            "pages": c.get("total_chunk_count") or row.get("pages") or f.get("pages") or 0,
            "chunks": c.get("total_chunk_count") or 0,
            "drafts": 0, "approved": len(published) if tree else 0,
            "rules": rules_n, "slopes": slopes_n,
            "tree_exists": tree_exists, "parse_error": parse_error, "parse_status": parse_status,
            "progress": progress, "progress_message": progress_message,
            "counts": c,
        })
    return out


@bp.get("/v5/workspace/files")
def list_files():
    library = request.args.get("library")
    sess = current_app.session_factory()
    try:
        return jsonify({"files": _v5_file_summaries(sess, library)})
    finally:
        sess.close()


