"""历史数据迁移：把现有规则/边坡/文件转成草稿并按范式重构（P3）。

- 现有 156 条规则、206 条边坡 → draft_item（target=rule/slope），补 standard_level、
  ordinal、applicable_object、conclusion、边坡四字段、风险等级、片段引用。
- 正式表置 draft_legacy，正式视图暂不显示，等待用户审核入库。
- 幂等：已有对应 _entity_id 的草稿则跳过。
"""

from __future__ import annotations

import json
import re

from sqlalchemy import text
from sqlalchemy.orm import Session as OrmSession

from db import drafts
from db.workspace import chunk_code, derive_standard_level, derive_standard_no

_HAZARDS = ("滑坡", "崩塌", "泥石流", "水毁", "边坡变形", "岩溶塌陷", "采空塌陷", "地面沉降", "地裂缝")


def _std_level(source: str, summary: str = "") -> str | None:
    level = derive_standard_level(source)
    if level:
        return level
    if "国家标准" in (summary or ""):
        return "国标"
    if "行业标准" in (summary or ""):
        return "行标"
    return None


def _sentences(texts: list[str]) -> list[str]:
    body = "\n".join(texts or [])
    parts = re.split(r"[。；;！!？?\n]", body)
    return [p.strip() for p in parts if len(p.strip()) >= 6]


def _collect(texts: list[str], words: tuple[str, ...], limit: int = 2, max_len: int = 220) -> str:
    out = []
    for sent in _sentences(texts):
        if any(mark in sent for mark in _TOC_MARKS):
            continue
        if any(w in sent for w in words):
            if sent not in out:
                out.append(sent)
        if len(out) >= limit:
            break
    return "；".join(s[:max_len] for s in out)


def _risk_level(text: str, hazard: str) -> str:
    if re.search(r"危险性(?:较)?大|严重|不稳定|强发育", text):
        return "高"
    if re.search(r"危险性中等|危险性中|欠稳定|中等发育", text):
        return "中"
    if re.search(r"危险性(?:较)?小|稳定|弱发育", text):
        return "低"
    return "中" if hazard in _HAZARDS else "待评估"


def _applicable_object(hazard: str, text: str) -> str:
    obj = "边坡"
    for word, label in (
        ("危岩", "危岩体"),
        ("路基", "路基"),
        ("桥梁", "桥梁"),
        ("隧道", "隧道"),
        ("管线", "管线"),
        ("场地", "场地"),
    ):
        if word in text:
            obj = label
            break
    return f"{hazard or '边坡'}·{obj}"


def _conclusion(risk_level: str | None, level_raw: str | None, text: str) -> str:
    if level_raw:
        return level_raw
    if risk_level:
        return risk_level
    m = re.search(r"(?:则)?(危险性(?:较)?大|危险性中等|危险性中|危险性(?:较)?小|稳定|欠稳定|不稳定)", text)
    return m.group(1) if m else ""


def _rule_refs(sess: OrmSession, rule: dict, limit: int = 2) -> list[dict]:
    file_id = rule.get("file_meta_id")
    if not file_id and rule.get("source_spec"):
        file_id = sess.execute(
            text("SELECT id FROM file_meta WHERE file_name = :n LIMIT 1"), {"n": rule["source_spec"]}
        ).scalar()
    if not file_id:
        return []
    rows = sess.execute(
        text(
            "SELECT dc.id, dc.chunk_idx, dc.page, dc.chunk_text FROM doc_chunk dc "
            "WHERE dc.file_meta_id = :f ORDER BY dc.chunk_idx"
        ),
        {"f": file_id},
    ).mappings().all()
    if not rows:
        return []
    body = rule.get("rule_text") or ""
    parts = [p.strip() for p in re.split(r"[，。；、,;\s]+", body) if len(p.strip()) >= 4]
    clause = (rule.get("clause_no") or "").strip()
    scored = []
    for idx, row in enumerate(rows):
        hits = sum(1 for p in parts if p in (row["chunk_text"] or ""))
        if clause and clause in (row["chunk_text"] or ""):
            hits += 1
        scored.append((hits, -idx, row))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best = scored[0][0] if scored else 0
    picked = [row for hits, _, row in scored if hits >= max(1, best)][:limit] if best > 0 else [rows[0]]
    return [
        {
            "chunk_id": r["id"],
            "code": chunk_code(file_id, r["chunk_idx"]),
            "page": r["page"],
            "quote": (r["chunk_text"] or "")[:160],
        }
        for r in picked
    ]


