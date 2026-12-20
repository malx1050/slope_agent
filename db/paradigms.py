"""范式注册：13 个内置变体，全部绑定现有表与视图（P2）。

每个范式声明：目标表、绑定视图、字段（key/label/type/required）、发布映射。
字段来源限制为现有列 / 派生 / 新增列 / 片段引用，见 docs/最终方案。
"""

from __future__ import annotations

import json

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session as OrmSession

_FILE_FIELDS = [
    {"key": "file_name", "label": "文件名", "type": "text", "required": True},
    {"key": "role", "label": "资料类型", "type": "text"},
    {"key": "standard_level", "label": "标准级别", "type": "enum", "options": ["国标", "行标", "团标", "地方", "其他"]},
    {"key": "standard_no", "label": "标准编号", "type": "text"},
    {"key": "pages", "label": "页数", "type": "int"},
    {"key": "image_pages", "label": "图片页数", "type": "int"},
    {"key": "image_count", "label": "图片张数", "type": "int"},
    {"key": "formula_chunks", "label": "公式段落", "type": "int"},
    {"key": "summary", "label": "摘要", "type": "longtext"},
]

_RULE_FIELDS = [
    {"key": "rule_text", "label": "规则条目", "type": "longtext", "required": True},
    {"key": "clause_no", "label": "规则依据（条款）", "type": "text"},
    {"key": "applicable_object", "label": "适用对象", "type": "text"},
    {"key": "conclusion", "label": "规则结论", "type": "text"},
    {"key": "standard_level", "label": "标准级别", "type": "enum", "options": ["国标", "行标", "团标", "地方", "其他"]},
    {"key": "standard_no", "label": "标准编号", "type": "text"},
    {"key": "ordinal", "label": "序号", "type": "int"},
    {"key": "hazard_type", "label": "适用灾害", "type": "text"},
    {"key": "risk_level", "label": "原始等级", "type": "text"},
    {"key": "condition_json", "label": "条件结构", "type": "json"},
]

_SLOPE_FIELDS = [
    {"key": "code", "label": "边坡编号", "type": "text", "required": True},
    {"key": "route", "label": "所属道路", "type": "text"},
    {"key": "station", "label": "桩号", "type": "text"},
    {"key": "hazard_type", "label": "灾害类型", "type": "text"},
    {"key": "basic_info", "label": "基本情况", "type": "longtext"},
    {"key": "damage_features", "label": "破坏特征", "type": "longtext"},
    {"key": "cause_mechanism", "label": "成因机制", "type": "longtext"},
    {"key": "stability", "label": "稳定性研判", "type": "text"},
    {"key": "risk_type", "label": "风险类型", "type": "text"},
    {"key": "risk_level_norm", "label": "风险等级", "type": "enum", "options": ["高", "中", "低", "待评估"]},
]

_STRUCTURE_FIELDS = [
    {"key": "number", "label": "编号", "type": "text"},
    {"key": "title", "label": "标题", "type": "text", "required": True},
    {"key": "level", "label": "层级", "type": "int"},
    {"key": "pages", "label": "页码", "type": "text"},
    {"key": "text", "label": "正文", "type": "longtext"},
]

_OTHER_RULE_FIELDS = [
    {"key": "title", "label": "标题", "type": "text", "required": True},
    {"key": "text_type", "label": "文本类型", "type": "enum",
     "options": ["条文", "条款", "说明", "其他"]},
    {"key": "applicable_object", "label": "适用对象", "type": "text"},
    {"key": "source_spec", "label": "来源", "type": "text"},
    {"key": "conclusion", "label": "规则结论", "type": "text"},
    {"key": "content", "label": "正文", "type": "longtext"},
    {"key": "file_id", "label": "所属文件", "type": "int"},
]

_INFO_FIELDS = [
    {"key": "title", "label": "标题", "type": "text", "required": True},
    {"key": "info_type", "label": "资讯类型", "type": "enum",
     "options": ["通知", "制度", "新闻", "监测", "其他"]},
    {"key": "source_org", "label": "来源单位", "type": "text"},
    {"key": "info_date", "label": "日期", "type": "text"},
    {"key": "summary", "label": "摘要", "type": "longtext"},
    {"key": "content", "label": "正文", "type": "longtext"},
    {"key": "file_id", "label": "所属文件", "type": "int"},
]

