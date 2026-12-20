"""标注阶段：从已解析片段中抽取边坡实体与多维标签（P2）。

解决：把“文件 → 桩号 + 灾害类型”的最细边坡粒度、病害/措施标签、章节语义落到
slope / slope_source / chunk_tag / outline_node，案例库各视图全部由此派生。

边界：
- 只做确定性规则抽取（正则 + 关键词表），不调用大模型；重复执行结果一致。
- 不重跑解析：直接消费已有的 doc_chunk / outline_node；新文件解析完后由钩子调用。
- 幂等：按文件重算，先清 auto 标签与该文件的边坡再写。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session as OrmSession

# ---------------- 词表 ----------------

# 顺序即优先级：越具体的灾害越靠前
HAZARD_WORDS: list[tuple[str, re.Pattern]] = [
    ("泥石流", re.compile(r"泥石流|水石流|泥石流沟")),
    ("滑坡", re.compile(r"滑坡|滑体|滑面|滑带")),
    ("崩塌", re.compile(r"崩塌|危岩|落石|崩塌体")),
    ("水毁", re.compile(r"水毁|冲毁|冲垮|冲断|水毁修复")),
    ("岩溶塌陷", re.compile(r"岩溶塌陷|岩溶|喀斯特")),
    ("采空塌陷", re.compile(r"采空")),
    ("地面沉降", re.compile(r"地面沉降|地面下沉")),
    ("地裂缝", re.compile(r"地裂缝")),
    ("边坡变形", re.compile(r"边坡变形|溜坍|坍塌|掉块|鼓胀|拉裂")),
]

SIDE_WORDS = re.compile(r"(左侧|右侧|左幅|右幅|内侧|外侧)")

STATION = r"[Kk]\s*\d+\s*[+＋]\s*\d+(?:\.\d+)?"
RANGE_RE = re.compile(f"({STATION})\\s*(?:[~～\\-—－至]|到)\\s*({STATION})")
SINGLE_RE = re.compile(STATION)
LABEL_RE = re.compile(r"(H[1-9]\d?|[ⅠⅡⅢⅣⅤⅥ]\s*号滑体)")

ISSUE_WORDS: list[tuple[str, re.Pattern]] = [
    ("裂缝", re.compile(r"裂缝|拉裂|开裂|张裂")),
    ("渗水", re.compile(r"渗水|出水|泉水|地下水位")),
    ("掉块落石", re.compile(r"掉块|落石|崩落|滚石")),
    ("坡面变形", re.compile(r"变形|鼓胀|隆起|位移|下沉")),
    ("冲刷淘蚀", re.compile(r"冲刷|淘蚀|冲蚀|冲沟")),
    ("防护缺失", re.compile(r"防护缺失|防护损坏|老化|失效|破损")),
    ("排水不畅", re.compile(r"排水不畅|排水沟|截水沟|排水设施")),
    ("溜坍", re.compile(r"溜坍|坍滑|滑塌")),
    ("崩塌堆积", re.compile(r"堆积体|崩塌堆积|滑坡堆积")),
    ("卸荷裂隙", re.compile(r"卸荷")),
    ("风化剥落", re.compile(r"风化剥落|强风化|全风化")),
    ("地下水", re.compile(r"地下水")),
]

MEASURE_WORDS: list[tuple[str, re.Pattern]] = [
    ("锚固", re.compile(r"锚杆|锚索|锚固|预应力锚")),
    ("抗滑桩", re.compile(r"抗滑桩|桩板墙|抗滑挡墙")),
    ("挡土墙", re.compile(r"挡墙|挡土墙|护肩墙|路肩墙")),
    ("护坡", re.compile(r"护坡|浆砌片石|喷锚|护面墙|框架梁")),
    ("截排水", re.compile(r"截排水|排水沟|截水沟|边沟|盲沟")),
    ("清方减载", re.compile(r"清方|减载|清运|刷坡")),
    ("坡面绿化", re.compile(r"绿化|植草|生态修复")),
    ("挂网喷播", re.compile(r"挂网|喷播|喷浆|主动网")),
    ("排导槽", re.compile(r"排导槽|拦挡坝|导流坝|挑坝|谷坊")),
    ("监测预警", re.compile(r"监测|预警|观测点")),
    ("支挡结构", re.compile(r"支挡|挡护")),
    ("注浆加固", re.compile(r"注浆|灌浆|固结")),
]

ROLE_WORDS: list[tuple[str, re.Pattern]] = [
    ("勘察报告", re.compile(r"勘察|勘查|地质勘察|地质勘查")),
    ("设计文件", re.compile(r"施工图设计|设计文件|施工图")),
    ("评估报告", re.compile(r"评估|危险性评估")),
    ("监测数据", re.compile(r"监测")),
    ("巡查记录", re.compile(r"巡查|排查|检查记录")),
    ("竣工图", re.compile(r"竣工图")),
]

ROUTE_RE = re.compile(r"\b([GSgs]\s?\d{2,4})\b")


# ---------------- 工具 ----------------


def _norm_station(raw: str) -> str:
    """K 2388 + 976 → K2388+976；统一全角与空格。"""
    s = raw.replace("＋", "+").replace(" ", "").upper()
    m = re.match(r"K(\d+)\+(\d+(?:\.\d+)?)", s)
    return f"K{m.group(1)}+{m.group(2)}" if m else s


def _station_regex(station: str) -> re.Pattern:
    """从归一桩号生成宽松匹配（容忍空格、全角加号）。"""
    m = re.match(r"K(\d+)\+(\d+(?:\.\d+)?)", station)
    if not m:
        return re.compile(re.escape(station))
    return re.compile(
        rf"[Kk]\s*{m.group(1)}\s*[+＋]\s*{re.escape(m.group(2))}"
    )


def _detect_hazard(text_buf: str) -> str | None:
    for name, rx in HAZARD_WORDS:
        if rx.search(text_buf):
            return name
    return None


def _detect_side(text_buf: str) -> str:
    """左/内侧 → 左；右/外侧 → 右；其余为空。"""
    m = SIDE_WORDS.search(text_buf)
    if not m:
        return ""
    raw = m.group(1)
    if "左" in raw or "内" in raw:
        return "左"
    if "右" in raw or "外" in raw:
        return "右"
    return ""


def _route_from(*candidates: str) -> str:
    for cand in candidates:
        if not cand:
            continue
        m = ROUTE_RE.search(cand)
        if m:
            return m.group(1).replace(" ", "").upper()
    return "未标注"


def _detect_role(file_name: str, first_text: str) -> str:
    for name, rx in ROLE_WORDS:
        if rx.search(file_name or ""):
            return name
    for name, rx in ROLE_WORDS:
        if rx.search(first_text or ""):
            return name
    return "其他"


# ---------------- 边坡抽取 ----------------


def _norm_text(body: str) -> str:
    """去空格、统一加号/波浪号/大小写，便于桩号包含判断。"""
    s = (body or "").upper()
    for a, b in (("＋", "+"), ("～", "~"), ("－", "-"), ("—", "-")):
        s = s.replace(a, b)
    return re.sub(r"\s+", "", s)


def _slope_in_text(item: dict, body_norm: str) -> bool:
    """片段是否真的讲这个边坡：区间要求起终点都出现，单点要求桩号出现。"""
    station = item["station"]
    parts = [_norm_station(x) for x in station.split("~") if x]
    if len(parts) == 2:
        return parts[0] in body_norm and parts[1] in body_norm
    if parts and parts[0].startswith("K"):
        return parts[0] in body_norm
    if not parts:
        return False
    return bool(re.search(rf"(?<![A-Z0-9]){re.escape(parts[0])}(?![0-9])", body_norm))


def _project_bounds(chunks: list[tuple[int, int | None, str]]) -> tuple[str, str] | None:
    """从标题页取项目总里程（跨度 >10km 的最大区间），用于过滤边界假工点。"""
    best = None
    best_span = 0.0
    for _cid, _page, body in chunks[:4]:
        for m in RANGE_RE.finditer(body or ""):
            start, end = _norm_station(m.group(1)), _norm_station(m.group(2))
            a, b = _station_m(start), _station_m(end)
            if a is None or b is None or b <= a:
                continue
            span = b - a
            if span > 10000 and span > best_span:
                best, best_span = (start, end), span
    return best


def _route_fallback(file_name: str) -> str:
    """没有 G/S 编号时，用文件名里的「丹东线」之类线路名。"""
    m = re.search(r"([\u4e00-\u9fa5]{2,6}(?:线|公路))", file_name or "")
    return m.group(1) if m else "未标注"


def _station_m(station: str) -> float | None:
    """K2388+976 → 2388976.0（米），用于距离比较。"""
    m = re.match(r"K(\d+)\+(\d+(?:\.\d+)?)$", station)
    if not m:
        return None
    return int(m.group(1)) * 1000 + float(m.group(2))


def _slopes_from_filename(file_name: str, route: str) -> list[dict]:
    """文件名里程兜底：G209-3181.800-3183.000-施工图 → K3181+800~K3183+000。"""
    m = re.search(
        r"(\d{2,4})\.(\d{3})\s*[-~～]\s*(\d{2,4})\.(\d{3})", file_name or ""
    )
    if not m:
        return []
    start = f"K{int(m.group(1))}+{m.group(2)}"
    end = f"K{int(m.group(3))}+{m.group(4)}"
    hazard = _detect_hazard(file_name or "") or "未分类"
    return [{
        "code": f"{route}-{start}~{end}-{hazard}",
        "name": f"{start}~{end} {hazard}",
        "station": f"{start}~{end}",
        "hazard_type": hazard,
        "summary": f"（据文件名里程）{file_name}",
        "evidence": [],
    }]


def _extract_slopes(route: str, chunks: list[tuple[int, int | None, str]]) -> list[dict]:
    """从片段里抽边坡：桩号区间 / 单桩号 + 灾害 / 命名滑体（H1、Ⅱ号）。

    过滤与合并：丢「未分类」与超长项目里程，合并 OCR 相近变体，单点落进区间时并入。
    返回 [{code,name,station,hazard_type,summary,evidence:[chunk_id...]}]。
    """
    raw: list[dict] = []

    def push(start: str, end: str | None, hazard: str, side: str | None, text_buf: str, cid: int):
        raw.append({
            "start": start,
            "end": end,
            "hazard": hazard,
            "side": side or "",
            "summary": re.sub(r"\s+", " ", (text_buf or "").strip())[:120],
            "evidence": [cid],
        })

    for cid, _page, body in chunks:
        body_ = body or ""
        ranging = False
        for m in RANGE_RE.finditer(body_):
            start, end = _norm_station(m.group(1)), _norm_station(m.group(2))
            window = body_[max(0, m.start() - 90): m.end() + 140]
            hazard = _detect_hazard(window) or _detect_hazard(body_)
            if not hazard:
                continue
            push(start, end, hazard, _detect_side(window), window, cid)
            ranging = True
        if not ranging:
            for m in SINGLE_RE.finditer(body_):
                window = body_[max(0, m.start() - 70): m.end() + 110]
                hazard = _detect_hazard(window)
                if not hazard:
                    continue
                push(_norm_station(m.group(0)), None, hazard, _detect_side(window), window, cid)
        for m in LABEL_RE.finditer(body_):
            label = m.group(1).replace(" ", "")
            window = body_[max(0, m.start() - 40): m.end() + 80]
            hazard = _detect_hazard(window) or "滑坡"
            label = label.replace("号滑体", "")
            push(label, None, hazard, None, window, cid)

    # 1) 丢掉无效 / 超长（项目总里程）/ 无灾害
    valid: list[dict] = []
    for item in raw:
        if item["hazard"] == "未分类":
            continue
        start_m = _station_m(item["start"])
        end_m = _station_m(item["end"]) if item["end"] else None
        if start_m is not None and end_m is not None:
            if end_m <= start_m:
                continue
            if end_m - start_m > 3000:
                continue
        valid.append(item)

    # 2) 合并同灾害同侧的相近区间（OCR 变体）
    valid.sort(key=lambda x: (x["hazard"], x["side"], _station_m(x["start"]) or 0))
    merged: list[dict] = []
    for item in valid:
        start_m = _station_m(item["start"])
        end_m = _station_m(item["end"]) if item["end"] else None
        hit = None
        for cur in merged:
            if cur["hazard"] != item["hazard"] or cur["side"] != item["side"]:
                continue
            cs = _station_m(cur["start"])
            ce = _station_m(cur["end"]) if cur["end"] else None
            if cs is None or start_m is None:
                continue
            if abs(cs - start_m) <= 12 and (ce is None or end_m is None or abs(ce - end_m) <= 100):
                hit = cur
                break
        if hit is None:
            merged.append(dict(item, evidence=list(item["evidence"])))
            continue
        # 取更外扩的区间，证据合并
        if start_m < (_station_m(hit["start"]) or start_m):
            hit["start"] = item["start"]
        if item["end"] and (hit["end"] is None or (end_m or 0) > (_station_m(hit["end"]) or 0)):
            hit["end"] = item["end"]
        for cid in item["evidence"]:
            if cid not in hit["evidence"]:
                hit["evidence"].append(cid)

    # 3) 同区间同灾害：无侧别条目让位给有侧别条目（合并证据）
    grouped: dict[tuple, list[dict]] = {}
    for m in merged:
        grouped.setdefault((m["start"], m["end"], m["hazard"]), []).append(m)
    deduped: list[dict] = []
    for group in grouped.values():
        sided = [m for m in group if m["side"]]
        if sided:
            for m in sided:
                for other in group:
                    if other is m or other["side"]:
                        continue
                    for cid in other["evidence"]:
                        if cid not in m["evidence"]:
                            m["evidence"].append(cid)
            deduped.extend(sided)
        else:
            deduped.extend(group)
    merged = deduped

    # 4) 单点滑体落进同灾害同侧区间时并入，避免重复
    ranges = [m for m in merged if m["end"]]
    points = [m for m in merged if not m["end"]]
    for pt in points:
        p_m = _station_m(pt["start"])
        if p_m is None:
            continue
        for rg in ranges:
            if rg["hazard"] != pt["hazard"]:
                continue
            if rg["side"] and pt["side"] and rg["side"] != pt["side"]:
                continue
            rs, re_ = _station_m(rg["start"]), _station_m(rg["end"])
            if rs is not None and re_ is not None and rs <= p_m <= re_:
                for cid in pt["evidence"]:
                    if cid not in rg["evidence"]:
                        rg["evidence"].append(cid)
                pt["_drop"] = True
                break

    items = [m for m in merged if not m.get("_drop")]

    out: list[dict] = []
    seen: dict[str, dict] = {}
    for item in items:
        side = item["side"]
        code = f"{route}-{item['start']}"
        if item["end"]:
            code += f"~{item['end']}"
        code += f"-{item['hazard']}"
        if side:
            code += f"-{side}"
        station = f"{item['start']}~{item['end']}" if item["end"] else item["start"]
        entry = {
            "code": code,
            "name": f"{station} {side}{item['hazard']}".strip(),
            "station": station,
            "hazard_type": item["hazard"],
            "summary": item["summary"],
            "evidence": item["evidence"],
        }
        if code in seen:
            for cid in item["evidence"]:
                if cid not in seen[code]["evidence"]:
                    seen[code]["evidence"].append(cid)
            continue
        seen[code] = entry
        out.append(entry)
    out.sort(key=lambda x: (_station_m(x["station"].split("~")[0]) or 0, x["code"]))
    return out


def _chunk_tags(body: str) -> dict[str, list[str]]:
    """片段标签：灾害 / 病害 / 措施（各自去重，保持词表顺序）。"""
    out: dict[str, list[str]] = {"hazard": [], "issue": [], "measure": []}
    for name, rx in HAZARD_WORDS:
        if rx.search(body):
            out["hazard"].append(name)
    for name, rx in ISSUE_WORDS:
        if rx.search(body):
            out["issue"].append(name)
    for name, rx in MEASURE_WORDS:
        if rx.search(body):
            out["measure"].append(name)
    return out


# ---------------- 落库 ----------------


def _clear_file(conn, file_id: int) -> None:
    """清掉该文件的边坡与 auto 标签（人工标签保留）。"""
    slope_ids = [r[0] for r in conn.execute(
        text("SELECT id FROM slope WHERE file_meta_id = :f"), {"f": file_id}
    )]
    if slope_ids:
        conn.execute(
            text("DELETE FROM slope_source WHERE slope_id IN (SELECT id FROM slope WHERE file_meta_id = :f)"),
            {"f": file_id},
        )
        conn.execute(text("DELETE FROM slope WHERE file_meta_id = :f"), {"f": file_id})
    conn.execute(
        text(
            "DELETE FROM chunk_tag WHERE source = 'auto' AND chunk_id IN "
            "(SELECT id FROM doc_chunk WHERE file_meta_id = :f)"
        ),
        {"f": file_id},
    )


def annotate_file(sess: OrmSession, file_id: int) -> dict:
    """单文件标注：边坡 + 片段标签 + 章节语义。幂等。"""
    meta = sess.execute(
        text("SELECT id, file_name, library, doc_type FROM file_meta WHERE id = :f"), {"f": file_id}
    ).mappings().first()
    if meta is None:
        return {"file_id": file_id, "skipped": "no file"}
    chunks = sess.execute(
        text(
            "SELECT id, chunk_idx, page, COALESCE(summary,''), chunk_text FROM doc_chunk "
            "WHERE file_meta_id = :f ORDER BY chunk_idx"
        ),
        {"f": file_id},
    ).all()
    if not chunks:
        return {"file_id": file_id, "skipped": "no chunks"}

    first_text = chunks[0][4] if chunks else ""
    route = _route_from(meta["file_name"] or "", *[c[4] for c in chunks[:6]])
    if route == "未标注":
        route = _route_fallback(meta["file_name"] or "")
    rows = [(r[0], r[2], r[4]) for r in chunks]
    slopes = _extract_slopes(route, rows)
    if not slopes:
        # 图纸类文件正文没有桩号，退回文件名里的里程（G209-3181.800-3183.000）
        slopes = _slopes_from_filename(meta["file_name"] or "", route)
    role = _detect_role(meta["file_name"] or "", first_text or "")

    # 项目总里程边界（K150+000 / K277+550 这类标题里程）不是工点
    bounds = _project_bounds([(r[0], r[1], r[3]) for r in chunks])


    if bounds:
        start_m, end_m = _station_m(bounds[0]), _station_m(bounds[1])
        kept = []
        for item in slopes:
            parts = [_station_m(x) for x in item["station"].split("~") if x]
            if len(parts) == 1 and parts[0] in (start_m, end_m):
                continue  # 项目起点/终点里程被当成工点
            kept.append(item)
        slopes = kept

    conn = sess.connection()
    _clear_file(conn, file_id)
    now = datetime.now(UTC).isoformat(sep=" ")
    slope_rows = []
    for item in slopes:
        station = item["station"]
        cur = conn.execute(
            text(
                "INSERT INTO slope (file_meta_id, code, name, route, station, hazard_type, status, summary, created_at) "
                "VALUES (:f, :code, :name, :route, :station, :hazard, 'active', :summary, :now)"
            ),
            {
                "f": file_id,
                "code": item["code"],
                "name": item["name"],
                "route": route,
                "station": station,
                "hazard": item["hazard_type"],
                "summary": item["summary"],
                "now": now,
            },
        )
        sid = cur.lastrowid
        slope_rows.append((sid, item))

    # 片段 → 边坡：逐边坡严格匹配（区间要求起终点同现），证据数才可信
    slope_of_chunk: dict[int, int] = {}
    slope_items = [(sid, item) for sid, item in slope_rows]
    evidence_count = {sid: 0 for sid, _ in slope_items}
    for chunk_id, _idx, page, _sum, body in chunks:
        body_norm = _norm_text(body or "")
        for sid, item in slope_items:
            if not _slope_in_text(item, body_norm):
                continue
            conn.execute(
                text(
                    "INSERT OR IGNORE INTO slope_source (slope_id, source_type, chunk_id, node_id, confidence, note, created_at) "
                    "VALUES (:sid, 'chunk', :cid, NULL, 0.9, :note, :now)"
                ),
                {"sid": sid, "cid": chunk_id, "note": f"p{page or ''}", "now": now},
            )
            evidence_count[sid] += 1
            slope_of_chunk.setdefault(chunk_id, sid)
        tags = _chunk_tags(body or "")
        if tags["hazard"]:
            # 主灾害 = 第一个命中；其余为副标签
            primary = tags["hazard"][0]
            for hazard in tags["hazard"]:
                conn.execute(
                    text(
                        "INSERT OR IGNORE INTO chunk_tag (chunk_id, tag_type, tag_code, confidence, source, created_at) "
                        "VALUES (:cid, 'hazard', :code, :conf, 'auto', :now)"
                    ),
                    {"cid": chunk_id, "code": hazard, "conf": 1.0 if hazard == primary else 0.7, "now": now},
                )
        for tag_type, values in (("issue", tags["issue"]), ("measure", tags["measure"])):
            for value in values:
                conn.execute(
                    text(
                        "INSERT OR IGNORE INTO chunk_tag (chunk_id, tag_type, tag_code, confidence, source, created_at) "
                        "VALUES (:cid, :tt, :code, 0.8, 'auto', :now)"
                    ),
                    {"cid": chunk_id, "tt": tag_type, "code": value, "now": now},
                )
    # 零证据边坡：从没被任何片段提到的，删掉（多为目录/标题里程的误抽）
    empty_ids = [sid for sid, cnt in evidence_count.items() if cnt == 0]
    if empty_ids:
        conn.execute(
            text("DELETE FROM slope_source WHERE slope_id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": empty_ids},
        )
        conn.execute(
            text("DELETE FROM slope WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
            {"ids": empty_ids},
        )

    # 文件角色：每个片段一条（便于按文件/片段两个维度统计）
    for chunk in chunks:
        chunk_id = chunk[0]
        conn.execute(
            text(
                "INSERT OR IGNORE INTO chunk_tag (chunk_id, tag_type, tag_code, confidence, source, created_at) "
                "VALUES (:cid, 'role', :code, 1.0, 'auto', :now)"
            ),
            {"cid": chunk_id, "code": role, "now": now},
        )

    # 章节语义：level → node_type；标题命中桩号/标签 → slope_id
    nodes = conn.execute(
        text("SELECT id, level, title, number FROM outline_node WHERE file_meta_id = :f"), {"f": file_id}
    ).all()
    for node_id, level, title, _number in nodes:
        node_type = "chapter" if level == 1 else "section" if level == 2 else "clause"
        slope_id = None
        title_norm = _norm_text(title or "")
        if title_norm:
            for sid, item in slope_rows:
                if _slope_in_text(item, title_norm):
                    slope_id = sid
                    break
        conn.execute(
            text(
                "UPDATE outline_node SET node_type = :nt, slope_id = :sid, "
                "confidence = CASE WHEN :sid IS NULL THEN confidence ELSE 0.8 END WHERE id = :nid"
            ),
            {"nt": node_type, "sid": slope_id, "nid": node_id},
        )

    sess.commit()
    return {
        "file_id": file_id,
        "file": meta["file_name"],
        "route": route,
        "role": role,
        "slopes": len(slopes),
        "chunks": len(chunks),
        "chunks_with_slope": len(slope_of_chunk),
    }


def annotate_pending(sess: OrmSession, force: bool = False) -> dict:
    """对案例库文件做标注；默认只处理还没有边坡的文件。"""
    from sqlalchemy import text as _text

    sql = (
        "SELECT f.id FROM file_meta f "
        "WHERE f.library = 'doc' AND EXISTS (SELECT 1 FROM doc_chunk c WHERE c.file_meta_id = f.id)"
    )
    if not force:
        sql += " AND NOT EXISTS (SELECT 1 FROM slope s WHERE s.file_meta_id = f.id)"
    ids = [r[0] for r in sess.execute(_text(sql + " ORDER BY f.id")).all()]
    results = []
    for fid in ids:
        try:
            results.append(annotate_file(sess, fid))
        except Exception as exc:  # noqa: BLE001 - 单文件失败不影响其它文件
            sess.rollback()
            results.append({"file_id": fid, "error": str(exc)[:200]})
    return {
        "files": len(ids),
        "slopes": sum(r.get("slopes", 0) for r in results),
        "errors": [r for r in results if r.get("error")],
        "details": results,
    }


def check_annotations(sess: OrmSession) -> dict:
    """标注覆盖率概览。"""
    row = sess.execute(
        text(
            "SELECT (SELECT COUNT(*) FROM file_meta WHERE library='doc') AS files, "
            "(SELECT COUNT(*) FROM slope) AS slopes, "
            "(SELECT COUNT(DISTINCT file_meta_id) FROM slope) AS slope_files, "
            "(SELECT COUNT(*) FROM chunk_tag) AS chunk_tags, "
            "(SELECT COUNT(*) FROM doc_chunk WHERE file_meta_id IN "
            " (SELECT id FROM file_meta WHERE library='doc')) AS doc_chunks"
        )
    ).mappings().first()
    return {k: (row[k] or 0) for k in row.keys()}
