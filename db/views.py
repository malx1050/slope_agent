"""多视图数据层：字典 / 等级映射 / 标签 / SQL 视图 / 查询分发。

解决：规则库与案例库的多视图（条目、分类、等级、矩阵、条款、质量）全部由数据库
派生——单一口径的 base 表 + tag 表，视图只是投影，任意一处改动在其它视图即时可见。

边界：
- 只读查询 + 标签写入（自动标注），不做抽取；抽取仍在 skills/rules 与解析流程。
- 不依赖 Flask / 前端；api/routes_views.py 只做参数透传。
"""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session as OrmSession

# =====================================================================
# 一、种子表：字典（灾害 / 问题 / 措施 / 角色 / 等级族）
# =====================================================================

# (code, name, parent_code, sort, color, description)
HAZARD_SEED: list[tuple] = [
    ("滑坡", "滑坡", None, 1, "#C62828", "整体或局部滑移的斜坡变形"),
    ("崩塌", "崩塌", None, 2, "#D84315", "陡坡岩土体崩落"),
    ("危岩", "危岩", "崩塌", 3, "#E64A19", "崩塌的子类：独立危岩体、落石"),
    ("泥石流", "泥石流", None, 4, "#6A1B9A", "沟谷型水石流 / 泥流"),
    ("地面塌陷", "地面塌陷", None, 5, "#4527A0", "岩溶塌陷与采空塌陷的总类"),
    ("岩溶塌陷", "岩溶塌陷", "地面塌陷", 6, "#5E35B1", "可溶岩地区塌陷"),
    ("采空塌陷", "采空塌陷", "地面塌陷", 7, "#512DA8", "采空区顶板塌陷"),
    ("地面沉降", "地面沉降", None, 8, "#7B1FA2", "区域性地面下沉"),
    ("地裂缝", "地裂缝", None, 9, "#00838F", "地表开裂"),
    ("边坡变形", "边坡变形", None, 10, "#EF6C00", "坡面变形、溜坍、掉块、流土"),
    ("路基病害", "路基病害", None, 11, "#2E7D32", "路基沉陷、失稳、水毁"),
    ("桥梁病害", "桥梁病害", None, 12, "#388E3C", "桥台、桥墩、基础受斜坡影响"),
    ("隧道病害", "隧道病害", None, 13, "#1B5E20", "洞口与洞身受斜坡影响"),
    ("防护设施缺损", "防护设施缺损", None, 14, "#558B2F", "护栏、标线、支挡结构缺损"),
    ("评估因子", "评估因子", None, 15, "#546E7A", "地形、岩性、地下水等评价因子"),
    ("危险性分区", "危险性分区", None, 16, "#607D8B", "按距离 / 影响范围圈定危险性"),
    ("综合评估", "综合评估", None, 17, "#78909C", "跨灾害的综合判据"),
    ("水毁", "水毁", None, 18, "#00897B", "洪水冲刷、水毁修复"),
    ("未标注", "未标注", None, 99, "#9E9E9E", "未能自动识别，待人工标注"),
]

LEVEL_FAMILY_SEED: list[tuple] = [
    ("danger", "危险性", None, 1, "#D32F2F", "危险性大 / 中等 / 小"),
    ("dev", "发育程度", None, 2, "#F57C00", "强 / 中等 / 弱发育"),
    ("harm", "危害程度", None, 3, "#C2185B", "危害大 / 中等 / 小"),
    ("stab", "稳定性", None, 4, "#1976D2", "不稳定 / 欠稳定 / 基本稳定 / 稳定"),
    ("safe", "防治安全等级", None, 5, "#7B1FA2", "一级 / 二级 / 三级"),
    ("risk", "风险等级", None, 6, "#455A64", "极高 / 高 / 中 / 低风险"),
    ("tech", "技术状况", None, 7, "#00838F", "一 ~ 五类"),
]

ISSUE_SEED: list[tuple] = [
    ("裂缝", "裂缝", None, 1, "#B71C1C"),
    ("渗水", "渗水 / 地下水", None, 2, "#0277BD"),
    ("掉块落石", "掉块落石", None, 3, "#D84315"),
    ("坡面变形", "坡面变形", None, 4, "#EF6C00"),
    ("冲刷淘蚀", "冲刷淘蚀", None, 5, "#6D4C41"),
    ("防护缺失", "防护缺失 / 老化", None, 6, "#558B2F"),
    ("排水不畅", "排水不畅", None, 7, "#1565C0"),
    ("溜坍", "溜坍", None, 8, "#8D6E63"),
    ("崩塌堆积", "崩塌堆积", None, 9, "#BF360C"),
    ("卸荷裂隙", "卸荷裂隙", None, 10, "#4E342E"),
    ("风化剥落", "风化剥落", None, 11, "#827717"),
    ("地下水", "地下水", None, 12, "#01579B"),
]

MEASURE_SEED: list[tuple] = [
    ("锚固", "锚杆 / 锚索", None, 1, "#4527A0"),
    ("抗滑桩", "抗滑桩", None, 2, "#283593"),
    ("挡土墙", "挡土墙", None, 3, "#5D4037"),
    ("护坡", "护坡（浆砌 / 喷锚）", None, 4, "#2E7D32"),
    ("截排水", "截排水沟", None, 5, "#0277BD"),
    ("清方减载", "清方减载", None, 6, "#F57F17"),
    ("坡面绿化", "坡面绿化", None, 7, "#43A047"),
    ("挂网喷播", "挂网喷播", None, 8, "#7CB342"),
    ("排导槽", "排导槽 / 拦挡坝", None, 9, "#8E24AA"),
    ("监测预警", "监测预警", None, 10, "#00838F"),
    ("支挡结构", "支挡结构", None, 11, "#795548"),
    ("注浆加固", "注浆加固", None, 12, "#37474F"),
]

ROLE_SEED: list[tuple] = [
    ("勘察报告", "勘察报告", None, 1, "#546E7A"),
    ("设计文件", "设计文件", None, 2, "#1565C0"),
    ("评估报告", "评估报告", None, 3, "#6A1B9A"),
    ("监测数据", "监测数据", None, 4, "#00838F"),
    ("巡查记录", "巡查记录", None, 5, "#EF6C00"),
    ("竣工图", "竣工图", None, 6, "#2E7D32"),
]

# (family, raw_value, norm_code, norm_name, rank, note)
LEVEL_MAP_SEED: list[tuple] = [
    # 危险性
    ("危险性", "危险性大", "danger_high", "高", 3, None),
    ("危险性", "危险性较大", "danger_high", "高", 3, None),
    ("危险性", "危险性高", "danger_high", "高", 3, None),
    ("危险性", "危险性中等", "danger_mid", "中", 2, None),
    ("危险性", "危险性中", "danger_mid", "中", 2, None),
    ("危险性", "危险性小", "danger_low", "低", 1, None),
    ("危险性", "危险性较小", "danger_low", "低", 1, None),
    ("危险性", "危险性低", "danger_low", "低", 1, None),
    # 发育程度
    ("发育程度", "强发育", "dev_strong", "强", 3, None),
    ("发育程度", "发育强烈", "dev_strong", "强", 3, None),
    ("发育程度", "发育强", "dev_strong", "强", 3, None),
    ("发育程度", "中等发育", "dev_mid", "中", 2, None),
    ("发育程度", "发育中等", "dev_mid", "中", 2, None),
    ("发育程度", "弱发育", "dev_weak", "弱", 1, None),
    ("发育程度", "发育弱", "dev_weak", "弱", 1, None),
    ("发育程度", "不发育", "dev_weak", "弱", 1, None),
    # 危害程度
    ("危害程度", "危害大", "harm_high", "大", 3, None),
    ("危害程度", "危害较大", "harm_high", "大", 3, None),
    ("危害程度", "危害严重", "harm_high", "大", 3, None),
    ("危害程度", "危害中等", "harm_mid", "中", 2, None),
    ("危害程度", "危害中", "harm_mid", "中", 2, None),
    ("危害程度", "危害小", "harm_low", "小", 1, None),
    ("危害程度", "危害较小", "harm_low", "小", 1, None),
    # 稳定性
    ("稳定性", "不稳定", "stab_unstable", "不稳定", 4, None),
    ("稳定性", "欠稳定", "stab_poor", "欠稳定", 3, None),
    ("稳定性", "基本稳定", "stab_fair", "基本稳定", 2, None),
    ("稳定性", "整体稳定", "stab_fair", "基本稳定", 2, None),
    ("稳定性", "稳定", "stab_stable", "稳定", 1, None),
    # 防治安全等级
    ("防治安全等级", "一级", "safe_1", "一级", 3, None),
    ("防治安全等级", "二级", "safe_2", "二级", 2, None),
    ("防治安全等级", "三级", "safe_3", "三级", 1, None),
    ("防治安全等级", "Ⅰ级", "safe_1", "一级", 3, "罗马数字写法"),
    ("防治安全等级", "Ⅱ级", "safe_2", "二级", 2, "罗马数字写法"),
    ("防治安全等级", "Ⅲ级", "safe_3", "三级", 1, "罗马数字写法"),
    # 风险等级
    ("风险等级", "极高风险", "risk_extreme", "极高", 4, None),
    ("风险等级", "高风险", "risk_high", "高", 3, None),
    ("风险等级", "风险高", "risk_high", "高", 3, None),
    ("风险等级", "较高风险", "risk_high", "高", 3, None),
    ("风险等级", "中等风险", "risk_mid", "中", 2, None),
    ("风险等级", "中风险", "risk_mid", "中", 2, None),
    ("风险等级", "风险中等", "risk_mid", "中", 2, None),
    ("风险等级", "低风险", "risk_low", "低", 1, None),
    ("风险等级", "风险低", "risk_low", "低", 1, None),
    # 技术状况
    ("技术状况", "一类", "tech_1", "一类", 5, None),
    ("技术状况", "二类", "tech_2", "二类", 4, None),
    ("技术状况", "三类", "tech_3", "三类", 3, None),
    ("技术状况", "四类", "tech_4", "四类", 2, None),
    ("技术状况", "五类", "tech_5", "五类", 1, None),
]


# =====================================================================
# 二、迁移：建表 / 补列 / 种子 / SQL 视图
# =====================================================================

_RULE_LIB_COLUMNS = [
    ("file_meta_id", "INTEGER"),
    ("hazard_type", "VARCHAR(32)"),
    ("hazard_code", "VARCHAR(64)"),
    ("level_family", "VARCHAR(32)"),
    ("level_raw", "VARCHAR(128)"),
    ("level_norm", "VARCHAR(32)"),
    ("level_rank", "INTEGER"),
    ("confidence", "FLOAT"),
]

_OUTLINE_NODE_COLUMNS = [
    ("node_type", "VARCHAR(32)"),
    ("slope_id", "INTEGER"),
    ("confidence", "FLOAT"),
    ("is_virtual", "INTEGER DEFAULT 0"),
]


def _seed_dict(conn) -> int:
    """字典按 (tag_type, code) 幂等写入；已有行只更新展示字段，保留 id。"""
    seeds: list[tuple[str, list[tuple]]] = [
        ("hazard", HAZARD_SEED),
        ("level_family", LEVEL_FAMILY_SEED),
        ("issue", ISSUE_SEED),
        ("measure", MEASURE_SEED),
        ("role", ROLE_SEED),
    ]
    sql = text(
        "INSERT INTO dict_tag (tag_type, code, name, parent_code, sort, color, description) "
        "VALUES (:t, :c, :n, :p, :s, :col, :d) "
        "ON CONFLICT(tag_type, code) DO UPDATE SET name=excluded.name, "
        "parent_code=excluded.parent_code, sort=excluded.sort, color=excluded.color, "
        "description=excluded.description"
    )
    n = 0
    for tag_type, rows in seeds:
        for row in rows:
            code, name, parent, sort, color = row[:5]
            desc = row[5] if len(row) > 5 else None
            conn.execute(
                sql,
                {"t": tag_type, "c": code, "n": name, "p": parent, "s": sort, "col": color, "d": desc},
            )
            n += 1
    return n


def _seed_level_map(conn) -> int:
    sql = text(
        "INSERT INTO level_map (family, raw_value, norm_code, norm_name, rank, note) "
        "VALUES (:f, :r, :nc, :nn, :rk, :note) "
        "ON CONFLICT(family, raw_value) DO UPDATE SET norm_code=excluded.norm_code, "
        "norm_name=excluded.norm_name, rank=excluded.rank"
    )
    for family, raw, norm_code, norm_name, rank, note in LEVEL_MAP_SEED:
        conn.execute(
            sql,
            {"f": family, "r": raw, "nc": norm_code, "nn": norm_name, "rk": rank, "note": note},
        )
    return len(LEVEL_MAP_SEED)


