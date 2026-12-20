"""多视图数据层测试：字典/等级映射种子、规则自动标注、视图查询形状。"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from db import repo, views
from db.models import Base, OutlineNode


def _enable(sess, *view_ids):
    for vid in view_ids:
        sess.execute(text("UPDATE view_meta SET enabled = 1 WHERE id = :id"), {"id": vid})
    sess.commit()


def _session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    views.migrate(engine)
    return sessionmaker(bind=engine)(), engine


def test_migrate_seeds_and_idempotent():
    sess, engine = _session()
    first = views.migrate(engine)
    second = views.migrate(engine)
    assert first["dict_tags"] == second["dict_tags"] >= 55
    assert first["level_map"] == second["level_map"] >= 45
    assert first["views"] == 16

    tags = sess.execute(text("SELECT COUNT(*) FROM dict_tag")).scalar()
    assert tags == first["dict_tags"]
    families = sess.execute(
        text("SELECT COUNT(DISTINCT family) FROM level_map")
    ).scalar()
    assert families == 7


def test_classify_prefers_rule_code_and_keeps_raw():
    sess, _ = _session()
    rule = repo.add_rule(
        sess,
        rule_code="slope_stability_unstable",
        rule_text="不稳定 $F_s \\le 1.00$",
        risk_level="强发育",
    )
    assert rule.hazard_type == "边坡变形"
    assert rule.level_family == "稳定性"
    assert rule.level_norm == "stab_unstable"
    assert rule.level_raw == "不稳定"

    tag_rows = sess.execute(
        text("SELECT tag_type, tag_code FROM rule_tag WHERE rule_id = :rid"), {"rid": rule.id}
    ).all()
    tags = {(r[0], r[1]) for r in tag_rows}
    # 主等级 + risk_level 里的第二族都要留标签
    assert ("level", "stab_unstable") in tags
    assert ("level", "dev_strong") in tags


def test_classify_hazard_from_code_then_text():
    sess, _ = _session()
    by_code = repo.add_rule(
        sess,
        rule_code="rockfall_position_risk",
        rule_text="位于崩塌影响范围外，引发崩塌可能性小。",
    )
    assert by_code.hazard_type == "崩塌"

    by_text = repo.add_rule(
        sess,
        rule_code="custom_generic_rule",
        rule_text="坡面裂缝发育，滑体前缘剪出，危险性大。",
    )
    assert by_text.hazard_type == "滑坡"
    assert by_text.level_norm == "danger_high"
    assert by_text.level_raw == "危险性大"


def test_query_view_shapes_and_filters():
    sess, _ = _session()
    _enable(sess, "rule_item", "rule_hazard", "rule_level", "rule_matrix", "rule_clause", "rule_quality")
    repo.add_rule(
        sess,
        rule_code="terrain_slope_high",
        rule_text="地形复杂，相对高差大，危险性大。",
        source_spec="规范A.pdf",
        clause_no="8.6.3",
    )
    repo.add_rule(
        sess,
        rule_code="rockfall_position_risk",
        rule_text="位于崩塌影响范围内，发育程度强发育，危险性中等。",
        source_spec="规范B.pdf",
        clause_no="表2",
    )

    items = views.query_view(sess, "rule_item", {})
    assert items["mode"] == "table"
    assert items["total"] == 2
    assert {r["code"] for r in items["rows"]} == {"terrain_slope_high", "rockfall_position_risk"}

    filtered = views.query_view(sess, "rule_item", {"hazard": "崩塌"})
    assert filtered["total"] == 1
    assert filtered["rows"][0]["code"] == "rockfall_position_risk"

    by_hazard = views.query_view(sess, "rule_hazard", {})
    counts = {g["code"]: g["cnt"] for g in by_hazard["groups"]}
    assert counts["崩塌"] == 1
    assert counts["评估因子"] == 1

    drilled = views.query_view(sess, "rule_hazard", {"group": "崩塌"})
    assert drilled["mode"] == "rows"
    assert drilled["total"] == 1

    levels = views.query_view(sess, "rule_level", {})
    families = {s["family"] for s in levels["sheets"]}
    assert {"危险性", "发育程度"} <= families
    assert levels["total"] == 2

    level_drill = views.query_view(sess, "rule_level", {"group": "danger_high"})
    assert level_drill["total"] == 1

    matrix = views.query_view(sess, "rule_matrix", {"family": "危险性"})
    assert matrix["mode"] == "matrix"
    row = next(r for r in matrix["rows"] if r["hazard"] == "崩塌")
    assert row["cells"].get("danger_mid") == 1

    quality = views.query_view(sess, "rule_quality", {})
    assert quality["total"] == 2
    assert quality["stats"]["miss_level"] >= 0

    clause = views.query_view(sess, "rule_clause", {})
    assert clause["total"] == 2
    assert {g["name"] for g in clause["groups"]} == {"规范A.pdf", "规范B.pdf"}


def test_doc_views_empty_db():
    sess, _ = _session()
    payload = views.query_view(sess, "doc_route", {})
    assert payload["mode"] == "table"
    assert payload["rows"] == []
    payload = views.query_view(sess, "doc_slope", {})
    assert payload["rows"] == [] and payload["total"] == 0


def test_annotate_extracts_slope_and_tags():
    from db.annotate import annotate_file
    from db.models import DocChunk, FileMeta

    sess, _ = _session()
    meta = FileMeta(
        file_name="G209-测试-勘察-K1+000-K1+200-滑坡.pdf",
        file_type="pdf",
        file_path="data/uploads/test.pdf",
        library="doc",
        doc_type="case",
    )
    sess.add(meta)
    sess.flush()
    sess.add(DocChunk(
        file_meta_id=meta.id,
        chunk_idx=0,
        chunk_text="K1+000～K1+200 段滑坡，坡面裂缝发育，采用抗滑桩+截排水沟治理。",
        page=3,
    ))
    node = OutlineNode(
        file_meta_id=meta.id, level=2, number="2.1", title="K1+000～K1+200 滑坡", sort=1
    )
    sess.add(node)
    sess.commit()

    result = annotate_file(sess, meta.id)
    assert result["slopes"] >= 1
    slopes = sess.execute(text("SELECT code, route, hazard_type FROM slope")).all()
    assert slopes and slopes[0][1] == "G209"
    assert "滑坡" in slopes[0][2]

    tags = {(r[0], r[1]) for r in sess.execute(
        text("SELECT tag_type, tag_code FROM chunk_tag")
    ).all()}
    assert ("hazard", "滑坡") in tags
    assert ("issue", "裂缝") in tags
    assert ("measure", "抗滑桩") in tags
    assert ("role", "勘察报告") in tags

    node = sess.execute(text("SELECT node_type, slope_id FROM outline_node")).first()
    assert node[0] == "section"
    assert node[1] is not None


def test_unknown_view_returns_none():
    sess, _ = _session()
    assert views.query_view(sess, "nope", {}) is None


def test_view_meta_drives_registry():
    sess, _ = _session()
    rule_ids = [v["id"] for v in views.list_views(sess, "rule")]
    doc_ids = [v["id"] for v in views.list_views(sess, "doc")]
    assert {"rule_gb", "rule_jtg", "rule_team", "rule_all", "rule_quality", "other_rule"} <= set(rule_ids)
    assert set(doc_ids) == {"doc_slope", "doc_route", "info_item", "doc_survey", "doc_design", "doc_investigate"}

    # 数据库里停用后，列表与查询都不再出现
    sess.execute(text("UPDATE view_meta SET enabled = 0 WHERE id = 'rule_quality'"))
    sess.commit()
    assert "rule_quality" not in [v["id"] for v in views.list_views(sess, "rule")]
    assert views.query_view(sess, "rule_quality", {}) is None


def test_doc_views_after_annotate():
    from db.annotate import annotate_file
    from db.models import DocChunk, FileMeta

    sess, _ = _session()
    _enable(sess, "doc_file", "doc_issue", "doc_measure", "doc_rel")
    meta = FileMeta(
        file_name="G209-测试-勘察-K1+000-K1+200-滑坡.pdf",
        file_type="pdf",
        file_path="data/uploads/test.pdf",
        library="doc",
        doc_type="case",
    )
    sess.add(meta)
    sess.flush()
    sess.add(DocChunk(
        file_meta_id=meta.id,
        chunk_idx=0,
        chunk_text="K1+000～K1+200 段滑坡，坡面裂缝发育，采用抗滑桩+截排水沟治理。",
        page=3,
    ))
    sess.commit()
    annotate_file(sess, meta.id)

    slopes = views.query_view(sess, "doc_slope", {})
    assert slopes["total"] == 1
    assert slopes["rows"][0]["hazard"] == "滑坡"
    assert slopes["rows"][0]["route"] == "G209"

    files = views.query_view(sess, "doc_file", {})
    assert files["total"] == 1
    assert files["rows"][0]["role"] == "勘察报告"
    assert files["rows"][0]["slopes"] == 1

    routes = views.query_view(sess, "doc_route", {})
    assert routes["rows"][0]["route"] == "G209"
    assert routes["rows"][0]["slopes"] == 1

    issues = views.query_view(sess, "doc_issue", {})
    codes = {g["code"]: g["cnt"] for g in issues["groups"]}
    assert codes.get("裂缝") == 1
    hit = views.query_view(sess, "doc_issue", {"group": "裂缝"})
    assert hit["mode"] == "rows" and hit["total"] == 1

    measures = views.query_view(sess, "doc_measure", {})
    groups = {g["norm"]: g["count"] for sh in measures["sheets"] for g in sh["groups"]}
    assert groups.get("抗滑桩") == 1
    assert groups.get("截排水") == 1

    rel = views.query_view(sess, "doc_rel", {})
    assert rel["groups"][0]["code"] == "G209"
    assert rel["groups"][0]["children"]
    route_rows = views.query_view(sess, "doc_rel", {"group": "G209"})
    assert route_rows["total"] == 1
    sid = rel["groups"][0]["children"][0]["code"]
    chunk_rows = views.query_view(sess, "doc_rel", {"group": sid})
    assert chunk_rows["total"] >= 1


def test_preview_rule_returns_fragments():
    from db.models import DocChunk, FileMeta

    sess, _ = _session()
    meta = FileMeta(
        file_name="规范C.pdf", file_type="pdf", file_path="data/uploads/c.pdf", library="rule"
    )
    sess.add(meta)
    sess.flush()
    sess.add(DocChunk(
        file_meta_id=meta.id,
        chunk_idx=0,
        chunk_text="位于崩塌影响范围内，可能性大，强发育，危害大，则危险性大。",
        page=12,
        clause="8.3.2",
    ))
    sess.commit()
    rule = repo.add_rule(
        sess,
        rule_code="rockfall_risk_level_large",
        rule_text="位于崩塌影响范围内，可能性大，强发育，危害大，则危险性大。",
        source_spec="规范C.pdf",
        clause_no="8.3.2",
        file_meta_id=meta.id,
    )
    data = views.preview_rule(sess, rule.id)
    assert data["kind"] == "rule"
    assert data["fragments"]
    assert data["fragments"][0]["page"] == 12
    assert data["fragments"][0]["chunk_id"]


def test_preview_slope_returns_evidence_chunks():
    from db.annotate import annotate_file
    from db.models import DocChunk, FileMeta

    sess, _ = _session()
    meta = FileMeta(
        file_name="G209-勘察-K1+000-K1+200-滑坡.pdf",
        file_type="pdf",
        file_path="data/uploads/s.pdf",
        library="doc",
        doc_type="case",
    )
    sess.add(meta)
    sess.flush()
    sess.add(DocChunk(
        file_meta_id=meta.id,
        chunk_idx=0,
        chunk_text="K1+000～K1+200 段滑坡，坡面裂缝发育，采用抗滑桩治理。",
        page=5,
    ))
    sess.commit()
    annotate_file(sess, meta.id)
    slope_id = sess.execute(text("SELECT id FROM slope LIMIT 1")).scalar()
    data = views.preview_slope(sess, slope_id)
    assert data["kind"] == "slope"
    assert data["fragments"]
    assert data["fragments"][0]["chunk_id"]


def test_rule_standard_pages_and_route_risk():
    from db.models import FileMeta

    sess, _ = _session()
    sess.add(FileMeta(file_name="国标A.pdf", file_type="pdf", file_path="x/g.pdf", library="rule"))
    sess.add(FileMeta(file_name="案例B.pdf", file_type="pdf", file_path="x/c.pdf", library="doc"))
    sess.flush()
    sess.execute(
        text(
            "INSERT INTO rule_lib (rule_code, rule_text, source_spec, clause_no, standard_level, "
            "ordinal, applicable_object, conclusion, status, file_meta_id) "
            "VALUES ('R1', '位于崩塌影响范围内，危险性大。', '国标A.pdf', '表19', '国标', 1, "
            "'崩塌·边坡', '危险性大', 'active', 1)"
        )
    )
    sess.execute(
        text(
            "INSERT INTO slope (file_meta_id, code, route, station, hazard_type, risk_type, "
            "risk_level_norm, status, created_at) VALUES (2, 'G209-K1+000-崩塌', 'G209', 'K1+000', '崩塌', "
            "'崩塌', '中', 'active', '2026-01-01 00:00:00')"
        )
    )
    sess.commit()

    gb = views.query_view(sess, "rule_gb", {})
    assert gb["total"] == 1
    assert [c["key"] for c in gb["columns"]] == [
        "ordinal", "text", "applicable_object", "basis", "conclusion", "source",
    ]
    assert gb["rows"][0]["applicable_object"] == "崩塌·边坡"
    assert views.query_view(sess, "rule_team", {})["total"] == 0

    routes = views.query_view(sess, "doc_route", {})
    assert routes["rows"][0]["route"] == "G209"
    assert routes["rows"][0]["risk_slopes"] == 1
    drill = views.query_view(sess, "doc_route", {"group": "G209"})
    assert drill["mode"] == "rows" and drill["total"] == 1
    assert [c["key"] for c in drill["columns"]] == [
        "code", "risk_type", "risk_level_norm", "file_name", "detail",
    ]