_TOC_MARKS = ("目录", "图表名称", "图号", "断面图", "平面图", "页 ")


def _slope_evidence(sess: OrmSession, slope_id: int) -> list[dict]:
    rows = sess.execute(
        text(
            "SELECT dc.id, dc.chunk_idx, dc.page, dc.chunk_text, ss.note FROM slope_source ss "
            "JOIN doc_chunk dc ON dc.id = ss.chunk_id WHERE ss.slope_id = :sid "
            "ORDER BY dc.file_meta_id, dc.chunk_idx"
        ),
        {"sid": slope_id},
    ).mappings().all()
    scored = []
    for idx, r in enumerate(rows):
        body = r["chunk_text"] or ""
        score = 0
        if "基本情况" in body:
            score += 3
        if "稳定性" in body:
            score += 2
        if "成因" in body or "机理" in body:
            score += 2
        if "变形" in body or "裂缝" in body:
            score += 1
        if any(mark in body for mark in _TOC_MARKS):
            score -= 5
        scored.append((score, -idx, r))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = []
    for score, _, r in scored:
        if score < 0 and out:
            continue
        out.append(
            {
                "chunk_id": r["id"],
                "page": r["page"],
                "quote": (r["chunk_text"] or "")[:160],
            }
        )
        if len(out) >= 5:
            break
    return out