_SQL_VIEWS: list[tuple[str, str]] = [
    (
        "v_rule_item",
        """
        SELECT r.id AS id,
               r.rule_code AS code,
               r.rule_text AS text,
               r.source_spec AS source,
               r.clause_no AS clause,
               r.file_meta_id AS file_meta_id,
               COALESCE(r.hazard_type, '未标注') AS hazard,
               COALESCE(r.hazard_code, '未标注') AS hazard_code,
               COALESCE(hz.color, '#9E9E9E') AS hazard_color,
               COALESCE(r.level_raw, '') AS level_raw,
               COALESCE(r.level_norm, '') AS norm,
               COALESCE(lm.norm_name, '未分级') AS norm_name,
               COALESCE(r.level_rank, 0) AS rank,
               COALESCE(r.level_family, '') AS family,
               COALESCE(fc.color, '#9E9E9E') AS level_color,
               COALESCE(r.confidence, 0) AS confidence,
               r.risk_level AS risk_level_raw,
               r.condition_json AS condition_json
        FROM rule_lib r
        LEFT JOIN dict_tag hz ON hz.tag_type = 'hazard' AND hz.code = r.hazard_code
        LEFT JOIN (
            SELECT norm_code, MAX(norm_name) AS norm_name
            FROM level_map GROUP BY norm_code
        ) lm ON lm.norm_code = r.level_norm
        LEFT JOIN dict_tag fc ON fc.tag_type = 'level_family' AND fc.name = r.level_family
        WHERE r.status = 'active'
        """,
    ),
    (
        "v_rule_by_hazard",
        """
        SELECT h.code AS code, h.name AS name, COALESCE(h.parent_code, '') AS parent,
               h.sort AS sort, h.color AS color, COUNT(r.id) AS cnt
        FROM dict_tag h
        LEFT JOIN v_rule_item r ON r.hazard_code = h.code
        WHERE h.tag_type = 'hazard'
        GROUP BY h.code, h.name, h.parent_code, h.sort, h.color
        """,
    ),
    (
        "v_rule_by_level",
        """
        SELECT lm.family AS family, lm.norm_code AS norm, lm.norm_name AS name,
               lm.rank AS rank, COUNT(DISTINCT rt.rule_id) AS cnt
        FROM rule_tag rt
        JOIN (
            SELECT norm_code, MIN(family) AS family, MAX(norm_name) AS norm_name, MAX(rank) AS rank
            FROM level_map GROUP BY norm_code
        ) lm ON lm.norm_code = rt.tag_code
        JOIN rule_lib r ON r.id = rt.rule_id AND r.status = 'active'
        WHERE rt.tag_type = 'level'
        GROUP BY lm.family, lm.norm_code, lm.norm_name, lm.rank
        """,
    ),
    (
        "v_rule_matrix",
        """
        SELECT r.hazard_code AS hazard, COALESCE(r.hazard_type, '未标注') AS hazard_name,
               lm.family AS family, lm.norm_code AS norm, lm.rank AS rank, COUNT(*) AS cnt
        FROM rule_tag rt
        JOIN rule_lib r ON r.id = rt.rule_id AND r.status = 'active'
        JOIN (
            SELECT norm_code, MIN(family) AS family, MAX(rank) AS rank
            FROM level_map GROUP BY norm_code
        ) lm ON lm.norm_code = rt.tag_code
        WHERE rt.tag_type = 'level'
        GROUP BY r.hazard_code, r.hazard_type, lm.family, lm.norm_code, lm.rank
        """,
    ),
    (
        "v_rule_clause",
        """
        SELECT id, code, text, source, clause, hazard, hazard_code, level_raw, norm, rank
        FROM v_rule_item
        WHERE clause IS NOT NULL AND clause <> ''
        """,
    ),
    (
        "v_rule_quality",
        """
        SELECT r.id AS id, r.rule_code AS code, r.rule_text AS text,
               r.source_spec AS source, COALESCE(r.clause_no, '') AS clause,
               CASE WHEN r.hazard_code IS NULL OR r.hazard_code = '未标注' THEN 1 ELSE 0 END AS miss_hazard,
               CASE WHEN r.level_norm IS NULL OR r.level_norm = '' THEN 1 ELSE 0 END AS miss_level,
               CASE WHEN r.condition_json IS NULL OR r.condition_json IN ('', '{}', 'null') THEN 1 ELSE 0 END AS miss_cond,
               CASE WHEN r.clause_no IS NULL OR r.clause_no = '' THEN 1 ELSE 0 END AS miss_clause
        FROM rule_lib r
        WHERE r.status = 'active'
        """,
    ),
    (
        "v_doc_file",
        """
        SELECT f.id AS id, f.file_name AS name, f.library AS library,
               COALESCE((SELECT ct.tag_code FROM chunk_tag ct
                         JOIN doc_chunk dc ON dc.id = ct.chunk_id
                         WHERE dc.file_meta_id = f.id AND ct.tag_type = 'role'
                         LIMIT 1), '其他') AS role,
               (SELECT COUNT(*) FROM doc_chunk dc WHERE dc.file_meta_id = f.id) AS chunks,
               (SELECT COUNT(*) FROM slope s WHERE s.file_meta_id = f.id) AS slopes,
               (SELECT COUNT(*) FROM chunk_tag ct JOIN doc_chunk dc ON dc.id = ct.chunk_id
                 WHERE dc.file_meta_id = f.id AND ct.tag_type = 'issue') AS issue_tags,
               (SELECT COUNT(*) FROM chunk_tag ct JOIN doc_chunk dc ON dc.id = ct.chunk_id
                 WHERE dc.file_meta_id = f.id AND ct.tag_type = 'measure') AS measure_tags,
               f.upload_time AS upload_time
        FROM file_meta f
        WHERE f.library = 'doc'
        """,
    ),
    (
        "v_doc_slope",
        """
        SELECT s.id AS id, s.file_meta_id AS file_id, f.file_name AS file_name,
               s.code AS code, s.name AS name, s.route AS route, s.station AS station,
               COALESCE(s.hazard_type, '未分类') AS hazard,
               COALESCE(hz.color, '#9E9E9E') AS hazard_color,
               COALESCE(s.summary, '') AS summary,
               COALESCE(s.basic_info, '') AS basic_info,
               COALESCE(s.damage_features, '') AS damage_features,
               COALESCE(s.cause_mechanism, '') AS cause_mechanism,
               COALESCE(s.stability, '') AS stability,
               COALESCE(s.risk_type, s.hazard_type, '') AS risk_type,
               COALESCE(s.risk_level_norm, '') AS risk_level_norm,
               (SELECT COUNT(*) FROM slope_source ss WHERE ss.slope_id = s.id) AS sources
        FROM slope s
        JOIN file_meta f ON f.id = s.file_meta_id
        LEFT JOIN dict_tag hz ON hz.tag_type = 'hazard' AND hz.code = s.hazard_type
        WHERE s.status = 'active'
        """,
    ),
    (
        "v_doc_issue",
        """
        SELECT ct.tag_code AS code, COALESCE(dt.name, ct.tag_code) AS name,
               COALESCE(dt.color, '#78909C') AS color,
               COUNT(*) AS cnt, COUNT(DISTINCT dc.file_meta_id) AS files
        FROM chunk_tag ct
        JOIN doc_chunk dc ON dc.id = ct.chunk_id
        LEFT JOIN dict_tag dt ON dt.tag_type = 'issue' AND dt.code = ct.tag_code
        WHERE ct.tag_type = 'issue'
        GROUP BY ct.tag_code, dt.name, dt.color
        """,
    ),
    (
        "v_doc_measure",
        """
        SELECT ct.tag_code AS code, COALESCE(dt.name, ct.tag_code) AS name,
               COALESCE(dt.color, '#4527A0') AS color,
               COUNT(*) AS cnt, COUNT(DISTINCT dc.file_meta_id) AS files
        FROM chunk_tag ct
        JOIN doc_chunk dc ON dc.id = ct.chunk_id
        LEFT JOIN dict_tag dt ON dt.tag_type = 'measure' AND dt.code = ct.tag_code
        WHERE ct.tag_type = 'measure'
        GROUP BY ct.tag_code, dt.name, dt.color
        """,
    ),
    (
        "v_other_rule",
        """
        SELECT o.id AS id, o.title AS title, COALESCE(o.text_type, '其他') AS text_type,
               COALESCE(o.applicable_object, '') AS applicable_object,
               COALESCE(o.source_spec, '') AS source_spec, COALESCE(o.conclusion, '') AS conclusion,
               COALESCE(o.content, '') AS content, o.file_id AS file_id,
               COALESCE(f.file_name, '') AS file_name
        FROM other_rule o
        LEFT JOIN file_meta f ON f.id = o.file_id
        WHERE o.status = 'active'
        """,
    ),

    (
        "v_doc_survey",
        """
        SELECT f.id AS file_id, f.file_name AS title,
               COALESCE((SELECT ct.tag_code FROM doc_chunk c JOIN chunk_tag ct ON ct.chunk_id = c.id WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1), '') AS role,
               COALESCE(f.pages, (SELECT MAX(COALESCE(c2.page_end, c2.page)) FROM doc_chunk c2 WHERE c2.file_meta_id = f.id), 0) AS pages,
               (SELECT COUNT(*) FROM doc_chunk c WHERE c.file_meta_id = f.id) AS chunks,
               (SELECT COUNT(*) FROM slope sl WHERE sl.file_meta_id = f.id AND sl.status = 'active') AS slopes,
               COALESCE(f.summary, '') AS summary
        FROM file_meta f
        WHERE f.library = 'doc' AND f.status = 'published'
          AND (COALESCE((SELECT ct.tag_code FROM doc_chunk c JOIN chunk_tag ct ON ct.chunk_id = c.id WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1), '') = '勘察报告' OR f.file_name LIKE '%勘察%' OR lower(f.file_name) LIKE '%kancha%')
        """,
    ),
    (
        "v_doc_design",
        """
        SELECT f.id AS file_id, f.file_name AS title,
               COALESCE((SELECT ct.tag_code FROM doc_chunk c JOIN chunk_tag ct ON ct.chunk_id = c.id WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1), '') AS role,
               COALESCE(f.pages, (SELECT MAX(COALESCE(c2.page_end, c2.page)) FROM doc_chunk c2 WHERE c2.file_meta_id = f.id), 0) AS pages,
               (SELECT COUNT(*) FROM doc_chunk c WHERE c.file_meta_id = f.id) AS chunks,
               (SELECT COUNT(*) FROM slope sl WHERE sl.file_meta_id = f.id AND sl.status = 'active') AS slopes,
               COALESCE(f.summary, '') AS summary
        FROM file_meta f
        WHERE f.library = 'doc' AND f.status = 'published'
          AND (COALESCE((SELECT ct.tag_code FROM doc_chunk c JOIN chunk_tag ct ON ct.chunk_id = c.id WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1), '') IN ('设计文件', '设计文档') OR f.file_name LIKE '%设计%')
        """,
    ),
    (
        "v_doc_investigate",
        """
        SELECT f.id AS file_id, f.file_name AS title,
               COALESCE((SELECT ct.tag_code FROM doc_chunk c JOIN chunk_tag ct ON ct.chunk_id = c.id WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1), '') AS role,
               COALESCE(f.pages, (SELECT MAX(COALESCE(c2.page_end, c2.page)) FROM doc_chunk c2 WHERE c2.file_meta_id = f.id), 0) AS pages,
               (SELECT COUNT(*) FROM doc_chunk c WHERE c.file_meta_id = f.id) AS chunks,
               (SELECT COUNT(*) FROM slope sl WHERE sl.file_meta_id = f.id AND sl.status = 'active') AS slopes,
               COALESCE(f.summary, '') AS summary
        FROM file_meta f
        WHERE f.library = 'doc' AND f.status = 'published'
          AND (COALESCE((SELECT ct.tag_code FROM doc_chunk c JOIN chunk_tag ct ON ct.chunk_id = c.id WHERE c.file_meta_id = f.id AND ct.tag_type = 'role' LIMIT 1), '') IN ('调查报告', '评估报告') OR f.file_name LIKE '%调查%' OR f.file_name LIKE '%评估%')
        """,
    ),
    (
        "v_info_item",
        """
        SELECT i.id AS id, i.title AS title, COALESCE(i.info_type, '其他') AS info_type,
               COALESCE(i.source_org, '') AS source_org, COALESCE(i.info_date, '') AS info_date,
               COALESCE(i.summary, '') AS summary, i.file_id AS file_id,
               COALESCE(f.file_name, '') AS file_name
        FROM info_item i
        LEFT JOIN file_meta f ON f.id = i.file_id
        WHERE i.status = 'active'
        """,
    ),
    (
        "v_doc_route",
        """
        SELECT s.route AS route, COUNT(*) AS slopes,
               COUNT(DISTINCT s.file_meta_id) AS files,
               COUNT(DISTINCT s.hazard_type) AS hazards,
               SUM(CASE WHEN s.risk_level_norm IN ('高', '中') THEN 1 ELSE 0 END) AS risk_slopes
        FROM slope s
        WHERE s.status = 'active'
        GROUP BY s.route
        """,
    ),
]


def _seed_view_meta(conn) -> int:
    """把代码里的视图注册表种进 view_meta；已存在则不动，保证数据库可改。"""
    sql = text(
        "INSERT INTO view_meta (id, library, title, icon, render, description, sort, enabled, spec_json, updated_at) "
        "VALUES (:id, :lib, :title, :icon, :render, :desc, :sort, 1, :spec, CURRENT_TIMESTAMP) "
        "ON CONFLICT(id) DO UPDATE SET library=excluded.library, title=excluded.title, "
        "icon=excluded.icon, render=excluded.render, description=excluded.description, "
        "sort=excluded.sort, spec_json=excluded.spec_json"
    )
    n = 0
    for idx, (vid, spec) in enumerate(VIEW_REGISTRY.items()):
        payload = {
            "columns": spec.get("columns", []),
            "filters": spec.get("filters", []),
            "pending": spec.get("pending"),
        }
        conn.execute(sql, {
            "id": vid,
            "lib": spec["library"],
            "title": spec["title"],
            "icon": spec.get("icon"),
            "render": spec.get("render", "table"),
            "desc": spec.get("description"),
            "sort": idx,
            "spec": json.dumps(payload, ensure_ascii=False),
        })
        n += 1
    return n


_VIEW_FLAGS = {
    # 规则库：三标准页 + 质量，其余分析视图折叠
    "rule_gb": 1, "rule_jtg": 1, "rule_team": 1, "rule_all": 1, "rule_quality": 1,
    "rule_item": 0, "rule_hazard": 0, "rule_level": 0, "rule_matrix": 0,
    "rule_clause": 0, "rule_tagged": 0,
    # 档案库：边坡清单、路线风险；资料文件/病害/措施/关系图谱由资料页承接
    "doc_slope": 1, "doc_route": 1, "doc_survey": 1, "doc_design": 1, "doc_investigate": 1,
    "doc_file": 0, "doc_issue": 1, "doc_measure": 1, "doc_rel": 1, "info_item": 1, "other_rule": 1,
}


def _apply_view_flags(conn) -> None:
    for vid, enabled in _VIEW_FLAGS.items():
        conn.execute(
            text("UPDATE view_meta SET enabled = :e WHERE id = :id"),
            {"e": enabled, "id": vid},
        )


def migrate(engine) -> dict:
    """v5: only seed view metadata; old SQL views and annotations are removed."""
    from db.models import ViewMeta

    summary = {"view_meta": 0}
    with engine.begin() as conn:
        ViewMeta.__table__.create(conn, checkfirst=True)
        summary["view_meta"] = _seed_view_meta(conn)
        _apply_view_flags(conn)
    return summary


# =====================================================================
# 三、自动标注：规则 → 灾害 / 多族等级（确定性，可重复执行）
# =====================================================================

# (family, norm_code, norm_name, rank, 正则) —— 命中码值里的英文 slug
# 注意边界：slug 必须出现在词首或下划线后，避免 flow_risk 被当成 low_risk。
_CODE_LEVEL_RULES: list[tuple[tuple[str, str, str, int], re.Pattern]] = [
    (("危险性", "danger_high", "高", 3), re.compile(r"(?:^|_)(?:high_risk|risk_high|risk_level_high|risk_level_large|hazard_high)")),
    (("危险性", "danger_mid", "中", 2), re.compile(r"(?:^|_)(?:medium_risk|risk_level_medium|hazard_medium)")),
    (("危险性", "danger_low", "低", 1), re.compile(r"(?:^|_)(?:low_risk|risk_level_low|hazard_low)")),
    # 稳定性（先具体后笼统）
    (("稳定性", "stab_poor", "欠稳定", 3), re.compile(r"(?:^|_)slope_stability_unstable_moderate")),
    (("稳定性", "stab_unstable", "不稳定", 4), re.compile(r"(?:^|_)slope_stability_unstable")),
    (("稳定性", "stab_stable", "稳定", 1), re.compile(r"(?:^|_)slope_stability_stable")),
    # 土 / 岩质不稳定斜坡：坡高分档决定危险性
    (("危险性", "danger_high", "高", 3), re.compile(r"(?:^|_)unstable_slope_(?:soil|rock)_high")),
    (("危险性", "danger_low", "低", 1), re.compile(r"(?:^|_)unstable_slope_(?:soil|rock)_low")),
    # 发育程度
    (("发育程度", "dev_strong", "强", 3), re.compile(r"(?:^|_)(?:development_strong|intensity_strong|strong_development|unstable_slope_rock_strong)")),
    (("发育程度", "dev_mid", "中", 2), re.compile(r"(?:^|_)(?:development_moderate|intensity_moderate|moderate_development|unstable_slope_rock_medium)")),
    (("发育程度", "dev_weak", "弱", 1), re.compile(r"(?:^|_)(?:development_weak|intensity_weak|weak_development|low_development|unstable_slope_rock_weak)")),
    # 危害程度
    (("危害程度", "harm_high", "大", 3), re.compile(r"(?:^|_)(?:consequence_severe|hazard_degree_large|severe_traffic|damage_severe|severe_impact)")),
    (("危害程度", "harm_mid", "中", 2), re.compile(r"(?:^|_)(?:consequence_moderate|hazard_degree_medium)")),
    (("危害程度", "harm_low", "小", 1), re.compile(r"(?:^|_)(?:consequence_minor|hazard_degree_small)")),
]