PARADIGMS: list[dict] = [
    {"id": "file.standard", "name": "标准规范", "target": "file", "table": "file_meta", "view": "workspace",
     "fields": _FILE_FIELDS, "applies_to": ["标准", "规范"]},
    {"id": "file.survey", "name": "勘察报告", "target": "file", "table": "file_meta", "view": "workspace",
     "fields": _FILE_FIELDS, "applies_to": ["勘察"]},
    {"id": "file.design", "name": "设计文件", "target": "file", "table": "file_meta", "view": "workspace",
     "fields": _FILE_FIELDS, "applies_to": ["施工图", "设计"]},
    {"id": "file.assess", "name": "评估报告", "target": "file", "table": "file_meta", "view": "workspace",
     "fields": _FILE_FIELDS, "applies_to": ["评估"]},
    {"id": "file.monitor", "name": "监测/巡查", "target": "file", "table": "file_meta", "view": "workspace",
     "fields": _FILE_FIELDS, "applies_to": ["监测", "巡查"]},
    {"id": "rule.misc", "name": "其他规则文本", "target": "other_rule", "table": "other_rule", "view": "other_rule",
     "fields": _OTHER_RULE_FIELDS, "applies_to": ["条文", "条款", "说明", "其他"]},
    {"id": "info.misc", "name": "其他资讯", "target": "info", "table": "info_item", "view": "info_item",
     "fields": _INFO_FIELDS, "applies_to": ["通知", "制度", "新闻", "监测", "其他"]},
    {"id": "structure.clause", "name": "章节条款", "target": "structure", "table": "outline_node", "view": "doc_clause",
     "fields": _STRUCTURE_FIELDS, "applies_to": ["全部"]},
    {"id": "rule.judge", "name": "判定规则", "target": "rule", "table": "rule_lib", "view": "rule_item",
     "fields": _RULE_FIELDS, "applies_to": ["标准"]},
    {"id": "rule.grade", "name": "分级规则", "target": "rule", "table": "rule_lib", "view": "rule_level",
     "fields": _RULE_FIELDS, "applies_to": ["标准"]},
    {"id": "rule.treat", "name": "处置规则", "target": "rule", "table": "rule_lib", "view": "rule_item",
     "fields": _RULE_FIELDS, "applies_to": ["标准"]},
    {"id": "slope.landslide", "name": "滑坡", "target": "slope", "table": "slope", "view": "doc_slope",
     "fields": _SLOPE_FIELDS, "applies_to": ["勘察", "设计", "评估"]},
    {"id": "slope.rockfall", "name": "崩塌/危岩", "target": "slope", "table": "slope", "view": "doc_slope",
     "fields": _SLOPE_FIELDS, "applies_to": ["勘察", "设计", "评估"]},
    {"id": "slope.debris", "name": "泥石流", "target": "slope", "table": "slope", "view": "doc_slope",
     "fields": _SLOPE_FIELDS, "applies_to": ["勘察", "设计", "评估"]},
    {"id": "slope.flood", "name": "水毁", "target": "slope", "table": "slope", "view": "doc_slope",
     "fields": _SLOPE_FIELDS, "applies_to": ["勘察", "设计", "评估"]},
]


def migrate(engine) -> int:
    """幂等种入范式定义（保留 enabled 开关）；旧列结构自动重建。"""
    insp = inspect(engine)
    if insp.has_table("paradigm"):
        cols = {c["name"] for c in insp.get_columns("paradigm")}
        if "table_name" not in cols:
            from db.models import Base

            with engine.begin() as conn:
                conn.exec_driver_sql("DROP TABLE paradigm")
            Base.metadata.tables["paradigm"].create(engine)
    sql = text(
        "INSERT INTO paradigm (id, name, target, table_name, view_name, version, spec_json, enabled, updated_at) "
        "VALUES (:id, :name, :target, :table_name, :view_name, 1, :spec, 1, CURRENT_TIMESTAMP) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, target=excluded.target, "
        "table_name=excluded.table_name, view_name=excluded.view_name, spec_json=excluded.spec_json"
    )
    with engine.begin() as conn:
        for item in PARADIGMS:
            spec = {
                "fields": item["fields"],
                "applies_to": item.get("applies_to", []),
                "publish": {"table": item["table"]},
            }
            conn.execute(
                sql,
                {
                    "id": item["id"],
                    "name": item["name"],
                    "target": item["target"],
                    "table_name": item["table"],
                    "view_name": item.get("view"),
                    "spec": json.dumps(spec, ensure_ascii=False),
                },
            )
    return len(PARADIGMS)


def list_paradigms(sess: OrmSession) -> list[dict]:
    rows = sess.execute(
        text("SELECT id, name, target, table_name, view_name, spec_json, enabled FROM paradigm ORDER BY target, id")
    ).mappings().all()
    out = []
    for r in rows:
        try:
            spec = json.loads(r["spec_json"] or "{}")
        except (TypeError, ValueError):
            spec = {}
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "target": r["target"],
                "table": r["table_name"],
                "view": r["view_name"],
                "enabled": r["enabled"],
                "fields": spec.get("fields", []),
                "applies_to": spec.get("applies_to", []),
            }
        )
    return out


def get_paradigm(sess: OrmSession, paradigm_id: str) -> dict | None:
    for p in list_paradigms(sess):
        if p["id"] == paradigm_id:
            return p
    return None


def pick_paradigm(sess: OrmSession, target: str, hint: str = "") -> dict | None:
    """按资料类型/灾害类型挑一个变体（不做推断时回落到第一个）。"""
    rows = [p for p in list_paradigms(sess) if p["target"] == target]
    if not rows:
        return None
    hint = hint or ""
    for p in rows:
        for word in p.get("applies_to", []):
            if word and word in hint:
                return p
    return rows[0]