def run(sess: OrmSession) -> dict:
    stats = {"files": 0, "rules": 0, "slopes": 0, "skipped": 0}
    existing = set()
    for d in drafts.list_drafts(sess):
        eid = (d.get("payload") or {}).get("_entity_id")
        if eid is not None:
            existing.add((d["target"], int(eid)))

    # 1) 文件：生成文件草稿并置 draft
    files = sess.execute(
        text("SELECT id FROM file_meta ORDER BY id")
    ).scalars().all()
    for file_id in files:
        try:
            drafts.ensure_file_draft(sess, file_id)
            sess.execute(text("UPDATE file_meta SET status = 'draft' WHERE id = :id"), {"id": file_id})
            stats["files"] += 1
        except Exception:  # noqa: BLE001
            sess.rollback()
    sess.commit()

    # 2) 规则
    rule_rows = sess.execute(
        text(
            "SELECT r.*, f.file_name AS file_name, f.summary AS file_summary FROM rule_lib r "
            "LEFT JOIN file_meta f ON f.id = r.file_meta_id ORDER BY r.id"
        )
    ).mappings().all()
    ordinals: dict[str, int] = {}
    for row in rule_rows:
        rule = dict(row)
        if ("rule", rule["id"]) in existing:
            stats["skipped"] += 1
            continue
        source = rule.get("source_spec") or ""
        summary = rule.get("file_summary") or ""
        file_row = sess.execute(
            text("SELECT id, summary FROM file_meta WHERE file_name = :n LIMIT 1"),
            {"n": source},
        ).mappings().first() if source else None
        file_id = rule.get("file_meta_id") or (file_row["id"] if file_row else None)
        if file_row and not summary:
            summary = file_row["summary"] or ""
        level = _std_level(source, summary)
        key = f"{level or ''}|{source}"
        ordinals[key] = ordinals.get(key, 0) + 1
        refs = _rule_refs(sess, rule)
        payload = {
            "_entity_id": rule["id"],
            "rule_text": rule["rule_text"],
            "clause_no": rule.get("clause_no"),
            "source_spec": source,
            "condition_json": rule.get("condition_json"),
            "risk_level": rule.get("risk_level"),
            "hazard_type": rule.get("hazard_type"),
            "level_family": rule.get("level_family"),
            "level_raw": rule.get("level_raw"),
            "level_norm": rule.get("level_norm"),
            "level_rank": rule.get("level_rank"),
            "standard_level": level,
            "standard_no": derive_standard_no(source) or derive_standard_no(rule.get("file_name") or ""),
            "ordinal": ordinals[key],
            "applicable_object": _applicable_object(rule.get("hazard_type") or "", rule["rule_text"] or ""),
            "conclusion": _conclusion(rule.get("risk_level"), rule.get("level_raw"), rule["rule_text"] or ""),
            "rule_type": "grade" if rule.get("level_norm") or rule.get("level_raw") else "judge",
            "file_meta_id": file_id,
        }
        paradigm = "rule.grade" if payload["rule_type"] == "grade" else "rule.judge"
        drafts.create_draft(
            sess,
            file_id=file_id,
            paradigm_id=paradigm,
            target="rule",
            title=rule["rule_text"][:60],
            payload=payload,
            chunk_refs=refs,
            confidence=rule.get("confidence"),
            note="历史数据按范式重构（待审核）",
        )
        sess.execute(text("UPDATE rule_lib SET status = 'draft_legacy' WHERE id = :id"), {"id": rule["id"]})
        stats["rules"] += 1
    sess.commit()

    # 3) 边坡
    slope_rows = sess.execute(text("SELECT * FROM slope ORDER BY id")).mappings().all()
    for row in slope_rows:
        slope = dict(row)
        if ("slope", slope["id"]) in existing:
            stats["skipped"] += 1
            continue
        refs = _slope_evidence(sess, slope["id"])
        texts = [r.get("quote") or "" for r in refs]
        full = "\n".join(texts)
        hazard = slope.get("hazard_type") or ""
        basic = _collect(texts, ("坡高", "坡度", "坡长", "规模", "体积", "长度", "宽度", "高差", "高度"))
        if not basic:
            basic = f"{slope.get('station') or ''} {hazard}；详见原文片段".strip()
        damage = _collect(texts, ("裂缝", "变形", "滑塌", "掉块", "鼓胀", "坍塌", "拉裂", "隆起", "下沉", "剥落"))
        cause = _collect(texts, ("成因", "机理", "诱发", "降雨", "地下水", "开挖", "卸荷", "风化", "构造"))
        stability = _collect(texts, ("稳定", "不稳定", "欠稳定"))
        risk = _risk_level(full, hazard)
        payload = {
            "_entity_id": slope["id"],
            "code": slope.get("code"),
            "name": slope.get("name"),
            "route": slope.get("route"),
            "station": slope.get("station"),
            "hazard_type": hazard,
            "summary": slope.get("summary"),
            "basic_info": basic,
            "damage_features": damage,
            "cause_mechanism": cause,
            "stability": stability,
            "risk_type": hazard,
            "risk_level_norm": risk,
            "file_meta_id": slope.get("file_meta_id"),
        }
        paradigm = {
            "滑坡": "slope.landslide",
            "崩塌": "slope.rockfall",
            "泥石流": "slope.debris",
            "水毁": "slope.flood",
        }.get(hazard, "slope.landslide")
        drafts.create_draft(
            sess,
            file_id=slope.get("file_meta_id"),
            paradigm_id=paradigm,
            target="slope",
            title=slope.get("code"),
            payload=payload,
            chunk_refs=refs,
            confidence=0.8,
            note="历史数据按范式重构（待审核）",
        )
        sess.execute(text("UPDATE slope SET status = 'draft_legacy' WHERE id = :id"), {"id": slope["id"]})
        stats["slopes"] += 1
    sess.commit()
    return stats


def main() -> None:
    from core.config import get_settings
    from db.engine import make_engine, make_session_factory

    settings = get_settings()
    engine, _ = make_engine(settings)
    session_factory = make_session_factory(engine)
    sess = session_factory()
    try:
        stats = run(sess)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    finally:
        sess.close()


if __name__ == "__main__":
    main()