# (family, norm_code, norm_name, rank, 正则) —— 命中中文原文
_TEXT_LEVEL_RULES: list[tuple[tuple[str, str, str, int], re.Pattern]] = [
    (("稳定性", "stab_unstable", "不稳定", 4), re.compile(r"不稳定(?!性)")),
    (("稳定性", "stab_poor", "欠稳定", 3), re.compile(r"欠稳定(?!性)")),
    (("稳定性", "stab_fair", "基本稳定", 2), re.compile(r"基本稳定(?!性)|整体稳定(?!性)")),
    (("稳定性", "stab_stable", "稳定", 1), re.compile(r"稳定(?!性)")),
    (("危险性", "danger_high", "高", 3), re.compile(r"危险性(?:较)?大|危险性高")),
    (("危险性", "danger_mid", "中", 2), re.compile(r"危险性中等|危险性中")),
    (("危险性", "danger_low", "低", 1), re.compile(r"危险性(?:较)?小|危险性低")),
    (("发育程度", "dev_strong", "强", 3), re.compile(r"发育强烈|强发育")),
    (("发育程度", "dev_mid", "中", 2), re.compile(r"中等发育|发育中等")),
    (("发育程度", "dev_weak", "弱", 1), re.compile(r"弱发育|不发育|发育微弱")),
    (("危害程度", "harm_high", "大", 3), re.compile(r"危害(?:性)?(?:较)?大|危害严重|重度")),
    (("危害程度", "harm_mid", "中", 2), re.compile(r"危害(?:性)?中等|危害(?:性)?中")),
    (("危害程度", "harm_low", "小", 1), re.compile(r"危害(?:性)?(?:较)?小")),
    (("风险等级", "risk_extreme", "极高", 4), re.compile(r"极高风险")),
    (("风险等级", "risk_high", "高", 3), re.compile(r"高风险|风险高|较高风险")),
    (("风险等级", "risk_mid", "中", 2), re.compile(r"中等风险|中风险|风险中等")),
    (("风险等级", "risk_low", "低", 1), re.compile(r"低风险|风险低")),
    (("防治安全等级", "safe_1", "一级", 3), re.compile(r"一级")),
    (("防治安全等级", "safe_2", "二级", 2), re.compile(r"二级")),
    (("防治安全等级", "safe_3", "三级", 1), re.compile(r"三级")),
    (("技术状况", "tech_1", "一类", 5), re.compile(r"技术状况[为是]?一类")),
    (("技术状况", "tech_2", "二类", 4), re.compile(r"技术状况[为是]?二类")),
    (("技术状况", "tech_3", "三类", 3), re.compile(r"技术状况[为是]?三类")),
    (("技术状况", "tech_4", "四类", 2), re.compile(r"技术状况[为是]?四类")),
    (("技术状况", "tech_5", "五类", 1), re.compile(r"技术状况[为是]?五类")),
]

_ORIGIN_PRIORITY = {"code": 1, "text": 2, "risk_level": 3}

# rule_code → 灾害类型（按顺序首个命中生效）
_HAZARD_CODE_RULES: list[tuple[str, re.Pattern]] = [
    ("崩塌", re.compile(r"rockfall|rock_fall|falling_rock")),
    ("边坡变形", re.compile(r"collapse")),
    ("岩溶塌陷", re.compile(r"karst")),
    ("采空塌陷", re.compile(r"mining_subsidence")),
    ("地面沉降", re.compile(r"subsidence")),
    ("地裂缝", re.compile(r"fissure")),
    ("泥石流", re.compile(r"debris_flow|mudflow")),
    ("水毁", re.compile(r"water_damage|flood_damage|washout|scour")),
    ("滑坡", re.compile(r"slide")),
    ("评估因子", re.compile(r"terrain")),
    ("综合评估", re.compile(r"geo_hazard_intensity|hazard_consequence|hazard_degree|hazard_risk|risk_level")),
    ("滑坡", re.compile(r"unstable_slope")),
    ("边坡变形", re.compile(r"slope_stability|slope_rock|slope_height|slope_weak|slope_medium|slope_strong|slope_development")),
    ("防护设施缺损", re.compile(r"guardrail|delineator|pavement|substructure|anti_collision")),
    ("桥梁病害", re.compile(r"bridge")),
    ("隧道病害", re.compile(r"tunnel")),
    ("路基病害", re.compile(r"embankment|subgrade")),
    ("危险性分区", re.compile(r"hazard_zone|hazard_location|adjacent|outside|inside|near_|urban_plan|pipeline|valve|position|influence_zone|zone")),
    ("综合评估", re.compile(r"hazard")),
]

# 文本兜底与副标签扫描
_HAZARD_TEXT_RULES: list[tuple[str, re.Pattern]] = [
    ("滑坡", re.compile(r"滑坡|滑体|滑面")),
    ("崩塌", re.compile(r"崩塌|危岩|落石")),
    ("泥石流", re.compile(r"泥石流|水石流|泥流")),
    ("水毁", re.compile(r"水毁|冲毁|冲垮|冲断")),
    ("岩溶塌陷", re.compile(r"岩溶|喀斯特")),
    ("采空塌陷", re.compile(r"采空")),
    ("地面沉降", re.compile(r"地面沉降")),
    ("地裂缝", re.compile(r"地裂缝")),
    ("边坡变形", re.compile(r"边坡|坍塌|溜坍|掉块|流土|变形")),
    ("路基病害", re.compile(r"路基")),
    ("桥梁病害", re.compile(r"桥梁|桥台|桥墩")),
    ("隧道病害", re.compile(r"隧道|洞口")),
    ("防护设施缺损", re.compile(r"护栏|标线|标志|防护设施|防撞")),
]


def _load_level_map(sess: OrmSession) -> dict:
    """返回 {'exact': {(family, raw): row}, 'by_family': {family: [rows 长到短]}}。"""
    rows = sess.execute(
        text(
            "SELECT family, raw_value, norm_code, norm_name, rank FROM level_map "
            "ORDER BY length(raw_value) DESC, rank DESC"
        )
    ).mappings().all()
    exact = {}
    by_family: dict[str, list[dict]] = {}
    for r in rows:
        exact[(r["family"], r["raw_value"])] = dict(r)
        by_family.setdefault(r["family"], []).append(dict(r))
    return {"exact": exact, "by_family": by_family}


_GENERIC_HAZARDS = {"危险性分区", "综合评估", "评估因子"}


def _classify_hazard(code: str, text: str) -> tuple[str, float, str]:
    """返回 (灾害名, 置信度, 来源)。规则号优先，泛类目再由正文收敛到具体灾害。"""
    c = code or ""
    primary, conf, origin = "未标注", 0.0, "none"
    for name, rx in _HAZARD_CODE_RULES:
        if rx.search(c):
            primary, conf, origin = name, 1.0, "code"
            break
    t = text or ""
    text_hit = None
    for name, rx in _HAZARD_TEXT_RULES:
        if name not in _GENERIC_HAZARDS and rx.search(t):
            text_hit = name
            break
    if text_hit and (primary == "未标注" or primary in _GENERIC_HAZARDS):
        return text_hit, 0.7, "text"
    return primary, conf, origin


def _level_candidates(sess: OrmSession, level_index: dict, code: str, text: str, risk_raw: str) -> list[dict]:
    out: list[dict] = []
    c = code or ""
    t = text or ""
    # 1) rule_code 内的等级 slug（码值是英文串，不作为“原文等级”）
    for (family, norm, name, rank), rx in _CODE_LEVEL_RULES:
        if c and rx.search(c):
            out.append(
                {"score": 2, "origin": "code", "family": family, "norm": norm, "name": name,
                 "rank": rank, "raw": None}
            )
    # 2) risk_level 字段精确匹配
    raw = (risk_raw or "").strip()
    if raw:
        hit = None
        for _family, rows in level_index["by_family"].items():
            for r in rows:
                if r["raw_value"] == raw:
                    hit = r
                    break
            if hit:
                break
        if hit:
            out.append(
                {"score": 2, "origin": "risk_level", "family": hit["family"], "norm": hit["norm_code"],
                 "name": hit["norm_name"], "rank": hit["rank"], "raw": raw}
            )
    # 3) 正文内出现等级表述（同族取最长 / 级别最高）
    for family, rows in level_index["by_family"].items():
        matched = [(r["raw_value"], r) for r in rows if r["raw_value"] and r["raw_value"] in t]
        if matched:
            matched.sort(key=lambda x: (len(x[0]), x[1].get("rank") or 0), reverse=True)
            raw_v, r = matched[0]
            out.append(
                {"score": 3, "origin": "text", "family": family, "norm": r["norm_code"],
                 "name": r["norm_name"], "rank": r["rank"], "raw": raw_v}
            )
    return out


def _pick_levels(candidates: list[dict]) -> tuple[dict | None, list[dict]]:
    """每族取最优候选；总分最高且来源最可信者为主族，其余为副族。

    同分时不比 rank（跨族不可比），靠候选插入顺序（等级族既定顺序）稳定取先，
    即「危险性」优先于「发育程度」等，保证主族可预期。
    """
    best: dict[str, dict] = {}
    for cand in candidates:
        cur = best.get(cand["family"])
        key = (cand["score"], _ORIGIN_PRIORITY.get(cand["origin"], 0), cand.get("rank") or 0)
        if cur is None or key > (
            cur["score"], _ORIGIN_PRIORITY.get(cur["origin"], 0), cur.get("rank") or 0
        ):
            best[cand["family"]] = cand
    if not best:
        return None, []
    ordered = sorted(
        best.values(),
        key=lambda c: (c["score"], _ORIGIN_PRIORITY.get(c["origin"], 0)),
        reverse=True,
    )
    primary, secondaries = ordered[0], ordered[1:]
    return primary, secondaries


def classify_rule(sess: OrmSession, rule, level_index: dict | None = None) -> dict:
    """对单条规则做确定性标注：写 rule_lib 归一列 + 重建该规则的 auto 标签。

    可重复调用（每次先删 auto 标签再写），供新增 / 导入 / 回填共用。
    """
    idx = level_index or _load_level_map(sess)
    code = rule.rule_code or ""
    body = rule.rule_text or ""

    hazard, h_conf, h_origin = _classify_hazard(code, body)
    primary, secondaries = _pick_levels(
        _level_candidates(sess, idx, code, body, rule.risk_level or "")
    )

    rule.hazard_type = hazard
    rule.hazard_code = hazard
    if primary:
        raw = primary.get("raw")
        if not raw:  # 由规则号推断时，用 risk_level 原文补“原文等级”（同族才用）
            cand = idx["exact"].get((primary["family"], (rule.risk_level or "").strip()))
            raw = cand["raw_value"] if cand else None
        rule.level_family = primary["family"]
        rule.level_raw = raw
        rule.level_norm = primary["norm"]
        rule.level_rank = primary["rank"]
        rule.confidence = round(primary["score"] / 3.0, 2)
    else:
        rule.level_family = None
        rule.level_raw = None
        rule.level_norm = None
        rule.level_rank = None
        rule.confidence = 0.0 if hazard == "未标注" else 0.5

    # 重建标签（只清 source='auto'，人工标注保留）
    sess.execute(
        text("DELETE FROM rule_tag WHERE rule_id = :rid AND tag_type IN ('hazard','level') AND source = 'auto'"),
        {"rid": rule.id},
    )
    tags = [(rule.id, "hazard", hazard, h_conf, "auto")]
    # 正文里出现的其它灾害 → 副灾害标签
    seen = {hazard}
    for name, rx in _HAZARD_TEXT_RULES:
        if name in seen or name == "未标注":
            continue
        if rx.search(body):
            seen.add(name)
            tags.append((rule.id, "hazard", name, 0.6, "auto"))
    if primary:
        tags.append((rule.id, "level", primary["norm"], 1.0, "auto"))
        for sec in secondaries:
            tags.append((rule.id, "level", sec["norm"], 0.8, "auto"))
    sess.execute(
        text(
            "INSERT OR IGNORE INTO rule_tag (rule_id, tag_type, tag_code, confidence, source, created_at) "
            "VALUES (:rid, :tt, :tc, :conf, :src, CURRENT_TIMESTAMP)"
        ),
        [{"rid": t[0], "tt": t[1], "tc": t[2], "conf": float(t[3]), "src": t[4]} for t in tags],
    )
    return {
        "rule_id": rule.id,
        "hazard": hazard,
        "level_family": rule.level_family,
        "level_raw": rule.level_raw,
        "level_norm": rule.level_norm,
        "tags": len(tags),
    }


def backfill_rules(sess: OrmSession) -> dict:
    """对全部启用规则重跑自动标注（启动时幂等执行一次，也可由接口触发）。"""
    from db.models import RuleLib

    rules = list(sess.query(RuleLib).filter(RuleLib.status == "active").all())
    idx = _load_level_map(sess)
    stats = {"rules": 0, "with_level": 0, "with_hazard": 0, "unlabeled": 0}
    for rule in rules:
        info = classify_rule(sess, rule, idx)
        stats["rules"] += 1
        if info["level_norm"]:
            stats["with_level"] += 1
        if info["hazard"] and info["hazard"] != "未标注":
            stats["with_hazard"] += 1
        if info["hazard"] == "未标注" and not info["level_norm"]:
            stats["unlabeled"] += 1
    sess.commit()
    return stats


# =====================================================================
# 四、查询：视图注册表 + 各视图查询
# =====================================================================

_ITEM_COLUMNS = [
    {"key": "id", "label": "ID", "type": "int", "width": 52},
    {"key": "code", "label": "规则号", "type": "text", "width": 160},
    {"key": "text", "label": "规则内容", "type": "longtext"},
    {"key": "hazard", "label": "灾害类型", "type": "chip", "color": "hazard_color", "filter": "hazard"},
    {"key": "level_raw", "label": "原文等级", "type": "text", "width": 92},
    {"key": "norm_name", "label": "归一等级", "type": "chip", "color": "level_color", "filter": "norm"},
    {"key": "rank", "label": "级别", "type": "int", "width": 52},
    {"key": "clause", "label": "条款", "type": "text", "width": 96},
    {"key": "source", "label": "出处", "type": "text", "width": 200},
]

_ITEM_FILTERS = [
    {"key": "q", "label": "搜索", "type": "text", "placeholder": "规则号 / 内容 / 出处"},
    {"key": "hazard", "label": "灾害类型", "type": "select"},
    {"key": "family", "label": "等级族", "type": "select"},
    {"key": "norm", "label": "归一等级", "type": "select"},
    {"key": "source", "label": "出处", "type": "select"},
]


