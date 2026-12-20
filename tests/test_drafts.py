"""草稿库测试：创建/审核/入库/文件入库（P2）。"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from db import drafts, paradigms
from db.models import Base, DocChunk, FileMeta


def _session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    paradigms.migrate(engine)
    sess = sessionmaker(bind=engine)()
    sess.add(FileMeta(file_name="规范A.pdf", file_type="pdf", file_path="x/a.pdf", library="rule", doc_type="rule"))
    sess.flush()
    sess.add(DocChunk(file_meta_id=1, chunk_idx=0, chunk_text="位于崩塌影响范围内，危险性大。", page=12))
    sess.commit()
    return sess


def test_file_publish_direct():
    sess = _session()
    out = drafts.publish_file(sess, 1)
    assert out["files"] == 1
    assert sess.execute(text("SELECT status FROM file_meta WHERE id=1")).scalar() == "published"


def test_rule_draft_publish_creates_rule_and_chunk_link():
    sess = _session()
    draft_id = drafts.create_draft(
        sess,
        file_id=1,
        paradigm_id="rule.judge",
        target="rule",
        title="判定规则",
        payload={
            "rule_text": "位于崩塌影响范围内，危险性大。",
            "clause_no": "表19",
            "standard_level": "国标",
            "applicable_object": "崩塌·边坡",
            "conclusion": "危险性大",
            "hazard_type": "崩塌",
        },
        chunk_refs=[{"chunk_id": 1, "page": 12, "quote": "位于崩塌影响范围内"}],
    )
    drafts.approve_draft(sess, draft_id)
    out = drafts.publish_drafts(sess, [draft_id])
    assert out["rules"] == 1
    row = sess.execute(
        text("SELECT id, rule_text, standard_level, applicable_object, status FROM rule_lib")
    ).mappings().first()
    assert row["status"] == "active"
    assert row["standard_level"] == "国标"
    assert row["applicable_object"] == "崩塌·边坡"
    link = sess.execute(
        text("SELECT entity_type, entity_id, chunk_id FROM entity_chunk")
    ).mappings().first()
    assert link["entity_type"] == "rule"
    assert link["chunk_id"] == 1


def test_slope_draft_publish_and_refs():
    sess = _session()
    draft_id = drafts.create_draft(
        sess,
        file_id=1,
        paradigm_id="slope.landslide",
        target="slope",
        title="K1+000 滑坡",
        payload={
            "code": "G209-K1+000~K1+200-滑坡",
            "route": "G209",
            "station": "K1+000~K1+200",
            "hazard_type": "滑坡",
            "basic_info": "坡高 20m",
            "risk_level_norm": "中",
        },
        chunk_refs=[{"chunk_id": 1, "page": 12}],
    )
    drafts.approve_draft(sess, draft_id)
    out = drafts.publish_drafts(sess, [draft_id])
    assert out["slopes"] == 1
    row = sess.execute(text("SELECT code, status FROM slope")).mappings().first()
    assert row["status"] == "active"
    assert row["code"].endswith("滑坡")
    assert sess.execute(text("SELECT COUNT(*) FROM slope_source")).scalar() >= 1


def test_reject_keeps_audit_and_excluded_from_publish():
    sess = _session()
    draft_id = drafts.create_draft(
        sess, file_id=1, paradigm_id="rule.judge", target="rule",
        payload={"rule_text": "测试"}, chunk_refs=[1],
    )
    drafts.reject_draft(sess, draft_id, note="不采用")
    out = drafts.publish_drafts(sess, [draft_id])
    assert out["published"] == 0 and out["skipped"] == 1
    row = drafts.get_draft(sess, draft_id)
    assert row["status"] == "rejected"
    assert row["note"] == "不采用"


def test_commit_withdraw_and_file_status():
    sess = _session()
    draft_id = drafts.create_draft(
        sess, file_id=1, paradigm_id="rule.judge", target="rule",
        payload={"rule_text": "位于崩塌影响范围内，危险性大。", "standard_level": "国标"},
        chunk_refs=[1],
    )
    out = drafts.commit_drafts(sess, [draft_id])
    assert out["rules"] == 1
    assert sess.execute(text("SELECT status FROM rule_lib")).scalar() == "active"
    assert sess.execute(text("SELECT status FROM file_meta WHERE id=1")).scalar() == "published"
    row = drafts.withdraw_draft(sess, draft_id)
    assert row["status"] == "draft"
    assert sess.execute(text("SELECT status FROM rule_lib")).scalar() == "draft_legacy"
    assert sess.execute(text("SELECT status FROM file_meta WHERE id=1")).scalar() == "draft"
    assert sess.execute(text("SELECT COUNT(*) FROM entity_chunk")).scalar() == 0


def test_info_candidates_excludes_used_chunks():
    sess = _session()
    sess.add(DocChunk(file_meta_id=1, chunk_idx=1, chunk_text="未被使用的通知类文本，长度足够作为候选。", page=3))
    sess.commit()
    drafts.create_draft(
        sess, file_id=1, paradigm_id="rule.judge", target="rule",
        payload={"rule_text": "规则"}, chunk_refs=[1],
    )
    cands = drafts.info_candidates(sess, 1)
    assert cands
    assert all(c["chunk_id"] != 1 for c in cands)
    info = drafts.create_info_draft(sess, 1, cands[0]["chunk_id"])
    assert info and info["target"] == "info"


def test_other_rule_publish():
    sess = _session()
    draft_id = drafts.create_draft(
        sess, file_id=1, paradigm_id="rule.misc", target="other_rule",
        payload={"title": "补充条文", "text_type": "条文", "content": "补充说明内容", "file_id": 1},
        chunk_refs=[1],
    )
    out = drafts.commit_drafts(sess, [draft_id])
    assert out["other_rule"] == 1
    assert sess.execute(text("SELECT status FROM other_rule")).scalar() == "active"
    assert any(i["type"] == "其他规则文本" for i in drafts.published_items(sess, 1))