def repair(sess: OrmSession) -> dict:
    """修复已生成规则草稿的标准级别/编号/序号/适用对象/结论。"""
    rows = drafts.list_drafts(sess, target="rule")
    groups: dict[str, int] = {}
    fixed = 0
    for d in rows:
        payload = d.get("payload") or {}
        source = payload.get("source_spec") or ""
        file_row = sess.execute(
            text("SELECT id, summary FROM file_meta WHERE file_name = :n LIMIT 1"), {"n": source}
        ).mappings().first() if source else None
        summary = (file_row or {}).get("summary") or ""
        level = _std_level(source, summary)
        std_no = payload.get("standard_no") or derive_standard_no(source)
        key = f"{level or ''}|{source}"
        groups[key] = groups.get(key, 0) + 1
        payload["standard_level"] = level
        payload["standard_no"] = std_no
        payload["file_meta_id"] = payload.get("file_meta_id") or ((file_row or {}).get("id"))
        payload["ordinal"] = groups[key]
        if not payload.get("applicable_object"):
            payload["applicable_object"] = _applicable_object(
                payload.get("hazard_type") or "", payload.get("rule_text") or ""
            )
        if not payload.get("conclusion"):
            payload["conclusion"] = _conclusion(
                payload.get("risk_level"), payload.get("level_raw"), payload.get("rule_text") or ""
            )
        sess.execute(
            text("UPDATE draft_item SET payload_json = :p WHERE id = :id"),
            {"p": json.dumps(payload, ensure_ascii=False), "id": d["id"]},
        )
        # 若已发布，同步正式行
        if d.get("published_id"):
            sess.execute(
                text(
                    "UPDATE rule_lib SET standard_level = :lvl, standard_no = :no, ordinal = :ord, "
                    "applicable_object = :obj, conclusion = :con WHERE id = :id"
                ),
                {
                    "lvl": level,
                    "no": std_no,
                    "ord": payload["ordinal"],
                    "obj": payload["applicable_object"],
                    "con": payload["conclusion"],
                    "id": d["published_id"],
                },
            )
        fixed += 1
    sess.commit()
    return {"fixed": fixed}


def repair_slopes(sess: OrmSession) -> dict:
    """重算边坡草稿的四字段、风险等级与证据（优先正文段，跳过目录/图名段）。"""
    fixed = 0
    for d in drafts.list_drafts(sess, target="slope"):
        payload = d.get("payload") or {}
        entity_id = payload.get("_entity_id")
        if not entity_id:
            continue
        refs = _slope_evidence(sess, int(entity_id))
        texts = [r.get("quote") or "" for r in refs]
        full = "\n".join(texts)
        hazard = payload.get("hazard_type") or ""
        basic = _collect(texts, ("坡高", "坡度", "坡长", "规模", "体积", "长度", "宽度", "高差", "高度"))
        if not basic:
            basic = f"{payload.get('station') or ''} {hazard}；详见原文片段".strip()
        payload["basic_info"] = basic
        payload["damage_features"] = _collect(texts, ("裂缝", "变形", "滑塌", "掉块", "鼓胀", "坍塌", "拉裂", "隆起", "下沉", "剥落"))
        payload["cause_mechanism"] = _collect(texts, ("成因", "机理", "诱发", "降雨", "地下水", "开挖", "卸荷", "风化", "构造"))
        payload["stability"] = _collect(texts, ("稳定性评价", "稳定状态", "整体稳定", "不稳定", "欠稳定"))
        payload["risk_level_norm"] = _risk_level(full, hazard)
        payload["risk_type"] = hazard
        sess.execute(
            text("UPDATE draft_item SET payload_json = :p, chunk_refs = :refs WHERE id = :id"),
            {
                "p": json.dumps(payload, ensure_ascii=False),
                "refs": json.dumps(refs, ensure_ascii=False),
                "id": d["id"],
            },
        )
        if d.get("published_id"):
            sess.execute(
                text(
                    "UPDATE slope SET basic_info = :b, damage_features = :d, cause_mechanism = :c, "
                    "stability = :s, risk_type = :rt, risk_level_norm = :rl WHERE id = :id"
                ),
                {
                    "b": payload["basic_info"],
                    "d": payload["damage_features"],
                    "c": payload["cause_mechanism"],
                    "s": payload["stability"],
                    "rt": payload["risk_type"],
                    "rl": payload["risk_level_norm"],
                    "id": d["published_id"],
                },
            )
        fixed += 1
    sess.commit()
    return {"fixed": fixed}