def _item_row(r) -> dict:
    return {
        "id": r["id"],
        "code": r["code"],
        "text": r["text"],
        "source": r["source"] or "",
        "clause": r["clause"] or "",
        "hazard": r["hazard"],
        "hazard_code": r["hazard_code"],
        "hazard_color": r["hazard_color"],
        "level_raw": r["level_raw"] or "",
        "norm": r["norm"],
        "norm_name": r["norm_name"],
        "family": r["family"] or "",
        "rank": r["rank"],
        "level_color": r["level_color"],
        "confidence": r["confidence"],
        "risk_level_raw": r["risk_level_raw"] or "",
        "condition_json": r["condition_json"] or "",
    }


def _distinct(sess: OrmSession, column: str) -> list[str]:
    rows = sess.execute(
        text(f"SELECT DISTINCT {column} FROM v_rule_item WHERE {column} IS NOT NULL AND {column} <> '' ORDER BY {column}")
    ).all()
    return [r[0] for r in rows]


def _filters_payload(sess: OrmSession) -> list[dict]:
    hazards = []
    try:
        for r in _v5_slope_rows(sess, published_only=False) or []:
            h = (r.get("hazard") or "").strip()
            if h and h not in hazards:
                hazards.append(h)
    except Exception:  # noqa: BLE001
        hazards = []
    filters = []
    for f in _ITEM_FILTERS:
        item = dict(f)
        if f["key"] == "hazard":
            item["options"] = [{"value": h, "label": h, "color": ""} for h in hazards]
        elif f["key"] in ("family", "norm", "source"):
            item["options"] = []
        filters.append(item)
    return filters


def _where_items(params: dict) -> tuple[str, dict]:
    clauses: list[str] = []
    args: dict = {}
    q = (params.get("q") or "").strip()
    if q:
        clauses.append("(code LIKE :q OR text LIKE :q OR source LIKE :q)")
        args["q"] = "%" + q + "%"
    hazard = (params.get("hazard") or "").strip()
    if hazard and hazard not in ("*", "全部"):
        codes = [hazard]
        children = _HAZARD_CHILDREN.get(hazard) or []
        codes.extend(children)
        placeholders = ", ".join(f":h{i}" for i in range(len(codes)))
        clauses.append(f"hazard_code IN ({placeholders})")
        for i, c in enumerate(codes):
            args[f"h{i}"] = c
    family = (params.get("family") or "").strip()
    if family and family not in ("*", "全部"):
        clauses.append("id IN (SELECT rule_id FROM rule_tag WHERE tag_type='level' AND tag_code IN "
                       "(SELECT norm_code FROM level_map WHERE family = :fam))")
        args["fam"] = family
    norm = (params.get("norm") or "").strip()
    if norm and norm not in ("*", "全部", "未分级"):
        clauses.append("id IN (SELECT rule_id FROM rule_tag WHERE tag_type='level' AND tag_code = :norm)")
        args["norm"] = norm
    elif norm == "未分级":
        clauses.append("id NOT IN (SELECT rule_id FROM rule_tag WHERE tag_type='level')")
    source = (params.get("source") or "").strip()
    if source and source not in ("*", "全部"):
        clauses.append("source = :source")
        args["source"] = source
    clause_no = (params.get("clause") or "").strip()
    if clause_no:
        clauses.append("clause = :clause")
        args["clause"] = clause_no
    sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return sql, args


_HAZARD_CHILDREN = {"地面塌陷": ["岩溶塌陷", "采空塌陷"], "崩塌": ["危岩"]}


def _query_items(sess: OrmSession, params: dict | None = None, limit: int | None = None) -> dict:
    p = params or {}
    where, args = _where_items(p)
    try:
        limit = int(p.get("limit") or limit or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 1000))
    total = sess.execute(text(f"SELECT COUNT(*) FROM v_rule_item{where}"), args).scalar() or 0
    rows = sess.execute(
        text(
            f"SELECT * FROM v_rule_item{where} "
            "ORDER BY source, clause, id LIMIT :lim"
        ),
        {**args, "lim": limit},
    ).mappings().all()
    return {"total": total, "rows": [_item_row(r) for r in rows], "limit": limit}


def _query_hazard(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group:
        data = _query_items(sess, {**p, "hazard": group})
        return {"mode": "rows", "view": "rule_hazard", "group": group, **data}
    leaves = sess.execute(
        text("SELECT code, name, parent, sort, color, cnt FROM v_rule_by_hazard ORDER BY sort")
    ).mappings().all()
    by_code = {r["code"]: dict(r, children=[]) for r in leaves}
    for r in leaves:
        if r["parent"] and r["parent"] in by_code:
            by_code[r["parent"]]["children"].append(dict(r))
    leaf_total = sum(r["cnt"] for r in leaves)
    groups = [v for v in by_code.values() if not v["parent"]]
    groups.sort(key=lambda x: x["sort"])
    for root in groups:
        root["children"].sort(key=lambda x: x["sort"])
        root["cnt"] = root["cnt"] + sum(c["cnt"] for c in root["children"])
    return {
        "mode": "tree",
        "view": "rule_hazard",
        "groups": groups,
        "total": leaf_total,
        "ungrouped": next((r["cnt"] for r in leaves if r["code"] == "未标注"), 0),
    }


def _query_level(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group:
        data = _query_items(sess, {**p, "norm": group})
        return {"mode": "rows", "view": "rule_level", "group": group, **data}
    families = sess.execute(
        text("SELECT code, name, color FROM dict_tag WHERE tag_type='level_family' ORDER BY sort")
    ).mappings().all()
    rows = sess.execute(
        text("SELECT family, norm, name, rank, cnt FROM v_rule_by_level ORDER BY family, rank DESC")
    ).mappings().all()
    by_family: dict[str, list[dict]] = {}
    for r in rows:
        by_family.setdefault(r["family"], []).append(dict(r))
    fam_meta = {f["name"]: f for f in families}
    sheets = []
    for fname, items in by_family.items():
        meta = fam_meta.get(fname, {})
        sheets.append(
            {
                "family": fname,
                "color": meta.get("color", "#9E9E9E"),
                "total": sum(i["cnt"] for i in items),
                "groups": [
                    {"norm": i["norm"], "label": i["name"], "rank": i["rank"], "count": i["cnt"]}
                    for i in items
                ],
            }
        )
    sheets.sort(key=lambda s: next((i for i, f in enumerate(families) if f["name"] == s["family"]), 99))
    ungraded = sess.execute(
        text(
            "SELECT COUNT(*) FROM rule_lib r WHERE r.status='active' AND NOT EXISTS "
            "(SELECT 1 FROM rule_tag rt WHERE rt.rule_id = r.id AND rt.tag_type = 'level')"
        )
    ).scalar() or 0
    graded = sess.execute(
        text(
            "SELECT COUNT(DISTINCT rt.rule_id) FROM rule_tag rt "
            "JOIN rule_lib r ON r.id = rt.rule_id AND r.status = 'active' "
            "WHERE rt.tag_type = 'level'"
        )
    ).scalar() or 0
    return {
        "mode": "cards",
        "view": "rule_level",
        "sheets": sheets,
        "ungraded": ungraded,
        "total": graded,
    }


def _query_matrix(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    families = sess.execute(
        text("SELECT code, name, color FROM dict_tag WHERE tag_type='level_family' ORDER BY sort")
    ).mappings().all()
    family = (p.get("family") or "").strip()
    if not family or family in ("*", "全部"):
        family = next((f["name"] for f in families), "危险性")
    meta = next((f for f in families if f["name"] == family), {"name": family, "color": "#9E9E9E"})
    norms = sess.execute(
        text("SELECT norm_code, norm_name, rank FROM level_map WHERE family = :fam ORDER BY rank DESC"),
        {"fam": family},
    ).mappings().all()
    cols = []
    seen = set()
    for n in norms:
        if n["norm_code"] in seen:
            continue
        seen.add(n["norm_code"])
        cols.append({"norm": n["norm_code"], "label": n["norm_name"], "rank": n["rank"]})
    data = sess.execute(
        text("SELECT hazard, hazard_name, norm, cnt FROM v_rule_matrix WHERE family = :fam"),
        {"fam": family},
    ).mappings().all()
    hazards = sess.execute(
        text("SELECT code, name, sort, color FROM dict_tag WHERE tag_type='hazard' ORDER BY sort")
    ).mappings().all()
    h_meta = {h["code"]: h for h in hazards}
    cell: dict[str, dict[str, int]] = {}
    col_norms = {c["norm"] for c in cols}
    totals: dict[str, int] = {}
    for r in data:
        if r["norm"] not in col_norms:
            continue
        cell.setdefault(r["hazard"], {})[r["norm"]] = r["cnt"]
        totals[r["hazard"]] = totals.get(r["hazard"], 0) + r["cnt"]
    rows = []
    for hcode in cell:
        meta_h = h_meta.get(hcode, {"name": hcode, "color": "#9E9E9E"})
        rows.append(
            {
                "hazard": hcode,
                "name": meta_h.get("name", hcode),
                "color": meta_h.get("color", "#9E9E9E"),
                "total": totals.get(hcode, 0),
                "cells": cell[hcode],
            }
        )
    rows.sort(key=lambda x: h_meta.get(x["hazard"], {}).get("sort", 99))
    col_total = {c["norm"]: sum(r["cells"].get(c["norm"], 0) for r in rows) for c in cols}
    return {
        "mode": "matrix",
        "view": "rule_matrix",
        "total": sum(col_total.values()),
        "family": family,
        "color": meta.get("color", "#9E9E9E"),
        "families": [{"value": f["name"], "label": f["name"]} for f in families],
        "cols": cols,
        "rows": rows,
        "col_total": col_total,
    }


def seen_names(cols: list[dict]) -> set:
    return {c["norm"] for c in cols}


def _query_clause(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group:
        # group = 出处||条款
        src, _, clause = group.partition("||")
        data = _query_items(sess, {**p, "source": src, "clause": clause, "group": None})
        return {"mode": "rows", "view": "rule_clause", "group": group, **data}
    rows = sess.execute(
        text(
            "SELECT source, clause, COUNT(*) AS cnt FROM v_rule_clause "
            "GROUP BY source, clause ORDER BY source, clause"
        )
    ).mappings().all()
    sources: OrderedDict[str, dict] = OrderedDict()
    for r in rows:
        node = sources.setdefault(r["source"], {"name": r["source"], "cnt": 0, "children": []})
        node["children"].append({"clause": r["clause"], "cnt": r["cnt"]})
        node["cnt"] += r["cnt"]
    return {"mode": "tree", "view": "rule_clause", "groups": list(sources.values()),
            "total": sum(g["cnt"] for g in sources.values())}


def _query_quality(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    clauses, args = [], {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(code LIKE :q OR text LIKE :q OR source LIKE :q)")
        args["q"] = f"%{q}%"
    miss = (p.get("miss") or "").strip()
    if miss in ("hazard", "level", "cond", "clause"):
        clauses.append(f"miss_{miss} = 1")
    src = (p.get("source") or "").strip()
    if src and src not in ("*", "全部"):
        clauses.append("source = :source")
        args["source"] = src
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = sess.execute(text(f"SELECT COUNT(*) FROM v_rule_quality{where}"), args).scalar() or 0
    rows = sess.execute(
        text(f"SELECT * FROM v_rule_quality{where} ORDER BY source, clause, id LIMIT 300"), args
    ).mappings().all()
    stats = sess.execute(
        text(
            "SELECT "
            "SUM(miss_hazard) AS miss_hazard, SUM(miss_level) AS miss_level, "
            "SUM(miss_cond) AS miss_cond, SUM(miss_clause) AS miss_clause, COUNT(*) AS total "
            "FROM v_rule_quality"
        )
    ).mappings().first()
    return {
        "mode": "table",
        "view": "rule_quality",
        "total": total,
        "stats": {k: (stats[k] or 0) for k in stats.keys()},
        "rows": [
            {
                "id": r["id"],
                "code": r["code"],
                "text": r["text"],
                "source": r["source"] or "",
                "clause": r["clause"],
                "miss_hazard": r["miss_hazard"],
                "miss_level": r["miss_level"],
                "miss_cond": r["miss_cond"],
                "miss_clause": r["miss_clause"],
            }
            for r in rows
        ],
    }


def _query_tagged(sess: OrmSession, params: dict | None = None) -> dict:
    rows = sess.execute(
        text(
            "SELECT rt.tag_type AS tag_type, rt.tag_code AS tag_code, COUNT(*) AS cnt, "
            "MAX(rt.source) AS source FROM rule_tag rt "
            "JOIN rule_lib r ON r.id = rt.rule_id AND r.status = 'active' "
            "GROUP BY rt.tag_type, rt.tag_code ORDER BY rt.tag_type, cnt DESC"
        )
    ).mappings().all()
    hazard_names = dict(
        sess.execute(text("SELECT code, name FROM dict_tag WHERE tag_type='hazard'")).all()
    )
    level_names = dict(
        sess.execute(text("SELECT norm_code, norm_name FROM level_map")).all()
    )
    out = []
    for r in rows:
        names = hazard_names if r["tag_type"] == "hazard" else level_names
        out.append(
            {
                "tag_type": r["tag_type"],
                "tag_code": r["tag_code"],
                "name": names.get(r["tag_code"], r["tag_code"]),
                "count": r["cnt"],
            }
        )
    return {"mode": "table", "view": "rule_tagged", "rows": out, "total": len(out)}



# ---------- 案例库查询（annotate 阶段产出） ----------

_DOC_SLOPE_COLUMNS = [
    {"key": "id", "label": "ID", "type": "int", "width": 48},
    {"key": "code", "label": "边坡编号", "type": "text", "width": 238},
    {"key": "station", "label": "桩号", "type": "text", "width": 168},
    {"key": "hazard", "label": "灾害类型", "type": "chip", "color": "hazard_color"},
    {"key": "file_name", "label": "所属文件", "type": "text", "width": 250},
    {"key": "sources", "label": "证据", "type": "int", "width": 52},
]

_DOC_CHUNK_COLUMNS = [
    {"key": "file_name", "label": "文件", "type": "text", "width": 340},
    {"key": "page", "label": "页码", "type": "int", "width": 60},
    {"key": "text", "label": "片段原文", "type": "longtext"},
]


def _doc_filters(sess: OrmSession, keys: list[str]) -> list[dict]:
    out: list[dict] = []
    routes = []
    hazards = []
    try:
        for r in _v5_slope_rows(sess, published_only=False) or []:
            rt = (r.get("route") or "").strip()
            if rt and rt not in routes:
                routes.append(rt)
            hz = (r.get("hazard") or "").strip()
            if hz and hz not in hazards:
                hazards.append(hz)
    except Exception:  # noqa: BLE001
        pass
    for key in keys:
        if key == "q":
            out.append({"key": "q", "label": "搜索", "type": "text"})
        elif key == "role":
            try:
                opts = [r[0] for r in sess.execute(text("SELECT DISTINCT doc_role FROM file_meta WHERE doc_role IS NOT NULL AND doc_role <> '' ORDER BY doc_role")).all()]
            except Exception:  # noqa: BLE001
                opts = []
            out.append({"key": "role", "label": "资料角色", "type": "select",
                        "options": [{"value": o, "label": o} for o in opts]})
        elif key == "route":
            out.append({"key": "route", "label": "路线", "type": "select",
                        "options": [{"value": o, "label": o} for o in routes]})
        elif key == "hazard":
            out.append({"key": "hazard", "label": "灾害类型", "type": "select",
                        "options": [{"value": o, "label": o} for o in hazards]})
        elif key == "text_type":
            opts = ["条文", "条款", "说明", "其他"]
            out.append({"key": "text_type", "label": "类型", "type": "select",
                        "options": [{"value": o, "label": o} for o in opts]})
        elif key == "info_type":
            opts = ["通知", "制度", "新闻", "监测", "病害问题", "治理措施", "关系图谱", "其他"]
            out.append({"key": "info_type", "label": "类型", "type": "select",
                        "options": [{"value": o, "label": o} for o in opts]})
        elif key == "file_id":
            opts = sess.execute(text("SELECT id, file_name FROM file_meta WHERE library='doc' ORDER BY id")).all()
            out.append({"key": "file_id", "label": "文件", "type": "select",
                        "options": [{"value": str(o[0]), "label": f"{o[0]} · {o[1]}"} for o in opts]})
    return out


def _doc_chunk_rows(sess: OrmSession, *, tag_type=None, tag_code=None, slope_id=None, q=None, file_id=None) -> tuple[list[dict], int]:
    join = ""
    args: dict = {}
    clauses: list[str] = []
    if tag_type and tag_code:
        join += " JOIN chunk_tag ct ON ct.chunk_id = dc.id AND ct.tag_type = :tt AND ct.tag_code = :tc"
        args["tt"] = tag_type
        args["tc"] = tag_code
    if slope_id:
        join += " JOIN slope_source ss ON ss.chunk_id = dc.id AND ss.slope_id = :sid"
        args["sid"] = slope_id
    if q:
        clauses.append("dc.chunk_text LIKE :q")
        args["q"] = f"%{q}%"
    if file_id:
        clauses.append("dc.file_meta_id = :fid")
        args["fid"] = int(file_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    base = (
        "FROM doc_chunk dc JOIN file_meta f ON f.id = dc.file_meta_id"
        + join
        + where
    )
    total = sess.execute(text(f"SELECT COUNT(*) {base}"), args).scalar() or 0
    rows = sess.execute(
        text(
            "SELECT dc.id AS chunk_id, dc.file_meta_id AS file_id, "
            "f.file_name AS file_name, dc.page AS page, dc.chunk_text AS text "
            + base
            + " ORDER BY f.id, dc.chunk_idx LIMIT 300"
        ),
        args,
    ).mappings().all()
    return [dict(r) for r in rows], total


def _legacy_query_doc_file(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    clauses, args = [], {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("name LIKE :q")
        args["q"] = f"%{q}%"
    role = (p.get("role") or "").strip()
    if role and role not in ("*", "全部"):
        clauses.append("role = :role")
        args["role"] = role
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = sess.execute(text(f"SELECT * FROM v_doc_file{where} ORDER BY id"), args).mappings().all()
    return {"mode": "table", "view": "doc_file", "total": len(rows), "rows": [dict(r) for r in rows]}


def _legacy_query_doc_slope(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    clauses, args = [], {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(code LIKE :q OR station LIKE :q OR file_name LIKE :q OR summary LIKE :q)")
        args["q"] = f"%{q}%"
    route = (p.get("route") or "").strip()
    if route and route not in ("*", "全部"):
        clauses.append("route = :route")
        args["route"] = route
    hazard = (p.get("hazard") or "").strip()
    if hazard and hazard not in ("*", "全部"):
        clauses.append("hazard = :hazard")
        args["hazard"] = hazard
    file_id = (p.get("file_id") or "").strip()
    if file_id:
        clauses.append("file_id = :fid")
        args["fid"] = int(file_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = sess.execute(text(f"SELECT COUNT(*) FROM v_doc_slope{where}"), args).scalar() or 0
    rows = sess.execute(
        text(f"SELECT * FROM v_doc_slope{where} ORDER BY route, id LIMIT 400"), args
    ).mappings().all()
    return {"mode": "table", "view": "doc_slope", "total": total, "rows": [dict(r) for r in rows]}


def _legacy_query_doc_issue(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group:
        rows, total = _doc_chunk_rows(
            sess, tag_type="issue", tag_code=group, q=p.get("q"), file_id=p.get("file_id")
        )
        return {"mode": "rows", "view": "doc_issue", "group": group,
                "columns": _DOC_CHUNK_COLUMNS, "rows": rows, "total": total}
    sql = (
        "SELECT ct.tag_code AS code, COALESCE(dt.name, ct.tag_code) AS name, "
        "COALESCE(dt.color, '#78909C') AS color, COUNT(*) AS cnt, "
        "COUNT(DISTINCT dc.file_meta_id) AS files "
        "FROM chunk_tag ct JOIN doc_chunk dc ON dc.id = ct.chunk_id "
        "LEFT JOIN dict_tag dt ON dt.tag_type = 'issue' AND dt.code = ct.tag_code "
        "WHERE ct.tag_type = 'issue'"
    )
    args = {}
    if p.get("file_id"):
        sql += " AND dc.file_meta_id = :fid"
        args["fid"] = int(p["file_id"])
    sql += " GROUP BY ct.tag_code, dt.name, dt.color ORDER BY cnt DESC"
    rows = sess.execute(text(sql), args).mappings().all()
    groups = [
        {"code": r["code"], "name": r["name"], "color": r["color"], "cnt": r["cnt"], "children": []}
        for r in rows
    ]
    return {"mode": "tree", "view": "doc_issue", "groups": groups,
            "total": sum(g["cnt"] for g in groups)}


def _legacy_query_doc_measure(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group:
        rows, total = _doc_chunk_rows(
            sess, tag_type="measure", tag_code=group, q=p.get("q"), file_id=p.get("file_id")
        )
        return {"mode": "rows", "view": "doc_measure", "group": group,
                "columns": _DOC_CHUNK_COLUMNS, "rows": rows, "total": total}
    sql = (
        "SELECT ct.tag_code AS code, COALESCE(dt.name, ct.tag_code) AS name, "
        "COALESCE(dt.color, '#4527A0') AS color, COUNT(*) AS cnt, "
        "COUNT(DISTINCT dc.file_meta_id) AS files "
        "FROM chunk_tag ct JOIN doc_chunk dc ON dc.id = ct.chunk_id "
        "LEFT JOIN dict_tag dt ON dt.tag_type = 'measure' AND dt.code = ct.tag_code "
        "WHERE ct.tag_type = 'measure'"
    )
    args = {}
    if p.get("file_id"):
        sql += " AND dc.file_meta_id = :fid"
        args["fid"] = int(p["file_id"])
    sql += " GROUP BY ct.tag_code, dt.name, dt.color ORDER BY cnt DESC"
    rows = sess.execute(text(sql), args).mappings().all()
    groups = [
        {"norm": r["code"], "label": r["name"], "rank": 0, "count": r["cnt"]}
        for r in rows
    ]
    sheets = [{
        "family": "治理措施",
        "color": "#4527A0",
        "total": sum(g["count"] for g in groups),
        "groups": groups,
    }]
    return {"mode": "cards", "view": "doc_measure", "sheets": sheets,
            "total": sum(g["count"] for g in groups)}


_ROUTE_RISK_COLUMNS = [
    {"key": "code", "label": "边坡编号", "type": "text", "width": 250},
    {"key": "hazard", "label": "灾害类型", "type": "chip"},
    {"key": "risk_level_norm", "label": "风险等级", "type": "chip"},
    {"key": "page", "label": "页码", "type": "int", "width": 60},
    {"key": "file_name", "label": "来源", "type": "text", "width": 240},
    {"key": "detail", "label": "详情", "type": "detail"},
]


def _legacy_query_doc_route(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group:
        rows = sess.execute(
            text(
                "SELECT s.code, COALESCE(s.risk_type, s.hazard_type, '') AS risk_type, "
                "COALESCE(s.risk_level_norm, '') AS risk_level_norm, s.file_meta_id AS file_id, "
                "f.file_name AS file_name FROM slope s JOIN file_meta f ON f.id = s.file_meta_id "
                "WHERE s.status = 'active' AND s.route = :route "
                "AND s.risk_level_norm IN ('高','中') ORDER BY s.code"
            ),
            {"route": group},
        ).mappings().all()
        return {"mode": "rows", "view": "doc_route", "group": group,
                "columns": _ROUTE_RISK_COLUMNS, "rows": [dict(r) for r in rows],
                "total": len(rows)}
    q = (p.get("q") or "").strip()
    args = {}
    where = ""
    if q:
        where = " WHERE route LIKE :q"
        args["q"] = f"%{q}%"
    rows = sess.execute(
        text(f"SELECT * FROM v_doc_route{where} ORDER BY slopes DESC, route"), args
    ).mappings().all()
    return {"mode": "table", "view": "doc_route", "total": len(rows), "rows": [dict(r) for r in rows]}


def _legacy_query_doc_rel(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    if group.isdigit():
        rows, total = _doc_chunk_rows(sess, slope_id=int(group), q=p.get("q"))
        return {"mode": "rows", "view": "doc_rel", "group": group,
                "columns": _DOC_CHUNK_COLUMNS, "rows": rows, "total": total}
    if group:
        rows = sess.execute(
            text(
                "SELECT id, code, station, hazard, hazard_color, route, file_name, sources "
                "FROM v_doc_slope WHERE route = :r ORDER BY station"
            ),
            {"r": group},
        ).mappings().all()
        return {"mode": "rows", "view": "doc_rel", "group": group,
                "columns": _DOC_SLOPE_COLUMNS,
                "rows": [
                    {"id": r["id"], "code": r["code"], "station": r["station"],
                     "hazard": r["hazard"], "hazard_color": r["hazard_color"],
                     "file_name": r["file_name"], "sources": r["sources"], "summary": ""}
                    for r in rows
                ],
                "total": len(rows)}
    routes = sess.execute(
        text("SELECT route, slopes FROM v_doc_route ORDER BY slopes DESC, route")
    ).mappings().all()
    groups = []
    for r in routes:
        slopes = sess.execute(
            text(
                "SELECT id, code, station, hazard, hazard_color, sources "
                "FROM v_doc_slope WHERE route = :r ORDER BY station LIMIT 200"
            ),
            {"r": r["route"]},
        ).mappings().all()
        children = [
            {"code": str(s["id"]), "name": s["code"], "cnt": s["sources"],
             "color": s["hazard_color"]}
            for s in slopes
        ]
        groups.append({
            "code": r["route"],
            "name": r["route"],
            "cnt": r["slopes"],
            "children": children,
        })
    return {"mode": "tree", "view": "doc_rel", "groups": groups,
            "total": sum(g["cnt"] for g in groups)}


def _rule_fragments(sess: OrmSession, rule: dict, limit: int = 8) -> list[dict]:
    """定位规则原文所在片段：同文件内按分句命中数打分，取最高分的若干段。"""
    file_id = rule.get("file_meta_id")
    if not file_id and rule.get("source_spec"):
        file_id = sess.execute(
            text("SELECT id FROM file_meta WHERE file_name = :n LIMIT 1"),
            {"n": rule["source_spec"]},
        ).scalar()
    if not file_id:
        return []
    rows = sess.execute(
        text(
            "SELECT dc.id AS chunk_id, dc.file_meta_id AS file_id, f.file_name AS file_name, "
            "dc.page AS page, dc.page_end AS page_end, dc.clause AS clause, "
            "dc.chunk_text AS text FROM doc_chunk dc "
            "JOIN file_meta f ON f.id = dc.file_meta_id "
            "WHERE dc.file_meta_id = :fid ORDER BY dc.chunk_idx"
        ),
        {"fid": file_id},
    ).mappings().all()
    if not rows:
        return []

    body = (rule.get("rule_text") or "").strip()
    parts = [p.strip() for p in re.split(r"[，。；、,;\s]+", body) if len(p.strip()) >= 4]
    clause = (rule.get("clause_no") or "").strip()
    scored = []
    for idx, row in enumerate(rows):
        chunk_text = row["text"] or ""
        hits = sum(1 for p in parts if p in chunk_text)
        if clause and (row["clause"] or "").strip() == clause:
            hits += 1
        scored.append((hits, -idx, row))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best = scored[0][0] if scored else 0
    if best <= 0:
        return [dict(rows[0])]
    threshold = max(2, min(best, (len(parts) + 1) // 2))
    picked = [row for hits, _, row in scored if hits >= threshold][:limit]
    if not picked:
        # 只命中 1 句时也不要空手而归，取最像的 1~2 段
        picked = [row for hits, _, row in scored if hits >= max(1, best)][: min(limit, 2)]
    return [dict(r) for r in picked]


def preview_v5_item(item_id: str, kind: str = "rule") -> dict | None:
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    labels = {
        "rule": [("rule_text", "规则内容"), ("clause_no", "规则依据"), ("hazard_type", "灾害类型"), ("conclusion", "规则结论"), ("standard_level", "标准级别"), ("source_spec", "来源")],
        "slope": [("code", "边坡编号"), ("route", "路线"), ("station", "桩号"), ("hazard_type", "灾害类型"), ("risk_level_norm", "风险等级"), ("basic_info", "基本情况"), ("damage_features", "破坏特征"), ("cause_mechanism", "成因机制"), ("stability", "稳定性"), ("source_spec", "来源")],
        "info": [("title", "标题"), ("info_type", "资讯类型"), ("source_org", "来源单位"), ("info_date", "日期"), ("summary", "摘要"), ("content", "正文")],
        "issue": [("hazard_type", "灾害类型"), ("description", "问题描述"), ("risk_level", "风险等级"), ("page", "页码")],
        "measure": [("measure_type", "措施类型"), ("description", "措施说明"), ("page", "页码")],
        "relation": [("source", "源实体"), ("target", "目标实体"), ("relation", "关系"), ("page", "页码")],
    }
    for path in sorted(root.glob("*/tree.json")):
        try:
            tree = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file_info = tree.get("file") or {}
        def walk(n):
            for it in n.get("items") or []:
                if str(it.get("id") or "") == str(item_id):
                    return it
            for ch in n.get("children") or []:
                r = walk(ch)
                if r is not None:
                    return r
            return None
        it = walk(tree.get("outline") or {})
        if it is None:
            continue
        fields = it.get("fields") or {}
        text = it.get("markdown") or fields.get("rule_text") or fields.get("content") or fields.get("basic_info") or ""
        title = it.get("title") or (file_info.get("name") or "")
        items = []
        for key, label in labels.get(kind, labels["rule"]):
            val = fields.get(key)
            if val not in (None, ""):
                items.append([label, val])
        if not items:
            items = [["内容", text]]
        return {
            "kind": kind + "_v5", "item_id": item_id, "title": title,
            "subtitle": " · ".join(x for x in [file_info.get("name") or "", str(it.get("page") or "")] if x),
            "fields": items,
            "fragments": [{
                "file_id": file_info.get("id"), "file_name": file_info.get("name") or "",
                "page": it.get("page"), "text": text,
            }],
        }
    return None


def preview_rule(sess: OrmSession, rule_id: int) -> dict | None:
    row = sess.execute(
        text(
            "SELECT r.id, r.rule_code, r.rule_text, r.source_spec, r.clause_no, r.risk_level, "
            "r.hazard_type, r.level_raw, r.level_norm, r.level_family, r.condition_json, "
            "r.file_meta_id, COALESCE(lm.norm_name, '') AS norm_name "
            "FROM rule_lib r LEFT JOIN "
            "(SELECT DISTINCT norm_code, norm_name FROM level_map) lm ON lm.norm_code = r.level_norm "
            "WHERE r.id = :rid"
        ),
        {"rid": rule_id},
    ).mappings().first()
    if row is None:
        return None
    rule = dict(row)
    fragments = _rule_fragments(sess, rule)
    return {
        "kind": "rule",
        "title": rule["rule_code"],
        "subtitle": " · ".join(
            x for x in [rule.get("source_spec") or "", rule.get("clause_no") or ""] if x
        ),
        "fields": [
            ("规则内容", rule.get("rule_text") or ""),
            ("灾害类型", rule.get("hazard_type") or ""),
            ("原文等级", rule.get("level_raw") or ""),
            ("归一等级", " · ".join(
                x for x in [
                    rule.get("norm_name") or rule.get("level_norm") or "",
                    rule.get("level_family") or "",
                ] if x
            )),
            ("风险等级字段", rule.get("risk_level") or ""),
            ("条件结构", rule.get("condition_json") or ""),
        ],
        "fragments": fragments,
    }


def preview_slope(sess: OrmSession, slope_id: int) -> dict | None:
    row = sess.execute(
        text(
            "SELECT s.*, f.file_name AS file_name FROM slope s "
            "JOIN file_meta f ON f.id = s.file_meta_id WHERE s.id = :sid"
        ),
        {"sid": slope_id},
    ).mappings().first()
    if row is None:
        return None
    slope = dict(row)
    fragments = sess.execute(
        text(
            "SELECT dc.id AS chunk_id, dc.file_meta_id AS file_id, f.file_name AS file_name, "
            "dc.page AS page, dc.chunk_text AS text "
            "FROM slope_source ss JOIN doc_chunk dc ON dc.id = ss.chunk_id "
            "JOIN file_meta f ON f.id = dc.file_meta_id "
            "WHERE ss.slope_id = :sid ORDER BY f.id, dc.chunk_idx LIMIT 20"
        ),
        {"sid": slope_id},
    ).mappings().all()
    return {
        "kind": "slope",
        "title": slope["code"],
        "subtitle": " · ".join(
            x for x in [slope.get("file_name"), slope.get("station"), slope.get("hazard_type")] if x
        ),
        "fields": [
            ("边坡编号", slope.get("code") or ""),
            ("桩号", slope.get("station") or ""),
            ("灾害类型", slope.get("hazard_type") or ""),
            ("路线", slope.get("route") or ""),
            ("所属文件", slope.get("file_name") or ""),
            ("摘要", slope.get("summary") or ""),
        ],
        "fragments": [dict(r) for r in fragments],
    }


_RULE_STD_COLUMNS = [
    {"key": "ordinal", "label": "序号", "type": "int", "width": 60},
    {"key": "page", "label": "页码", "type": "int", "width": 60},
    {"key": "text", "label": "规则标题", "type": "longtext"},
    {"key": "applicable_object", "label": "适用对象", "type": "text", "width": 150},
    {"key": "basis", "label": "规则依据", "type": "text", "width": 140},
    {"key": "conclusion", "label": "规则结论", "type": "text", "width": 130},
    {"key": "source", "label": "规则来源", "type": "text", "width": 240},
    {"key": "detail", "label": "详情", "type": "detail"},
]




def _v5_standard(file_name: str, tree: dict) -> str:
    lvl = ((tree.get("file") or {}).get("standard_level") or "").strip()
    if lvl:
        return lvl
    name = file_name or ""
    if "国标" in name or "GB" in name:
        return "国标"
    if "行标" in name or "JTG" in name or "JT/T" in name or "JT " in name:
        return "行标"
    if "团标" in name or name.startswith("T/") or "T/" in name:
        return "团标"
    return ""


def _v5_rule_rows(sess: OrmSession, level: str | None = None, q: str = "", hazard: str = "") -> list[dict] | None:
    out = []
    seen = False
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    file_map = {str(r[0]): (r[1] or "") for r in sess.execute(text("SELECT id, file_name FROM file_meta")).all()}
    for path in sorted(root.glob("*/tree.json")):
        try:
            tree = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file_info = tree.get("file") or {}
        fname = file_info.get("name") or ""
        fid = str(tree.get("file", {}).get("id") or path.parent.name)
        if file_map.get(fid) != fname:
            continue
        seen = True
        std = _v5_standard(fname, tree)
        def walk(n, fname=fname, std=std):
            for it in n.get("items") or []:
                pid = str(it.get("paradigm_id") or "")
                if not pid.startswith("rule.") or pid == "rule.misc" or it.get("status") != "published":
                    continue
                fields = it.get("fields") or {}
                item_std = (fields.get("standard_level") or std or "").strip()
                if level and item_std != level:
                    continue
                text = fields.get("rule_text") or it.get("markdown") or ""
                hz = fields.get("hazard_type") or ""
                if q and q not in text and q not in (fields.get("clause_no") or "") and q not in fname:
                    continue
                if hazard and hazard not in ("*", "全部") and hazard != hz:
                    continue
                basis = fields.get("clause_no") or ""
                if not basis or basis == "未标注":
                    m = re.match(r"^\s*(\d+(?:\.\d+)+)", it.get("title") or "")
                    basis = m.group(1) if m else ""
                out.append({
                    "id": it.get("id") or f"v5-{len(out)+1}",
                    "ordinal": len(out) + 1,
                    "page": it.get("page"),
                    "text": it.get("title") or text,
                    "applicable_object": fields.get("applicable_object") or "",
                    "basis": basis,
                    "conclusion": fields.get("conclusion") or "",
                    "source": fname,
                    "standard_level": item_std,
                    "hazard_type": hz,
                })
            for ch in n.get("children") or []:
                walk(ch)
        walk(tree.get("outline") or {})
    return out if seen else None


def _v5_doc_item_rows(sess: OrmSession, prefixes: tuple[str, ...], q: str = "", hazard: str = "", route: str = "", file_id: str = "", published_only: bool = True) -> list[dict] | None:
    out = []
    seen = False
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    file_map = {str(r[0]): (r[1] or "") for r in sess.execute(text("SELECT id, file_name FROM file_meta")).all()}
    for path in sorted(root.glob("*/tree.json")):
        try:
            tree = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file_info = tree.get("file") or {}
        if file_info.get("library") != "doc":
            continue
        fname = file_info.get("name") or ""
        fid = str(file_info.get("id") or path.parent.name)
        if file_map.get(fid) != fname:
            continue
        seen = True
        def walk(n, fname=fname, fid=fid):
            for it in n.get("items") or []:
                pid = str(it.get("paradigm_id") or "")
                if not pid.startswith(prefixes) or (published_only and it.get("status") != "published"):
                    continue
                fields = it.get("fields") or {}
                text = it.get("markdown") or ""
                hz = fields.get("hazard_type") or ""
                rt = fields.get("route") or ""
                if not rt:
                    m = re.match(r"^([A-Z]\d+)", it.get("title") or "")
                    rt = m.group(1) if m else ""
                    if not rt or re.match(r"^H\d+$", rt):
                        fm = re.match(r"^([A-Z]\d+)", fname)
                        if fm:
                            rt = fm.group(1)
                rm = re.search(r"([A-Z]\d+)", rt or "")
                if rm:
                    rt = rm.group(1)
                if q and q not in text and q not in (it.get("title") or "") and q not in fname:
                    continue
                if hazard and hazard not in ("*", "全部") and hazard != hz:
                    continue
                if route and route not in ("*", "全部") and route != rt:
                    continue
                if file_id and str(fid) != str(file_id):
                    continue
                out.append({"it": it, "fields": fields, "file_id": fid, "file_name": fname, "route": rt, "hazard": hz, "text": text})
            for ch in n.get("children") or []:
                walk(ch)
        walk(tree.get("outline") or {})
    return out if seen else None


def _v5_slope_rows(sess: OrmSession, q: str = "", route: str = "", hazard: str = "", file_id: str = "", published_only: bool = True) -> list[dict] | None:
    src = _v5_doc_item_rows(sess, ("slope.",), q=q, hazard=hazard, route=route, file_id=file_id, published_only=published_only)
    if src is None:
        return None
    rows = []
    for x in src:
        it, f = x["it"], x["fields"]
        rows.append({
            "id": it.get("id"), "title": it.get("title") or "", "code": f.get("code") or it.get("title") or "",
            "route": x["route"], "station": f.get("station") or "", "hazard": x["hazard"],
            "risk_level_norm": f.get("risk_level_norm") or f.get("risk_level") or "",
            "risk_type": f.get("risk_type") or f.get("hazard_type") or "",
            "basic_info": f.get("basic_info") or x["text"], "damage_features": f.get("damage_features") or "",
            "cause_mechanism": f.get("cause_mechanism") or "", "stability": f.get("stability") or "",
            "page": it.get("page") or 1, "file_id": x["file_id"], "file_name": x["file_name"],
            "source": x["file_name"], "detail": it.get("id"),
        })
    return rows


def _v5_doc_file_rows(sess: OrmSession, view_name: str = "") -> list[dict] | None:
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    file_map = {str(r[0]): (r[1] or "") for r in sess.execute(text("SELECT id, file_name FROM file_meta")).all()}
    out = []
    seen = False
    for path in sorted(root.glob("*/tree.json")):
        try:
            tree = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file_info = tree.get("file") or {}
        if file_info.get("library") != "doc":
            continue
        fname = file_info.get("name") or ""
        fid = str(file_info.get("id") or path.parent.name)
        if file_map.get(fid) != fname:
            continue
        seen = True
        counts = {"slope": 0, "issue": 0, "measure": 0}
        published = 0
        layout_path = path.parent / "layout.json"
        page_count = 0
        if layout_path.exists():
            try:
                page_count = int(json.loads(layout_path.read_text(encoding="utf-8")).get("page_count") or 0)
            except Exception:
                page_count = 0
        def walk(n, counts=counts):
            nonlocal published
            for it in n.get("items") or []:
                if it.get("status") != "published":
                    continue
                published += 1
                pid = str(it.get("paradigm_id") or "")
                if pid.startswith("slope."):
                    counts["slope"] += 1
                elif pid == "issue.hazard":
                    counts["issue"] += 1
                elif pid == "measure.treat":
                    counts["measure"] += 1
            for ch in n.get("children") or []:
                walk(ch)
        walk(tree.get("outline") or {})
        category = "其他"
        if "勘察" in fname or "kancha" in fname.lower():
            category = "勘察报告"
        elif "设计" in fname or "施工图" in fname:
            category = "设计文档"
        elif "调查" in fname or "评估" in fname or "报告" in fname:
            category = "调查报告"
        if view_name in ("v_doc_survey", "doc_survey") and category != "勘察报告":
            continue
        if view_name in ("v_doc_design", "doc_design") and category != "设计文档":
            continue
        if view_name in ("v_doc_investigate", "doc_investigate") and category != "调查报告":
            continue
        if view_name not in ("v_doc_file", "doc_file", "") and published == 0:
            continue
        tree_counts = tree.get("counts") or {}
        out.append({
            "id": fid, "file_id": fid, "title": fname, "name": fname, "role": category,
            "pages": file_info.get("pages") or page_count or 0,
            "chunks": tree_counts.get("total_chunk_count") or 0,
            "slopes": tree_counts.get("slope_text") or 0,
            "issue_tags": counts["issue"], "measure_tags": counts["measure"],
            "summary": file_info.get("summary") or "", "detail": fid,
        })
    return out if seen else None


def _v5_info_rows(sess: OrmSession, q: str = "", info_type: str = "") -> list[dict] | None:
    src = _v5_doc_item_rows(sess, ("info.misc", "info.file", "issue.", "measure.", "relation."), q=q)
    if src is None:
        return None
    rows = []
    for x in src:
        it, f = x["it"], x["fields"]
        pid = str(it.get("paradigm_id") or "")
        if pid == "issue.hazard":
            itype = "病害问题"
        elif pid == "measure.treat":
            itype = "治理措施"
        elif pid == "relation.entity":
            itype = "关系图谱"
        else:
            itype = f.get("info_type") or ""
        if info_type and info_type not in ("*", "全部") and itype != info_type:
            continue
        rows.append({
            "id": it.get("id"), "title": it.get("title") or "", "info_type": itype,
            "source_org": f.get("source_org") or "", "info_date": f.get("info_date") or "",
            "page": it.get("page") or 1, "summary": f.get("summary") or "",
            "file_id": x["file_id"], "file_name": x["file_name"], "detail": it.get("id"),
        })
    return rows


def _v5_other_rule_rows(sess: OrmSession, q: str = "", text_type: str = "") -> list[dict] | None:
    out = []
    seen = False
    root = Path(__file__).resolve().parent.parent / "logs" / "v5-all"
    file_map = {str(r[0]): (r[1] or "") for r in sess.execute(text("SELECT id, file_name FROM file_meta")).all()}
    for path in sorted(root.glob("*/tree.json")):
        try:
            tree = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        file_info = tree.get("file") or {}
        fname = file_info.get("name") or ""
        fid = str(file_info.get("id") or path.parent.name)
        if file_map.get(fid) != fname:
            continue
        seen = True
        def walk(n, fname=fname, fid=fid):
            for it in n.get("items") or []:
                if it.get("paradigm_id") != "rule.misc" or it.get("status") != "published":
                    continue
                fields = it.get("fields") or {}
                text = fields.get("content") or it.get("markdown") or ""
                ttype = fields.get("text_type") or "其他"
                if q and q not in text and q not in (it.get("title") or ""):
                    continue
                if text_type and text_type not in ("*", "全部") and ttype != text_type:
                    continue
                out.append({
                    "id": it.get("id"), "title": it.get("title") or "", "text_type": ttype,
                    "applicable_object": fields.get("applicable_object") or "",
                    "source_spec": fields.get("source_spec") or fname,
                    "conclusion": fields.get("conclusion") or "", "content": text,
                    "file_id": fid, "file_name": fname,
                })
            for ch in n.get("children") or []:
                walk(ch)
        walk(tree.get("outline") or {})
    return out if seen else None


def _query_rule_std(sess: OrmSession, params: dict | None = None, level: str = "国标") -> dict:
    p = params or {}
    rows = _v5_rule_rows(sess, level, (p.get("q") or "").strip(), (p.get("hazard") or "").strip())
    if rows is not None:
        return {"mode": "table", "view": "rule_std", "level": level, "columns": _RULE_STD_COLUMNS,
                "total": len(rows), "rows": rows[:500]}
    clauses = ["r.status = 'active'", "r.standard_level = :lvl"]
    args: dict = {"lvl": level}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(r.rule_text LIKE :q OR r.clause_no LIKE :q OR r.source_spec LIKE :q)")
        args["q"] = f"%{q}%"
    hazard = (p.get("hazard") or "").strip()
    if hazard and hazard not in ("*", "全部"):
        clauses.append("r.hazard_type = :hz")
        args["hz"] = hazard
    where = " WHERE " + " AND ".join(clauses)
    base = "FROM rule_lib r" + where
    total = sess.execute(text("SELECT COUNT(*) " + base), args).scalar() or 0
    rows = sess.execute(
        text(
            "SELECT r.id AS id, COALESCE(r.ordinal, r.id) AS ordinal, r.rule_text AS text, "
            "COALESCE(r.applicable_object, '') AS applicable_object, "
            "COALESCE(r.clause_no, '') AS basis, COALESCE(r.conclusion, '') AS conclusion, "
            "COALESCE(r.source_spec, '') AS source " + base + " ORDER BY ordinal, r.id LIMIT 500"
        ),
        args,
    ).mappings().all()
    return {"mode": "table", "view": "rule_std", "level": level, "columns": _RULE_STD_COLUMNS,
            "total": total, "rows": [dict(r) for r in rows]}


def _query_rule_gb(sess: OrmSession, params: dict | None = None) -> dict:
    return _query_rule_std(sess, params, "国标")


def _query_rule_jtg(sess: OrmSession, params: dict | None = None) -> dict:
    return _query_rule_std(sess, params, "行标")


def _query_rule_team(sess: OrmSession, params: dict | None = None) -> dict:
    return _query_rule_std(sess, params, "团标")


_INFO_COLUMNS = [
    {"key": "title", "label": "标题", "type": "text", "width": 300},
    {"key": "info_type", "label": "类型", "type": "chip"},
    {"key": "source_org", "label": "来源单位", "type": "text", "width": 160},
    {"key": "info_date", "label": "日期", "type": "text", "width": 110},
    {"key": "page", "label": "页码", "type": "int", "width": 60},
    {"key": "summary", "label": "摘要", "type": "longtext"},
    {"key": "detail", "label": "详情", "type": "detail"},
]


def _legacy_query_info_item(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    clauses, args = [], {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(title LIKE :q OR summary LIKE :q OR source_org LIKE :q)")
        args["q"] = f"%{q}%"
    itype = (p.get("info_type") or "").strip()
    if itype and itype not in ("*", "全部"):
        clauses.append("info_type = :itype")
        args["itype"] = itype
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = sess.execute(text(f"SELECT COUNT(*) FROM v_info_item{where}"), args).scalar() or 0
    rows = sess.execute(
        text(f"SELECT * FROM v_info_item{where} ORDER BY info_date DESC, id DESC LIMIT 300"), args
    ).mappings().all()
    return {"mode": "table", "view": "info_item", "columns": _INFO_COLUMNS,
            "total": total, "rows": [dict(r) for r in rows]}


_OTHER_RULE_COLUMNS = [
    {"key": "title", "label": "标题", "type": "text", "width": 280},
    {"key": "text_type", "label": "类型", "type": "chip"},
    {"key": "applicable_object", "label": "适用对象", "type": "text", "width": 140},
    {"key": "source_spec", "label": "来源", "type": "text", "width": 180},
    {"key": "conclusion", "label": "规则结论", "type": "text", "width": 120},
    {"key": "detail", "label": "详情", "type": "link", "file": "file_id"},
]


def _query_other_rule(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_other_rule_rows(sess, (p.get("q") or "").strip(), (p.get("text_type") or "").strip())
    if rows is not None:
        return {"mode": "table", "view": "other_rule", "columns": _OTHER_RULE_COLUMNS,
                "total": len(rows), "rows": rows[:300]}
    clauses, args = [], {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(title LIKE :q OR content LIKE :q OR source_spec LIKE :q)")
        args["q"] = f"%{q}%"
    ttype = (p.get("text_type") or "").strip()
    if ttype and ttype not in ("*", "全部"):
        clauses.append("text_type = :t")
        args["t"] = ttype
    where = (" WHERE " + " AND ".join(clauses)) if clauses else " WHERE status = 'active'"
    total = sess.execute(text("SELECT COUNT(*) FROM other_rule" + where), args).scalar() or 0
    rows = sess.execute(text("SELECT * FROM other_rule" + where + " ORDER BY id DESC LIMIT 300"), args).mappings().all()
    return {"mode": "table", "view": "other_rule", "columns": _OTHER_RULE_COLUMNS,
            "total": total, "rows": [dict(r) for r in rows]}



_RULE_ALL_COLUMNS = _RULE_STD_COLUMNS + [
    {"key": "standard_level", "label": "标准级别", "type": "chip"},
]


def _query_rule_all(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_rule_rows(sess, None, (p.get("q") or "").strip(), (p.get("hazard") or "").strip())
    if rows is not None:
        return {"mode": "table", "view": "rule_all", "columns": _RULE_ALL_COLUMNS,
                "total": len(rows), "rows": rows[:1000]}
    clauses = ["r.status = 'active'"]
    args: dict = {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(r.rule_text LIKE :q OR r.clause_no LIKE :q OR r.source_spec LIKE :q)")
        args["q"] = f"%{q}%"
    hazard = (p.get("hazard") or "").strip()
    if hazard and hazard not in ("*", "全部"):
        clauses.append("r.hazard_type = :hz")
        args["hz"] = hazard
    base = "FROM rule_lib r WHERE " + " AND ".join(clauses)
    total = sess.execute(text("SELECT COUNT(*) " + base), args).scalar() or 0
    rows = sess.execute(
        text(
            "SELECT r.id AS id, COALESCE(r.ordinal, r.id) AS ordinal, r.rule_text AS text, "
            "COALESCE(r.applicable_object, '') AS applicable_object, "
            "COALESCE(r.clause_no, '') AS basis, COALESCE(r.conclusion, '') AS conclusion, "
            "COALESCE(r.source_spec, '') AS source, COALESCE(r.standard_level, '') AS standard_level "
            + base + " ORDER BY ordinal, r.id LIMIT 1000"
        ),
        args,
    ).mappings().all()
    return {"mode": "table", "view": "rule_all", "columns": _RULE_ALL_COLUMNS,
            "total": total, "rows": [dict(r) for r in rows]}


_DOC_FILE_COLUMNS = [
    {"key": "title", "label": "文件名", "type": "text", "width": 340},
    {"key": "role", "label": "资料类型", "type": "chip"},
    {"key": "pages", "label": "页数", "type": "int", "width": 60},
    {"key": "chunks", "label": "片段", "type": "int", "width": 60},
    {"key": "slopes", "label": "边坡", "type": "int", "width": 60},
    {"key": "summary", "label": "摘要", "type": "longtext"},
    {"key": "detail", "label": "详情", "type": "link", "file": "file_id"},
]


def _legacy_query_doc_category(sess: OrmSession, params: dict | None, view_name: str) -> dict:
    p = params or {}
    clauses, args = [], {}
    q = (p.get("q") or "").strip()
    if q:
        clauses.append("(title LIKE :q OR summary LIKE :q)")
        args["q"] = f"%{q}%"
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = sess.execute(text(f"SELECT COUNT(*) FROM {view_name}{where}"), args).scalar() or 0
    rows = sess.execute(
        text(f"SELECT * FROM {view_name}{where} ORDER BY title LIMIT 300"), args
    ).mappings().all()
    return {"mode": "table", "view": view_name, "columns": _DOC_FILE_COLUMNS,
            "total": total, "rows": [dict(r) for r in rows]}


def _query_doc_file(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_doc_file_rows(sess, "doc_file")
    if rows is not None:
        q = (p.get("q") or "").strip()
        if q:
            rows = [r for r in rows if q in (r.get("name") or "")]
        return {"mode": "table", "view": "doc_file", "total": len(rows), "rows": rows}
    return _legacy_query_doc_file(sess, params)


def _query_doc_category(sess: OrmSession, params: dict | None, view_name: str) -> dict:
    p = params or {}
    rows = _v5_doc_file_rows(sess, view_name)
    if rows is not None:
        q = (p.get("q") or "").strip()
        if q:
            rows = [r for r in rows if q in (r.get("title") or "") or q in (r.get("summary") or "")]
        return {"mode": "table", "view": view_name, "columns": _DOC_FILE_COLUMNS,
                "total": len(rows), "rows": rows}
    return _legacy_query_doc_category(sess, params, view_name)


def _query_doc_slope(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_slope_rows(sess, (p.get("q") or "").strip(), (p.get("route") or "").strip(),
                           (p.get("hazard") or "").strip(), (p.get("file_id") or "").strip())
    if rows is None:
        return _legacy_query_doc_slope(sess, params)
    cols = [
        {"key": "title", "label": "边坡标题", "type": "longtext"},
        {"key": "code", "label": "边坡编号", "type": "text", "width": 220},
        {"key": "route", "label": "路线", "type": "text", "width": 80},
        {"key": "station", "label": "桩号", "type": "text", "width": 160},
        {"key": "hazard", "label": "灾害类型", "type": "chip"},
        {"key": "risk_level_norm", "label": "风险等级", "type": "chip"},
        {"key": "page", "label": "页码", "type": "int", "width": 60},
        {"key": "source", "label": "来源", "type": "text", "width": 240},
        {"key": "detail", "label": "详情", "type": "detail"},
    ]
    return {"mode": "table", "view": "doc_slope", "columns": cols, "total": len(rows), "rows": rows[:400]}


def _query_info_item(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_info_rows(sess, (p.get("q") or "").strip(), (p.get("info_type") or "").strip())
    if rows is None:
        return _legacy_query_info_item(sess, params)
    return {"mode": "table", "view": "info_item", "columns": _INFO_COLUMNS,
            "total": len(rows), "rows": rows[:300]}


def _canonical_route_rows(rows: list[dict]) -> list[dict]:
    by_route: dict[str, list[dict]] = {}
    for r in rows:
        by_route.setdefault(r.get("route") or "未标注", []).append(r)
    out = []
    for route, rs in by_route.items():
        codes = {str(r.get("code") or r.get("title") or "") for r in rs}
        groups: dict[str, dict] = {}
        for r in rs:
            code = str(r.get("code") or r.get("title") or "").strip()
            if (not code or "、" in code or "," in code or len(code) > 45
                    or any(x in code for x in ("分析", "评价", "报告", "基本", "特征", "稳定", "预测", "信息", "勘察", "论证", "地质环境"))):
                continue
            canonical = code
            if route and not code.startswith(route):
                pref = f"{route}-{code}"
                matches = [c for c in codes if c.startswith(pref)]
                if matches:
                    canonical = min(matches, key=len)
                else:
                    canonical = pref
            g = groups.setdefault(canonical, {
                "id": r.get("id") or r.get("detail") or "", "route": route, "code": canonical,
                "title": r.get("title") or "", "station": r.get("station") or "",
                "hazard": r.get("hazard") or "", "risk_level_norm": r.get("risk_level_norm") or "",
                "risk_type": r.get("risk_type") or "", "page": r.get("page") or 1,
                "file_name": r.get("file_name") or "", "file_id": r.get("file_id") or "",
                "detail": r.get("detail") or r.get("id") or "",
            })
            for key in ("id", "hazard", "risk_level_norm", "risk_type", "station", "file_name", "file_id", "detail", "page"):
                if (not g.get(key) or g.get(key) == "待评估") and r.get(key):
                    g[key] = r.get(key)
            if (not g.get("title") or len(g["title"]) > 40) and r.get("title"):
                g["title"] = r["title"]
        out.extend(groups.values())
    out.sort(key=lambda x: (x.get("route") or "", x.get("code") or ""))
    return out


def _query_doc_route(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    group = (p.get("group") or "").strip()
    rows = _v5_slope_rows(sess, (p.get("q") or "").strip(), published_only=False)
    if rows is None:
        return _legacy_query_doc_route(sess, params)
    rows = [r for r in rows if re.search(r"[A-Z]\d+", r.get("route") or "")]
    rows = _canonical_route_rows(rows)
    if group:
        risk = [r for r in rows if r.get("route") == group]
        return {"mode": "rows", "view": "doc_route", "group": group,
                "columns": _ROUTE_RISK_COLUMNS, "rows": risk, "total": len(risk)}
    routes = {}
    for r in rows:
        rt = r.get("route") or "未标注"
        g = routes.setdefault(rt, {"route": rt, "slopes": 0, "files": set(), "risk_slopes": 0})
        g["slopes"] += 1
        g["files"].add(r.get("file_id"))
        if r.get("risk_level_norm") in ("高", "中", "一级", "二级", "危险性大", "危险性中等"):
            g["risk_slopes"] += 1
    out = [{"route": g["route"], "slopes": g["slopes"], "files": len(g["files"]),
            "risk_slopes": g["risk_slopes"]} for g in routes.values()]
    out.sort(key=lambda x: (-x["slopes"], x["route"]))
    return {"mode": "table", "view": "doc_route", "total": len(out), "rows": out}


def _v5_issue_rows(sess: OrmSession, q: str = "", file_id: str = "") -> list[dict] | None:
    src = _v5_doc_item_rows(sess, ("issue.",), q=q, file_id=file_id)
    if src is None:
        return None
    return [{"id": x["it"].get("id"), "title": x["it"].get("title") or "", "hazard": x["hazard"], "description": x["text"],
             "page": x["it"].get("page") or 1, "file_id": x["file_id"], "file_name": x["file_name"],
             "source": x["file_name"], "detail": x["it"].get("id")} for x in src]


def _v5_measure_rows(sess: OrmSession, q: str = "", file_id: str = "") -> list[dict] | None:
    src = _v5_doc_item_rows(sess, ("measure.",), q=q, file_id=file_id)
    if src is None:
        return None
    return [{"id": x["it"].get("id"), "title": x["it"].get("title") or "", "measure_type": x["fields"].get("measure_type") or "",
             "description": x["text"], "page": x["it"].get("page") or 1, "file_id": x["file_id"], "file_name": x["file_name"],
             "source": x["file_name"], "detail": x["it"].get("id")} for x in src]


def _v5_relation_rows(sess: OrmSession, q: str = "", file_id: str = "") -> list[dict] | None:
    src = _v5_doc_item_rows(sess, ("relation.",), q=q, file_id=file_id)
    if src is None:
        return None
    return [{"id": x["it"].get("id"), "title": x["it"].get("title") or "", "source_entity": x["fields"].get("source") or "",
             "target_entity": x["fields"].get("target") or "", "relation": x["fields"].get("relation") or "",
             "description": x["text"], "page": x["it"].get("page") or 1, "file_id": x["file_id"], "file_name": x["file_name"],
             "source": x["file_name"], "detail": x["it"].get("id")} for x in src]


def _query_doc_issue(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_issue_rows(sess, (p.get("q") or "").strip(), (p.get("file_id") or "").strip())
    if rows is None:
        return _legacy_query_doc_issue(sess, params)
    cols = [{"key": "title", "label": "问题标题", "type": "longtext"}, {"key": "hazard", "label": "灾害类型", "type": "chip"},
            {"key": "description", "label": "问题描述", "type": "longtext"}, {"key": "page", "label": "页码", "type": "int", "width": 60},
            {"key": "source", "label": "来源", "type": "text", "width": 240}, {"key": "detail", "label": "详情", "type": "detail"}]
    return {"mode": "table", "view": "doc_issue", "columns": cols, "total": len(rows), "rows": rows[:400]}


def _query_doc_measure(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_measure_rows(sess, (p.get("q") or "").strip(), (p.get("file_id") or "").strip())
    if rows is None:
        return _legacy_query_doc_measure(sess, params)
    cols = [{"key": "title", "label": "措施标题", "type": "longtext"}, {"key": "measure_type", "label": "措施类型", "type": "chip"},
            {"key": "description", "label": "措施说明", "type": "longtext"}, {"key": "page", "label": "页码", "type": "int", "width": 60},
            {"key": "source", "label": "来源", "type": "text", "width": 240}, {"key": "detail", "label": "详情", "type": "detail"}]
    return {"mode": "table", "view": "doc_measure", "columns": cols, "total": len(rows), "rows": rows[:400]}


def _query_doc_rel(sess: OrmSession, params: dict | None = None) -> dict:
    p = params or {}
    rows = _v5_relation_rows(sess, (p.get("q") or "").strip(), (p.get("file_id") or "").strip())
    if rows is None:
        return _legacy_query_doc_rel(sess, params)
    cols = [{"key": "title", "label": "关系标题", "type": "longtext"}, {"key": "source_entity", "label": "源实体", "type": "text", "width": 180},
            {"key": "target_entity", "label": "目标实体", "type": "text", "width": 180}, {"key": "relation", "label": "关系", "type": "text", "width": 120},
            {"key": "page", "label": "页码", "type": "int", "width": 60}, {"key": "source", "label": "来源", "type": "text", "width": 200},
            {"key": "detail", "label": "详情", "type": "detail"}]
    return {"mode": "table", "view": "doc_rel", "columns": cols, "total": len(rows), "rows": rows[:400]}


_QUERY_DISPATCH = {
    "rule_gb": _query_rule_gb,
    "rule_all": _query_rule_all,
    "rule_jtg": _query_rule_jtg,
    "rule_team": _query_rule_team,
    "rule_item": _query_items,
    "rule_hazard": _query_hazard,
    "rule_level": _query_level,
    "rule_matrix": _query_matrix,
    "rule_clause": _query_clause,
    "rule_quality": _query_quality,
    "rule_tagged": _query_tagged,
    "doc_file": _query_doc_file,
    "doc_slope": _query_doc_slope,
    "doc_survey": lambda sess, params=None: _query_doc_category(sess, params, "v_doc_survey"),
    "doc_design": lambda sess, params=None: _query_doc_category(sess, params, "v_doc_design"),
    "doc_investigate": lambda sess, params=None: _query_doc_category(sess, params, "v_doc_investigate"),
    "doc_route": _query_doc_route,
    "info_item": _query_info_item,
    "other_rule": _query_other_rule,
}

# 视图注册表：前端只按 schema 渲染，顺序即标签页顺序
VIEW_REGISTRY: OrderedDict[str, dict] = OrderedDict(
    [
        (
            "rule_gb",
            {
                "id": "rule_gb",
                "library": "rule",
                "title": "国标",
                "icon": "▤",
                "render": "table",
                "description": "国家标准规则：序号、规则条目、适用对象、规则依据、规则结论、规则来源。",
                "columns": _RULE_STD_COLUMNS,
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "hazard", "label": "适用灾害", "type": "select"},
                ],
            },
        ),
        (
            "rule_jtg",
            {
                "id": "rule_jtg",
                "library": "rule",
                "title": "行标",
                "icon": "▥",
                "render": "table",
                "description": "行业标准（JTG / JTG/T 等）规则，字段同国标。",
                "columns": _RULE_STD_COLUMNS,
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "hazard", "label": "适用灾害", "type": "select"},
                ],
            },
        ),
        (
            "rule_team",
            {
                "id": "rule_team",
                "library": "rule",
                "title": "团标",
                "icon": "▦",
                "render": "table",
                "description": "团体标准（T/CAGHP 等）规则；暂无数据时可先上传标准。",
                "columns": _RULE_STD_COLUMNS,
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "hazard", "label": "适用灾害", "type": "select"},
                ],
            },
        ),
        (
            "rule_all",
            {
                "id": "rule_all",
                "library": "rule",
                "title": "全部规则",
                "icon": "☰",
                "render": "table",
                "description": "已入库的全部规则（国标/行标/团标及其他），按序号排列。",
                "columns": _RULE_ALL_COLUMNS,
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "hazard", "label": "适用灾害", "type": "select"},
                ],
            },
        ),
        (
            "rule_item",
            {
                "id": "rule_item",
                "library": "rule",
                "title": "规则条目",
                "icon": "☰",
                "render": "table",
                "description": "全部启用规则的明细，含灾害类型、原文等级与归一等级。",
                "columns": _ITEM_COLUMNS,
                "filters": _ITEM_FILTERS,
            },
        ),
        (
            "rule_hazard",
            {
                "id": "rule_hazard",
                "library": "rule",
                "title": "灾害分类",
                "icon": "❖",
                "render": "tree",
                "description": "按灾害类型分组的规则分布，点击分组查看规则明细。",
                "columns": _ITEM_COLUMNS,
                "filters": _ITEM_FILTERS,
            },
        ),
        (
            "rule_level",
            {
                "id": "rule_level",
                "library": "rule",
                "title": "等级分布",
                "icon": "▤",
                "render": "cards",
                "description": "七个等级族各自的归一等级与规则数，点击等级下钻。",
                "columns": _ITEM_COLUMNS,
                "filters": _ITEM_FILTERS,
            },
        ),
        (
            "rule_matrix",
            {
                "id": "rule_matrix",
                "library": "rule",
                "title": "等级矩阵",
                "icon": "▦",
                "render": "matrix",
                "description": "灾害类型 × 归一等级的交叉计数，用于发现标注空白。",
                "columns": _ITEM_COLUMNS,
                "filters": _ITEM_FILTERS,
            },
        ),
        (
            "rule_clause",
            {
                "id": "rule_clause",
                "library": "rule",
                "title": "条款结构",
                "icon": "⌘",
                "render": "tree",
                "description": "按出处文件与条款号归档的规则树。",
                "columns": _ITEM_COLUMNS,
                "filters": _ITEM_FILTERS,
            },
        ),
        (
            "rule_quality",
            {
                "id": "rule_quality",
                "library": "rule",
                "title": "标注质量",
                "icon": "⚠",
                "render": "table",
                "description": "缺灾害类型、缺等级、缺条件结构、缺条款号的规则，供人工补标。",
                "columns": [
                    {"key": "id", "label": "ID", "type": "int", "width": 52},
                    {"key": "code", "label": "规则号", "type": "text", "width": 160},
                    {"key": "text", "label": "规则内容", "type": "longtext"},
                    {"key": "source", "label": "出处", "type": "text", "width": 200},
                    {"key": "clause", "label": "条款", "type": "text", "width": 96},
                    {"key": "miss_hazard", "label": "缺灾害", "type": "flag"},
                    {"key": "miss_level", "label": "缺等级", "type": "flag"},
                    {"key": "miss_cond", "label": "缺条件", "type": "flag"},
                    {"key": "miss_clause", "label": "缺条款", "type": "flag"},
                ],
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {
                        "key": "miss",
                        "label": "缺失项",
                        "type": "select",
                        "options": [
                            {"value": "hazard", "label": "缺灾害类型"},
                            {"value": "level", "label": "缺等级"},
                            {"value": "cond", "label": "缺条件结构"},
                            {"value": "clause", "label": "缺条款号"},
                        ],
                    },
                    {"key": "source", "label": "出处", "type": "select"},
                ],
            },
        ),
        (
            "rule_tagged",
            {
                "id": "rule_tagged",
                "library": "rule",
                "title": "标签总览",
                "icon": "◈",
                "render": "table",
                "description": "规则标签的使用情况（灾害 / 等级），检查标签是否偏斜。",
                "columns": [
                    {"key": "tag_type", "label": "标签类", "type": "text", "width": 90},
                    {"key": "name", "label": "标签", "type": "chip"},
                    {"key": "count", "label": "规则数", "type": "int", "width": 80},
                ],
                "filters": [{"key": "q", "label": "搜索", "type": "text"}],
            },
        ),
        # ---- 案例库：由 annotate 阶段写入的 slope / slope_source / chunk_tag 派生 ----
        (
            "doc_file",
            {
                "id": "doc_file",
                "library": "doc",
                "title": "资料文件",
                "icon": "▤",
                "render": "table",
                "description": "案例库文件清单：角色、片段数、边坡数、病害与措施标签数。",
                "columns": [
                    {"key": "id", "label": "ID", "type": "int", "width": 52},
                    {"key": "name", "label": "文件", "type": "text", "width": 420},
                    {"key": "role", "label": "资料角色", "type": "chip"},
                    {"key": "chunks", "label": "片段", "type": "int", "width": 66},
                    {"key": "slopes", "label": "边坡", "type": "int", "width": 66},
                    {"key": "issue_tags", "label": "病害标签", "type": "int", "width": 88},
                    {"key": "measure_tags", "label": "措施标签", "type": "int", "width": 88},
                ],
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "role", "label": "资料角色", "type": "select"},
                ],
            },
        ),
        (
            "doc_survey",
            {
                "id": "doc_survey",
                "library": "doc",
                "title": "勘察报告",
                "icon": "◉",
                "render": "table",
                "description": "已入库的勘察报告类资料。",
                "columns": _DOC_FILE_COLUMNS,
                "filters": [{"key": "q", "label": "搜索", "type": "text"}],
            },
        ),
        (
            "doc_design",
            {
                "id": "doc_design",
                "library": "doc",
                "title": "设计文档",
                "icon": "◈",
                "render": "table",
                "description": "已入库的设计文件类资料。",
                "columns": _DOC_FILE_COLUMNS,
                "filters": [{"key": "q", "label": "搜索", "type": "text"}],
            },
        ),
        (
            "doc_investigate",
            {
                "id": "doc_investigate",
                "library": "doc",
                "title": "调查报告",
                "icon": "◇",
                "render": "table",
                "description": "已入库的调查报告 / 评估报告类资料。",
                "columns": _DOC_FILE_COLUMNS,
                "filters": [{"key": "q", "label": "搜索", "type": "text"}],
            },
        ),
        (
            "doc_slope",
            {
                "id": "doc_slope",
                "library": "doc",
                "title": "边坡清单",
                "icon": "◉",
                "render": "table",
                "description": "按「文件 + 桩号 + 灾害类型」拆分的最细边坡粒度，含证据片段数。",
                "columns": [
                    {"key": "code", "label": "边坡编号", "type": "text", "width": 230},
                    {"key": "route", "label": "所属道路", "type": "text", "width": 92},
                    {"key": "basic_info", "label": "边坡基本情况", "type": "longtext"},
                    {"key": "damage_features", "label": "边坡破坏特征", "type": "longtext"},
                    {"key": "cause_mechanism", "label": "成因机制", "type": "longtext"},
                    {"key": "stability", "label": "稳定性研判", "type": "longtext"},
                    {"key": "detail", "label": "详情", "type": "link", "file": "file_id"},
                ],
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "route", "label": "路线", "type": "select"},
                    {"key": "hazard", "label": "灾害类型", "type": "select"},
                    {"key": "file_id", "label": "文件", "type": "select"},
                ],
            },
        ),
        (
            "other_rule",
            {
                "id": "other_rule",
                "library": "rule",
                "title": "其他规则文本",
                "icon": "✎",
                "render": "table",
                "description": "未结构化的条、款、说明等规则文本，审核入库后在这里查看。",
                "columns": _OTHER_RULE_COLUMNS,
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "text_type", "label": "类型", "type": "select"},
                ],
            },
        ),
        (
            "info_item",
            {
                "id": "info_item",
                "library": "doc",
                "title": "其他资讯",
                "icon": "◆",
                "render": "table",
                "description": "通知、制度、新闻、监测等非边坡条目资讯，审核入库后在这里查看。",
                "columns": _INFO_COLUMNS,
                "filters": [
                    {"key": "q", "label": "搜索", "type": "text"},
                    {"key": "info_type", "label": "类型", "type": "select"},
                ],
            },
        ),
        (
            "doc_route",
            {
                "id": "doc_route",
                "library": "doc",
                "title": "路线分布",
                "icon": "⇄",
                "render": "table",
                "description": "按路线（G209 / G245 / S509 等）汇总边坡与文件数量。",
                "columns": [
                    {"key": "route", "label": "路线", "type": "text", "width": 120},
                    {"key": "slopes", "label": "总边坡", "type": "int", "width": 90},
                    {"key": "risk_slopes", "label": "风险边坡", "type": "int", "width": 90},
                    {"key": "detail", "label": "详情", "type": "link", "group": "route"},
                ],
                "filters": [{"key": "q", "label": "搜索", "type": "text"}],
            },
        ),
    ]
)


def _view_specs(sess: OrmSession) -> OrderedDict[str, dict]:
    """优先读 view_meta（数据库可改），表为空时退回代码注册表。"""
    try:
        rows = sess.execute(
            text(
                "SELECT id, library, title, icon, render, description, sort, spec_json "
                "FROM view_meta WHERE enabled = 1 ORDER BY sort, id"
            )
        ).mappings().all()
    except Exception:  # noqa: BLE001 - 老库还没建表
        rows = []
    if not rows:
        return VIEW_REGISTRY
    out: OrderedDict[str, dict] = OrderedDict()
    for r in rows:
        try:
            spec = json.loads(r["spec_json"] or "{}")
        except (TypeError, ValueError):
            spec = {}
        spec.update({
            "id": r["id"],
            "library": r["library"],
            "title": r["title"],
            "icon": r["icon"] or "",
            "render": r["render"] or spec.get("render") or "table",
            "description": r["description"] or "",
            "pending": spec.get("pending"),
        })
        spec.setdefault("columns", [])
        spec.setdefault("filters", [])
        out[r["id"]] = spec
    return out


def list_views(sess: OrmSession, library: str | None = None) -> list[dict]:
    out = []
    for v in _view_specs(sess).values():
        if library and v["library"] != library:
            continue
        out.append(
            {
                "id": v["id"],
                "library": v["library"],
                "title": v["title"],
                "icon": v["icon"],
                "render": v["render"],
                "description": v["description"],
                "pending": v.get("pending"),
            }
        )
    return out


def query_view(sess: OrmSession, view_id: str, params: dict | None = None) -> dict:
    """统一入口：返回 {schema, ...payload}；未知视图返回 None。"""
    view = _view_specs(sess).get(view_id)
    if view is None:
        return None
    payload = {
        "view": view_id,
        "title": view["title"],
        "render": view["render"],
        "description": view["description"],
        "columns": view["columns"],
        "filters": _doc_filters(sess, [f["key"] for f in view["filters"]])
        if view["library"] == "doc" and view["filters"]
        else [f for f in _filters_payload(sess) if f["key"] in {x["key"] for x in view["filters"]}]
        if view["filters"] and view["id"] not in ("rule_quality", "rule_tagged")
        else view["filters"],
    }
    if view.get("pending"):
        payload.update({"rows": [], "total": 0, "pending": view["pending"], "mode": "pending"})
        return payload
    fn = _QUERY_DISPATCH.get(view_id)
    if fn is None:
        payload.update({"rows": [], "total": 0, "mode": "table"})
        return payload
    result = fn(sess, params or {})
    payload.update(result)
    if "mode" not in payload:
        payload["mode"] = "table"
    return payload


def dict_payload(sess: OrmSession) -> dict:
    """字典 + 等级映射的完整导出，供前端筛选与后续编辑界面使用。"""
    tags = sess.execute(
        text(
            "SELECT tag_type, code, name, parent_code, sort, color, description "
            "FROM dict_tag ORDER BY tag_type, sort"
        )
    ).mappings().all()
    levels = sess.execute(
        text(
            "SELECT family, raw_value, norm_code, norm_name, rank, source_spec, note "
            "FROM level_map ORDER BY family, rank DESC, raw_value"
        )
    ).mappings().all()
    grouped: dict[str, list[dict]] = {}
    for t in tags:
        grouped.setdefault(t["tag_type"], []).append(dict(t))
    return {"tags": grouped, "level_map": [dict(r) for r in levels]}
